# [INPUT]: JPEG、双模型缓存、同图 V2 锚点和转正原图上的区域配置。
# [OUTPUT]: 区域融合浮点图、Cividis 预览、原尺寸 16 位 PNG 和审查记录。
# [POS]: HANIS 的区域融合试算入口。核验缓存来源后再发布独立结果。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageOps

from depth_scale import to_score, write_color
from fusion_preset import load_signal
from image_depth import sample_stride, write_relative
from regional_fusion import edge_transfer, sky_cleanup


RESULT_DIR = "regional-fusion-v1"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def coordinates(box, width, height):
    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError(f"原图区域坐标无效 {box}")
    return tuple(round(value * axis) for value, axis in zip(box, (width, height, width, height)))


def sample_inverse_scale(metric):
    step = sample_stride(metric)
    sample = metric[::step, ::step]
    finite = (sample > 0) & np.isfinite(sample)
    sky = np.isposinf(sample)
    inverse = np.divide(1, sample, out=np.zeros_like(sample), where=finite)[finite | sky]
    if not inverse.size:
        raise ValueError("H+ 缺少可用逆深度")
    lo, hi = np.quantile(inverse, (.02, .98))
    if hi <= lo:
        raise ValueError("H+ 逆深度跨度为零")
    return np.float32(100 / (hi - lo))


def taper(box, radius, origin, protected):
    height, width = box.shape
    x = np.arange(width, dtype=np.float32)
    y = np.arange(height, dtype=np.float32)
    distance = np.minimum(np.minimum(x, width - 1 - x)[None, :],
                          np.minimum(y, height - 1 - y)[:, None])
    for left, top, right, bottom in protected:
        xx, yy = x + origin[0], y + origin[1]
        dx = np.maximum(np.maximum(left - xx, xx - (right - 1)), 0)
        dy = np.maximum(np.maximum(top - yy, yy - (bottom - 1)), 0)
        np.minimum(distance, np.maximum(dx[None, :], dy[:, None]), out=distance)
    amount = np.clip(distance / (radius * .42), 0, 1)
    return amount * amount * (3 - 2 * amount)


def apply_regions(reference, metric, light, anchors, regions, *, audit=False):
    height, width = reference.shape
    out = reference.copy()
    inverse_scale = sample_inverse_scale(metric) if any(r["kind"] == "edge" for r in regions) else None
    score_to_depth = np.float32((anchors[1] - anchors[0]) / 100)
    summary = []
    mapped = [(region, coordinates(region["box"], width, height)) for region in regions]
    protected = [box for region, box in mapped if region["kind"] == "preserve"]
    for region, (x0, y0, x1, y1) in mapped:
        area = np.s_[y0:y1, x0:x1]
        kind = region["kind"]
        record = {**region, "pixel_box": (x0, y0, x1, y1)}
        if kind == "edge":
            radius = int(region["radius"])
            pad = radius + 12
            left, top = max(0, x0 - pad), max(0, y0 - pad)
            crop = np.s_[top:min(height, y1 + pad), left:min(width, x1 + pad)]
            target = np.s_[y0-top:y1-top, x0-left:x1-left]
            v = to_score(reference[crop], anchors)
            z = metric[crop]
            usable = (z > 0) & np.isfinite(z)
            h = np.divide(inverse_scale, z, out=np.full_like(z, np.nan), where=usable)
            if region.get("sky_edge", False):
                h[np.isposinf(z)] = 0
            enabled = np.zeros_like(v, dtype=bool)
            feather = taper(v[target], radius, (x0, y0), protected)
            enabled[target] = feather > 0
            adjusted, stats = edge_transfer(v, h, light[crop], enabled, radius, audit=audit)
            delta = (adjusted[target] - v[target]) * feather
            record.update(stats)
        elif kind == "sky":
            score = to_score(reference[area], anchors)
            observed = to_score(out[area], anchors)
            if any(left < x1 and x0 < right and top < y1 and y0 < bottom
                   for left, top, right, bottom in protected):
                raise ValueError("天空清理区域与 V2 保护区重叠")
            adjusted, removed, fringe = sky_cleanup(score, metric[area], light[area], observed=observed,
                                                     bright_sky_luma=region.get("bright_sky_luma"))
            delta = adjusted - observed
            record["bright_sky_fringe_pixels"] = fringe
            record["removed_islands"] = [
                {**blob, "box": [i + origin for i, origin in zip(blob["box"], (x0, y0, x0, y0))]}
                for blob in removed
            ]
        elif kind == "preserve":
            summary.append(record)
            continue
        else:
            raise ValueError(f"未知区域类型 {kind}")
        changed = np.abs(delta) > 1e-5
        target_out = out[area]
        starts = target_out if kind == "sky" else reference[area]
        target_out[changed] = np.maximum(starts[changed] + delta[changed] * score_to_depth, 0)
        record["pixels"] = int(np.count_nonzero(changed))
        summary.append(record)
    for record in summary:
        if record["kind"] == "preserve":
            x0, y0, x1, y1 = record["pixel_box"]
            area = np.s_[y0:y1, x0:x1]
            changed = int(np.count_nonzero(out[area] != reference[area]))
            if changed:
                raise ValueError(f"V2 保护区被改动 {record['label']}，{changed} 像素")
            record["pixels"] = changed
    return out, summary


def recompute(cache, original_dir, output, regions):
    metadata = json.loads((cache / "result.json").read_text(encoding="utf-8"))
    source = original_dir / metadata["source"]
    source_hash = digest(source)
    if source_hash != metadata["input_sha256"]:
        raise ValueError(f"原图与深度缓存来源不符 {source.name}")
    scale = json.loads((cache / "relative-depth-v1/scale.json").read_text(encoding="utf-8"))
    anchors = tuple(float(i) for i in scale["anchors"])
    reference = load_signal(cache, "v2.npz")
    with np.load(cache / "source-depth.npz", allow_pickle=False) as data:
        metric = data["depth"]
    with Image.open(source) as original:
        light = np.asarray(ImageOps.exif_transpose(original).convert("L"), dtype=np.float32)
    if reference.ndim != 2 or reference.shape != metric.shape or light.shape != reference.shape:
        raise ValueError("原图、V2、H+ 像素网格不一致")
    if not np.isfinite(reference).all() or not np.isfinite(anchors).all() or anchors[1] <= anchors[0]:
        raise ValueError("V2 缓存或色标无效")

    destination = output / cache.name / RESULT_DIR
    if destination.exists():
        raise FileExistsError(destination)
    fused, adopted = apply_regions(reference, metric, light, anchors, regions)
    if not np.isfinite(fused).all():
        raise ValueError("区域融合包含非有限值")
    width, height = reference.shape[1], reference.shape[0]
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix="regional-") as scratch:
        pending = Path(scratch) / RESULT_DIR
        pending.mkdir()
        png = pending / "fusion16.png"
        write_relative(pending, "fusion", fused, bounds=anchors, only=png.name)
        with png.open("rb") as stream:
            header = stream.read(29)
        if header[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">IIBB", header[16:26]) != (width, height, 16, 0):
            raise ValueError("融合 PNG 的尺寸或位深不符")
        with Image.open(png) as image:
            image.verify()
        write_color(pending / "fusion.png", to_score(fused, anchors))
        np.savez(pending / "fusion.npz", relative_inverse_depth=fused)
        summary = {
            "version": RESULT_DIR, "source": source.name, "source_sha256": source_hash,
            "size": [width, height], "anchors": anchors, "regions": adopted,
            "changed_pixels": int(np.count_nonzero(fused != reference)),
            "baseline_png_sha256": digest(cache / "merged16.png"), "png_sha256": digest(png),
        }
        (pending / "review.json").write_text(
            json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8",
        )
        pending.rename(destination)
    return summary


def main():
    parser = argparse.ArgumentParser(description="用缓存复算区域融合，并保留独立输出")
    parser.add_argument("--depth", type=Path, required=True, help="读取双模型缓存的批次目录")
    parser.add_argument("--images", type=Path, required=True, help="读取原始 JPEG 的目录")
    parser.add_argument("--regions", type=Path, required=True, help="源图与审核区域配置 JSON")
    parser.add_argument("--output", type=Path, required=True, help="写入此次结果的目录")
    parser.add_argument("--image", action="append", help="只运行指定任务名，可重复")
    args = parser.parse_args()
    cases = json.loads(args.regions.read_text(encoding="utf-8"))
    for image_id in dict.fromkeys(args.image or cases):
        if Path(image_id).name != image_id or image_id in (".", "..") or image_id not in cases:
            parser.error(f"未配置区域的任务 {image_id}")
        result = recompute(args.depth / image_id, args.images, args.output, cases[image_id])
        counts = [(row["label"], row["pixels"], row.get("accepted"), len(row.get("removed_islands", [])))
                  for row in result["regions"]]
        print(result["source"], result["changed_pixels"], counts, flush=True)


if __name__ == "__main__":
    main()
