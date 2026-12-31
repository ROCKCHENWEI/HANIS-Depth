# [INPUT]: 原图、模型接口、已有批次缓存及可选保护区域。
# [OUTPUT]: 同标尺预览、原尺寸深度、拟合诊断与区域帧数据。
# [POS]: 桌面与命令行共用的图片深度入口。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from depth_pro_2.utils import load_rgb
from depth_scale import PALETTE, SDQH0149_WINDOW, align, photo_regions, statistics, to_score, write_color
from hanis_video import verify_header
from image_depth import inverse_metric, normalized, sample_stride, write_relative
from recompute_regional import apply_regions, coordinates


def atomic_array(target, **arrays):
    with TemporaryDirectory(dir=target.parent, prefix=".npz-") as scratch:
        pending = Path(scratch) / target.name
        np.savez(pending, **arrays)
        pending.replace(target)


def read_cached(job, source, shape, mode):
    if not source:
        return None
    cache = Path(source)
    record = json.loads((cache / "result.json").read_text(encoding="utf-8"))
    if record.get("input_sha256") != job.record["input_sha256"]:
        raise ValueError("旧缓存与当前原图的指纹不符")
    if (record.get("height"), record.get("width")) != shape:
        raise ValueError("旧缓存尺寸与原图不符")
    wanted = ["v2.npz"] if mode == "v2" else ["source-depth.npz"] if mode == "hplus" else ["v2.npz","source-depth.npz"]
    for name in wanted:
        path = job.root / "models" / name
        if not path.exists():
            with TemporaryDirectory(dir=path.parent, prefix=".import-") as temporary:
                pending = Path(temporary) / name
                shutil.copy2(cache / name, pending)
                pending.replace(path)
    return cache


def get_arrays(job, models, rgb, focal, mode, cache, status):
    folder = job.root / "models"
    folder.mkdir(exist_ok=True)
    source = read_cached(job, cache, rgb.shape[:2], mode)
    v, z, size = None, None, None
    if mode in ("v2", "regional"):
        job.cancelled()
        status("V2 图片推理", 0, 1)
        path = folder / "v2.npz"
        if not path.is_file():
            v, size = models.photo_v2(rgb)
            atomic_array(path, relative_inverse_depth=v, inference_size=size)
        else:
            with np.load(path, allow_pickle=False) as data:
                v = data["relative_inverse_depth"]
                size = tuple(map(int, data["inference_size"]))
        if v.shape != rgb.shape[:2] or not np.isfinite(v).all():
            raise ValueError("V2 原尺寸缓存无效")
    if mode in ("hplus", "regional"):
        job.cancelled()
        status("H+ 图片推理", 0, 1)
        path = folder / "source-depth.npz"
        if not path.is_file():
            z, focal = models.photo_metric(rgb, focal)
            atomic_array(path, depth=z, focallength_px=np.float32(focal))
        else:
            with np.load(path, allow_pickle=False) as data:
                z, focal = data["depth"], float(data["focallength_px"])
        valid = (z > 0) & (~np.isnan(z))
        if z.shape != rgb.shape[:2] or not valid.all() or not (np.isfinite(focal) and focal > 0):
            raise ValueError("H+ 原尺寸缓存或相机焦距无效")
    return v, z, size, focal, source


def photo_depth_views(pending, v, z, source, curated):
    if v is not None:
        _, bounds = normalized(v)
        bounds = tuple(map(float, bounds))
    else:
        _, bounds = normalized(inverse_metric(z))
        bounds = tuple(map(float, bounds))
    if bounds[1] <= bounds[0]:
        bounds = (bounds[0], bounds[0] + 1e-8)
    if v is not None:
        write_color(pending / "v2.png", to_score(v, bounds))
        write_relative(pending, "v2", v, bounds=bounds, only="v216.png")
    alignment = None
    if z is not None:
        h = inverse_metric(z)
        _, hb = normalized(h)
        h_bounds = tuple(map(float, hb))
        if h_bounds[1] <= h_bounds[0]:
            h_bounds = (h_bounds[0], h_bounds[0] + 1e-8)
        if v is None:
            write_color(pending / "hplus.png", to_score(h, h_bounds))
        else:
            step = sample_stride(v)
            sample = np.s_[::step, ::step]
            finite = np.isfinite(z)
            safe_h = np.where(finite[sample], h[sample], np.nan)
            excluded = (SDQH0149_WINDOW, *(item[2] for item in curated)) if curated else ()
            alignment = align(to_score(v[sample], bounds), safe_h, step, excluded)
            if "a" in alignment:
                write_color(pending / "hplus.png", np.where(finite, alignment["a"] * h + alignment["b"], np.nan))
            else:
                write_color(pending / "hplus.png", to_score(h, h_bounds))
        write_relative(pending, "hplus", h, bounds=h_bounds, only="hplus16.png")
    if source and (source / "relative-depth-v1/scale.json").is_file():
        previous = json.loads((source / "relative-depth-v1/scale.json").read_text(encoding="utf-8"))
        if v is not None and np.allclose(previous["anchors"], bounds, rtol=1e-6, atol=1e-8):
            for name in ("fusion-100.png", "fusion-140.png"):
                file = source / "relative-depth-v1" / name
                if file.is_file():
                    shutil.copy2(file, pending / name)
    return bounds, alignment


def regions_for(rgb, boxes):
    height, width = rgb.shape[:2]
    result = []
    radius = 2 * round(min(92, max(18, min(rgb.shape[:2]) * .019)) / 2)
    if min(width, height) > 2 * radius + 20:
        result.append({"label":"自动边缘","kind":"edge","box":[0,0,1,1],"radius":radius,"sky_edge":True})
    for i, box in enumerate(boxes):
        kind = box["kind"]
        if kind not in ("preserve", "sky"):
            raise ValueError("只能画 V2 保护区或确认天空")
        x0, y0, x1, y1 = coordinates(box["box"], width, height)
        if min(x1 - x0, y1 - y0) < 8:
            raise ValueError("区域至少需 8 × 8 原图像素")
        label = box.get("label") or ("V2 保护区" if kind == "preserve" else "确认天空")
        item = {"label":f"{i+1} {label}", "kind":kind, "box":box["box"]}
        if kind == "sky":
            item["bright_sky_luma"] = 245
        result.append(item)
    return result


def approved_boxes(job, cache, curated, width, height):
    if cache:
        review = cache / "regional-fusion-v1/review.json"
        if review.is_file():
            record = json.loads(review.read_text(encoding="utf-8"))
            if record.get("source_sha256") == job.record["input_sha256"]:
                return [{key:item[key] for key in ("kind","box","label")} for item in record["regions"]
                        if item["kind"] in ("preserve","sky")]
    if curated:
        x0, y0, x1, y1 = SDQH0149_WINDOW
        return [{"kind":"preserve","box":[x0/width,y0/height,x1/width,y1/height],"label":"海面与窗框"}]
    return []


def run_photo(job, models, status, regions=None):
    rgb, focal = load_rgb(job.source)
    height, width = rgb.shape[:2]
    options = job.record["options"]
    mode = options["mode"]
    boxes = job.record.get("boxes") if regions is None else regions
    v, z, inference_size, focal, reused = get_arrays(job, models, rgb, focal, mode,
                                                    options.get("reuse_cache"), status)
    curated = photo_regions(job.source, (height, width))
    if boxes is None:
        boxes = approved_boxes(job, reused, curated, width, height) if mode == "regional" else []
    job.cancelled()
    has_original = job.root / "original.jpg"
    if not has_original.exists():
        with TemporaryDirectory(dir=job.root, prefix=".original-") as scratch:
            path = Path(scratch) / has_original.name
            Image.fromarray(rgb).save(path, quality=94, subsampling=0)
            path.replace(has_original)
    exports = job.root / "exports"
    exports.mkdir(exist_ok=True)
    revision = max((int(path.name) for path in exports.iterdir() if path.name.isdigit()), default=0) + 1
    with TemporaryDirectory(dir=job.root, prefix=".photo-") as scratch:
        pending = Path(scratch)
        bounds, alignment = photo_depth_views(pending, v, z, reused, curated)
        Image.fromarray(PALETTE[None, ...]).save(pending / "legend.png")
        region_stats = []
        if mode == "regional":
            status("核验并融合局部边缘", 0, 1)
            light = np.asarray(Image.fromarray(rgb).convert("L"), dtype=np.float32)
            regions = regions_for(rgb, boxes)
            fused, updated = apply_regions(v, z, light, bounds, regions, audit=True)
            write_color(pending / "regional.png", to_score(fused, bounds))
            write_relative(pending, "regional", fused, bounds=bounds, only="regional16.png")
            np.savez(pending / "regional.npz", relative_inverse_depth=fused)
            for region in updated:
                x0, y0, x1, y1 = region["pixel_box"]
                view = np.s_[y0:y1:4, x0:x1:4]
                region_stats.append({**region, "v2":statistics(to_score(v[view], bounds)),
                                     "regional":statistics(to_score(fused[view], bounds))})
        for file in pending.glob("*16.png"):
            verify_header(file, (width, height))
            with Image.open(file) as image:
                image.verify()
        job.cancelled()
        final = exports / f"{revision:04d}"
        pending.rename(final)

    outputs = {"original":{"path":"original.jpg"}}
    for key, preview, data in (("v2","v2.png","v216.png"), ("hplus","hplus.png","hplus16.png"),
                               ("regional","regional.png","regional16.png"), ("legacy100","fusion-100.png",None),
                               ("legacy140","fusion-140.png",None), ("legend","legend.png",None)):
        if (final / preview).is_file():
            outputs[key] = {"path":(final / preview).relative_to(job.root).as_posix()}
            if data:
                outputs[key]["download"] = (final / data).relative_to(job.root).as_posix()
    if z is not None:
        outputs["hplus"]["raw"] = "models/source-depth.npz"
    if v is not None:
        outputs["v2"]["raw"] = "models/v2.npz"
    if mode == "regional":
        outputs["regional"]["raw"] = (final / "regional.npz").relative_to(job.root).as_posix()
    job.save(outputs=outputs, boxes=boxes, media={"size":[width,height], "v2_size":inference_size,
             "focal_px":focal, "anchors":bounds, "alignment":alignment, "regions":region_stats})
    return outputs
