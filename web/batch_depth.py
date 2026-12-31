# [INPUT]: JPEG 数据集、网页深度流程和可选的已验收结果。
# [OUTPUT]: 规划、原尺寸双模型批次、逐图状态及可复验报告。
# [POS]: HANIS 的命令行入口。运行批次时使用 macOS 文件锁。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import argparse
from collections import Counter
from hashlib import file_digest
import json
import logging
from pathlib import Path
from shutil import copyfile
import struct
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

import numpy as np
from PIL import Image

import depth_scale
from image_depth import percentile_bounds, sample_stride
from server import DepthPipeline, Job, PHOTO_FILES


VERSION = "hanis-v1"
MODEL_FILES = tuple(info[0] for group in PHOTO_FILES.values() for info in group.values())
LOGGER = logging.getLogger("hanis")


def sha256(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def inventory(root):
    images = sorted(p for p in root.rglob("*")
                    if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg"})
    entries = [(p, p.relative_to(root).with_suffix("")) for p in images]
    destinations = [item.as_posix().casefold() for _, item in entries]
    names = set(destinations)
    if "." in names or len(names) != len(entries) or any(
        parent.as_posix().casefold() in names for _, item in entries for parent in item.parents
    ):
        raise ValueError("存在同名或互相嵌套的输出路径")
    return entries


def check_signature(record, checksum):
    if record.get("status") != "ok" or record.get("input_sha256") != checksum:
        raise ValueError("已有结果来源未验证或输入已变化，请使用其他输出目录")


def source_shape(path):
    with Image.open(path) as image:
        if image.format != "JPEG":
            raise ValueError("输入内容不是 JPEG")
        return image.size[::-1] if image.getexif().get(274, 1) in (5, 6, 7, 8) else image.size


def verify_png(path, size, gray16=False):
    with Image.open(path) as image:
        if image.format != "PNG" or image.size != size:
            raise ValueError(f"PNG 尺寸或格式异常：{path.name}")
        image.verify()
    if gray16:
        with path.open("rb") as source:
            header = source.read(26)
        if header[12:16] != b"IHDR" or struct.unpack(">IIBB", header[16:26]) != (*size, 16, 0):
            raise ValueError(f"PNG 不是 16 位灰度：{path.name}")


def verify_output(folder, size, curated):
    for name in ("v216.png", "source-depth16.png", "merged16.png"):
        verify_png(folder / name, size, gray16=True)
    for name in ("v2.png", "source-depth.png", "merged.png"):
        verify_png(folder / name, size)
    with np.load(folder / "source-depth.npz", allow_pickle=False) as values:
        metric = values["depth"]
    if metric.shape != size[::-1] or not np.any(np.isfinite(metric) & (metric > 0)):
        raise ValueError("H+ 原尺寸米制数据无效")
    del metric
    with np.load(folder / "v2.npz", allow_pickle=False) as values:
        v2, inference_size = values["relative_inverse_depth"], values["inference_size"]
    with np.load(folder / "merged.npz", allow_pickle=False) as values:
        fusion = values["relative_inverse_depth"]
    if v2.shape != size[::-1] or fusion.shape != v2.shape:
        raise ValueError("V2 或融合浮点数据尺寸异常")

    bundle = folder / depth_scale.CACHE
    scale = json.loads((bundle / "scale.json").read_text(encoding="utf-8"))
    stride = sample_stride(v2)
    lo, hi = percentile_bounds(v2[::stride, ::stride])
    if hi <= lo or scale["size"] != list(size) or scale["anchors"] != [float(lo), float(hi)]:
        raise ValueError("共同标尺与 V2 锚点不一致")
    state = scale["alignment"]["state"]
    if scale["palette"] != "Cividis" or state not in {"passed", "diagnostic", "unavailable"}:
        raise ValueError("共同色标或 H+ 对齐状态无效")
    verify_png(bundle / "legend.png", (256, 1))
    for name in ("v2.png", "fusion-100.png", "fusion-140.png"):
        verify_png(bundle / name, size)
    if state != "unavailable":
        verify_png(bundle / "hplus.png", size)

    with Image.open(folder / "merged16.png") as exported:
        gray = np.asarray(exported)
    for y in range(0, len(v2), 256):
        raw = v2[y:y + 256]
        merged = fusion[y:y + 256]
        if not np.isfinite(raw).all() or not np.isfinite(merged).all():
            raise ValueError("V2 或融合存在非有限值")
        if curated:
            stop = max(0, 3014 - y)
            baseline, retained = raw[:stop], merged[:stop]
        else:
            mask = (raw - lo) / max(np.float32(1e-8), hi - lo) <= .70
            baseline, retained = raw[mask], merged[mask]
        if not np.array_equal(baseline, retained):
            raise ValueError("融合修改了 V2 保护区")
        expected = np.rint(np.clip((merged - lo) / max(np.float32(1e-8), hi - lo), 0, 1) * 65535)
        if not np.array_equal(expected, gray[y:y + 256]):
            raise ValueError("默认 PNG 与 100% 浮点融合不一致")
    return list(map(int, inference_size)), scale["alignment"]


def curated_preset(record, checksum):
    return checksum == depth_scale.SDQH0149_SHA and (
        record.get("protection") == "sdqh0149" or record.get("mode") == "verified_saved_preset"
    )


def recheck_alignment(folder, image):
    v2 = depth_scale.load_signal(folder, "v2.npz")
    stride = sample_stride(v2)
    ref = v2[::stride, ::stride]
    score = depth_scale.to_score(ref, percentile_bounds(ref))
    regions = depth_scale.photo_regions(image, v2.shape)
    excluded = (depth_scale.SDQH0149_WINDOW, *(r[2] for r in regions)) if regions else ()
    with np.load(folder / "source-depth.npz", allow_pickle=False) as data:
        z = data["depth"][::stride, ::stride]
    with np.errstate(over="ignore", divide="ignore"):
        inverse = np.divide(1, z, out=np.full_like(z, np.nan), where=np.isfinite(z) & (z > 0))
    fit = depth_scale.align(score, inverse, stride, excluded, subdivisions=2)
    _, holdout = depth_scale.calibration_tiles(score, inverse, stride, excluded)
    state = "still_diagnostic"
    coarse = None
    if "a" in fit and holdout:
        p50, p90, rho = depth_scale.heldout_errors(holdout, fit["a"], fit["b"])
        coarse = {"count": len(holdout), "p50": p50, "p90": p90, "rho": rho}
    if fit["state"] == "passed":
        state = "fine_passed"
        if coarse and coarse["count"] >= 12 and depth_scale.agreement_passes(p50, p90, rho):
            state = "both_scales_passed"
    return {"state": state, "fine": fit, "original_holdout": coarse}


def process(pipeline, image, destination, reusable, size, checksum):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".hanis-", dir=destination.parent) as folder:
        stage = Path(folder) / "result"
        stage.mkdir()
        curated = False
        if reusable and reusable.is_dir():
            saved = json.loads((reusable / "result.json").read_text(encoding="utf-8"))
            check_signature(saved, checksum)
            curated = curated_preset(saved, checksum)
            for name in MODEL_FILES:
                copyfile(reusable / name, stage / name)
            mode = "reuse"
        else:
            local = stage / "source.jpg"
            local.symlink_to(image)
            try:
                _, failed, _ = pipeline.photo_results(Job(stage, image.stem), local, "compare")
            finally:
                local.unlink()
            if failed:
                raise ValueError("模型阶段未完成：" + "、".join(failed))
            mode = "inference"

        depth_scale.build(stage, image)
        inference_size, alignment = verify_output(stage, size, curated)
        if sha256(image) != checksum:
            raise ValueError("处理期间输入已变化")
        record = {"pipeline": VERSION, "status": "ok", "mode": mode, "input_sha256": checksum,
                  "size": size, "v2_inference_size": inference_size, "alignment": alignment,
                  "protection": "sdqh0149" if curated else "v2_near_gate"}
        (stage / "result.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        stage.rename(destination)
        return mode, inference_size, alignment


def execute(action, entries, output, reuse, recheck):
    pipeline = DepthPipeline()
    trail = None
    if action == "run":
        trail = (output / f"hanis-{uuid4().hex[:12]}.jsonl").open("x", encoding="utf-8")
        print(f"运行记录 {trail.name}", flush=True)
    rows = []
    try:
        for index, (image, relative) in enumerate(entries, 1):
            started = time.monotonic()
            target = output / relative
            row = {"source": str(relative.parent / image.name), "output": str(relative)}
            try:
                size, checksum = source_shape(image), sha256(image)
                if not target.resolve().is_relative_to(output) or target.is_symlink():
                    raise ValueError("输出路径通过链接指向目标目录之外")
                if action == "verify" or target.exists():
                    saved = json.loads((target / "result.json").read_text(encoding="utf-8"))
                    check_signature(saved, checksum)
                    inference_size, alignment = verify_output(target, size, curated_preset(saved, checksum))
                    mode = "verified"
                else:
                    cached = reuse / relative if reuse else None
                    mode, inference_size, alignment = process(pipeline, image, target, cached, size, checksum)
                row.update(status="ok", mode=mode, size=size,
                           v2_inference_size=inference_size, alignment=alignment)
                if recheck and alignment["state"] == "diagnostic":
                    row["recheck"] = recheck_alignment(target, image)
            except Exception as error:
                row.update(status="error", detail=f"{type(error).__name__}: {error}")
                LOGGER.error("%s：%s", row["source"], row["detail"])
            row["seconds"] = round(time.monotonic() - started, 2)
            rows.append(row)
            if trail:
                trail.write(json.dumps(row, ensure_ascii=False) + "\n")
                trail.flush()
            print(f"{index}/{len(entries)} {row['status']} {row['source']}", flush=True)
    finally:
        if trail:
            trail.close()
    return rows


def main():
    parser = argparse.ArgumentParser(description="HANIS 本机双模型深度批处理")
    parser.add_argument("action", choices=("plan", "run", "verify"))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--reuse-from", type=Path, help="仅 run 使用。复用指纹相同的已验收结果")
    parser.add_argument("--limit", type=int, help="只处理排序后的前 N 张")
    parser.add_argument("--report", type=Path, help="写入新 JSON 报告")
    parser.add_argument("--recheck-alignment", action="store_true", help="复核诊断候选，仅 verify 使用")
    args = parser.parse_args()
    source, output = args.input.resolve(), args.output.resolve()
    if not source.is_dir() or output.is_relative_to(source) or source.is_relative_to(output):
        parser.error("输入必须存在，且输入和输出目录必须分开")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit 至少为 1")
    if args.reuse_from and args.action != "run":
        parser.error("--reuse-from 仅用于 run")
    if args.recheck_alignment and args.action != "verify":
        parser.error("--recheck-alignment 仅用于 verify")
    if args.report and (args.report.exists() or args.report.is_symlink()):
        parser.error("报告路径已存在")
    reuse = args.reuse_from.resolve() if args.reuse_from else None
    if reuse and (not reuse.is_dir() or reuse == output):
        parser.error("复用目录必须存在，且与输出目录分开")
    try:
        entries = inventory(source)[:args.limit]
    except ValueError as error:
        parser.error(str(error))
    if not entries:
        parser.error("输入目录没有 JPEG")
    if args.action == "plan":
        rows = [{"source": str(image.relative_to(source)), "output": str(relative),
                 "status": "existing" if (output / relative).exists() else "pending"}
                for image, relative in entries]
    elif args.action == "run":
        import fcntl
        output.mkdir(parents=True, exist_ok=True)
        with (output / ".hanis.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.error("目标目录已有 HANIS 批次在运行")
            rows = execute(args.action, entries, output, reuse, False)
    else:
        rows = execute(args.action, entries, output, reuse, args.recheck_alignment)
    counts = Counter(row["status"] for row in rows)
    alignment = Counter(row["alignment"]["state"] for row in rows if row["status"] == "ok")
    summary = {"pipeline": VERSION, "action": args.action, "input": str(source),
               "output": str(output), "counts": dict(counts), "alignment": dict(alignment)}
    if args.recheck_alignment:
        summary["recheck"] = dict(Counter(row["recheck"]["state"] for row in rows if "recheck" in row))
    print(json.dumps(summary, ensure_ascii=False))
    if args.report:
        with args.report.open("x", encoding="utf-8") as report:
            json.dump({**summary, "images": rows}, report, ensure_ascii=False, indent=2)
    return int(bool(counts["error"]))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(main())
