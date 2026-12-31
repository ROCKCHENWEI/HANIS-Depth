# [INPUT]: V2 原始逆深度、H+ 米制 Z、已保存融合和对照原图。
# [OUTPUT]: 同标尺 Cividis 预览、H+ 对齐诊断和原尺寸取样框分位。
# [POS]: 对照页首次打开时分析已完成的图片任务。缓存与原模型输出分开。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

from hashlib import file_digest
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from matplotlib import colormaps
import numpy as np
from PIL import Image

from fusion_preset import at_strength, load_signal
from image_depth import percentile_bounds, sample_stride


PALETTE = colormaps["cividis"](np.linspace(0, 1, 256), bytes=True)[:, :3].copy()
FUSION_STRENGTHS = (100, 140)
CACHE = "relative-depth-v1"
OUTPUTS = {
    "relative-scale.json": ("scale.json", "application/json; charset=utf-8"),
    "relative-legend.png": ("legend.png", "image/png"),
    "relative-v2.png": ("v2.png", "image/png"),
    "relative-hplus.png": ("hplus.png", "image/png"),
    **{
        f"relative-fusion-{strength}.png": (f"fusion-{strength}.png", "image/png")
        for strength in FUSION_STRENGTHS
    },
}
SDQH0149_SHA = "2143a2c86bbce67b7014149eaede032b0f820983b7566a76d53ba22332579c7f"
# 坐标采用转正后的原图像素。角色同时决定取样标签和联动位置。
SDQH0149_REGIONS = (
    ("sea", "海面", (5120, 1680, 5410, 1880), "V2 · 保护区", 5, .85, .43),
    ("frame", "窗框", (3798, 1450, 3890, 1810), "V2 · 保护区", 5, .621, .40),
    ("cup", "杯口", (4150, 3370, 4350, 3450), "H+ · 边缘细化", 10, .685, .843),
    ("table", "桌沿", (4200, 4010, 4740, 4118), "H+ · 边缘细化", 8, .716, .968),
    ("chair", "椅背", (4650, 3160, 4930, 3360), "H+ · 边缘细化", 8, .773, .792),
    ("middle", "室内桌椅", (2780, 2800, 3300, 2960), "V2 · 中景桌面", 2.5, .55, .71),
)
SDQH0149_WINDOW = (1680, 1090, 5960, 1980)


def available(files):
    return all(name in files for name in ("v2.npz", "hplus.npz", "merged.npz"))


def to_score(values, bounds):
    lo, hi = bounds
    return (values - lo) * (100.0 / (hi - lo))


def statistics(values):
    finite = values[np.isfinite(values)]
    quantiles = [float(q) for q in np.quantile(finite, (.1, .5, .9))] if finite.size else None
    return {"quantiles": quantiles, "valid": 100.0 * finite.size / values.size}


def color_pixels(score):
    valid = np.isfinite(score)
    scaled = np.clip(np.where(valid, score, 0), 0, 100)
    # 使用先乘 255 再除 100 的查表规则，避免中点受浮点近似影响。
    indices = np.floor(scaled * 255 / 100 + .5).astype(np.uint8)
    rgb = PALETTE[indices]
    if valid.all():
        return rgb
    return np.dstack((rgb, valid.astype(np.uint8) * 255))


def overlaps(box, other):
    x1, y1, x2, y2 = box
    left, top, right, bottom = other
    return x1 < right and y1 < bottom and x2 > left and y2 > top


def calibration_tiles(reference, inverse, stride, excluded, subdivisions=1):
    paired = np.isfinite(reference) & np.isfinite(inverse)
    if not paired.any():
        return [], []
    lo, hi = np.quantile(inverse[paired], (.02, .98))
    if hi <= lo:
        return [], []
    rows, columns = (np.array_split(np.arange(length), min(parts, length))
                     for length, parts in zip(reference.shape, (16, 24)))
    train, validation = [], []
    for j, ys in enumerate(rows):
        for i, xs in enumerate(columns):
            target = validation if (i + 3 * j) % 4 == 0 else train
            for y in np.array_split(ys, min(subdivisions, len(ys))):
                for x in np.array_split(xs, min(subdivisions, len(xs))):
                    x1, x2 = int(x[0]), int(x[-1] + 1)
                    y1, y2 = int(y[0]), int(y[-1] + 1)
                    box = tuple(value * stride for value in (x1, y1, x2, y2))
                    region = (slice(y1, y2), slice(x1, x2))
                    valid = paired[region]
                    if valid.size < 16 or valid.mean() < .95 or any(overlaps(box, item) for item in excluded):
                        continue
                    q_ref = np.quantile(reference[region][valid], (.1, .5, .9))
                    q_inv = np.quantile(inverse[region][valid], (.1, .5, .9))
                    if q_ref[2] - q_ref[0] <= 12 and q_inv[2] - q_inv[0] <= .12 * (hi - lo):
                        target.append((q_inv[1], q_ref[1]))
    return train, validation


def rank(values):
    _, inverse, count = np.unique(values, return_inverse=True, return_counts=True)
    return (np.cumsum(count) - (count - 1) / 2)[inverse]


def spearman(one, other):
    first, second = rank(one), rank(other)
    if not np.ptp(first) or not np.ptp(second):
        return None
    return float(np.corrcoef(first, second)[0, 1])


def heldout_errors(validation, a, b):
    x_val, y_val = np.asarray(validation, dtype=np.float64).T
    candidate = a * x_val + b
    p50, p90 = np.quantile(np.abs(candidate - y_val), (.5, .90))
    return float(p50), float(p90), spearman(candidate, y_val)


def agreement_passes(p50, p90, rho):
    return p50 <= 5 and p90 <= 15 and rho is not None and rho >= .85


def align(reference, inverse, stride, excluded, subdivisions=1):
    train, validation = calibration_tiles(reference, inverse, stride, excluded, subdivisions)
    result = {"state": "unavailable", "train": len(train), "validation": len(validation)}
    if len(train) < 2 or not validation:
        return result
    x, y = np.asarray(train, dtype=np.float64).T
    if np.ptp(x) <= np.finfo(np.float32).eps:
        return result
    design = np.column_stack((x, np.ones_like(x)))
    fit = np.linalg.lstsq(design, y, rcond=None)[0]
    for _ in range(50):
        error = np.abs(design @ fit - y)
        weight = np.sqrt(np.minimum(1., 5 / np.maximum(error, 1e-10)))
        updated = np.linalg.lstsq(design * weight[:, None], y * weight, rcond=None)[0]
        if np.allclose(updated, fit, rtol=1e-8, atol=1e-8):
            fit = updated
            break
        fit = updated
    a, b = fit
    if a <= 0 or not np.isfinite(fit).all():
        return result

    p50, p90, rho = heldout_errors(validation, a, b)
    span = float(np.diff(np.quantile(y, (.1, .9)))[0])
    passed = (len(train) >= 30 and len(validation) >= 12 and span >= 40
              and agreement_passes(p50, p90, rho))
    return {**result, "state": "passed" if passed else "diagnostic", "a": float(a),
            "b": float(b), "p50": float(p50), "p90": float(p90), "rho": rho, "span": span}


def photo_regions(reference, shape):
    if reference is None or shape != (4128, 6192):
        return ()
    with reference.open("rb") as source:
        return SDQH0149_REGIONS if file_digest(source, "sha256").hexdigest() == SDQH0149_SHA else ()


def write_color(path, score):
    Image.fromarray(color_pixels(score)).save(path, compress_level=2)


def build(directory, reference):
    path = directory / CACHE
    if path.is_dir():
        return path
    v2 = load_signal(directory, "v2.npz")
    fusion = load_signal(directory, "merged.npz")
    with np.load(directory / "source-depth.npz", allow_pickle=False) as data:
        metric = data["depth"]
    if v2.ndim != 2 or v2.shape != metric.shape or v2.shape != fusion.shape:
        raise ValueError("深度数组与原图像素网格不一致")
    height, width = v2.shape
    stride = sample_stride(v2)
    sampling = (slice(None, None, stride),) * 2
    anchors = percentile_bounds(v2[sampling])
    if anchors[1] <= anchors[0]:
        raise ValueError("V2 的 P02 与 P98 重合")
    regions = photo_regions(reference, v2.shape)
    excluded = (SDQH0149_WINDOW, *(item[2] for item in regions)) if regions else ()
    metric_sample = metric[sampling]
    with np.errstate(over="ignore", divide="ignore"):
        inv_sample = np.divide(1, metric_sample, out=np.full_like(metric_sample, np.nan),
                               where=np.isfinite(metric_sample) & (metric_sample > 0))
    alignment = align(to_score(v2[sampling], anchors), inv_sample, stride, excluded)
    metadata = {
        "palette": "Cividis",
        "size": [width, height],
        "anchors": [float(value) for value in anchors],
        "alignment": alignment,
        "regions": [],
    }
    with TemporaryDirectory(dir=directory, prefix="relative-") as scratch:
        pending = Path(scratch) / CACHE
        pending.mkdir()
        Image.fromarray(PALETTE[None, ...]).save(pending / "legend.png")
        write_color(pending / "v2.png", to_score(v2, anchors))
        if "a" in alignment:
            with np.errstate(over="ignore", divide="ignore"):
                hplus = np.divide(alignment["a"], metric, out=np.full_like(metric, np.nan),
                                  where=np.isfinite(metric) & (metric > 0)) + alignment["b"]
            write_color(pending / "hplus.png", hplus)
        else:
            hplus = None
        stronger = at_strength(v2, fusion, FUSION_STRENGTHS[1])
        for strength, values in zip(FUSION_STRENGTHS, (fusion, stronger)):
            write_color(pending / f"fusion-{strength}.png", to_score(values, anchors))
        for key, label, box, role, zoom, x, y in regions:
            x1, y1, x2, y2 = box
            roi = (slice(y1, y2), slice(x1, x2))
            metadata["regions"].append({
                "key": key, "label": label, "box": box, "role": role, "view": (zoom, x, y),
                "values": {
                    "v2": statistics(to_score(v2[roi], anchors)),
                    "hplus": statistics(hplus[roi]) if hplus is not None else None,
                    "100": statistics(to_score(fusion[roi], anchors)),
                    "140": statistics(to_score(stronger[roi], anchors)),
                },
            })
        (pending / "scale.json").write_text(
            json.dumps(metadata, ensure_ascii=False, allow_nan=False), encoding="utf-8",
        )
        pending.rename(path)
    return path
