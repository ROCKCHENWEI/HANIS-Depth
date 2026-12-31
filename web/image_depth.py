# [INPUT]: 当前 Python 环境、V2 权重和 H+ 米制深度。
# [OUTPUT]: 深度图、同尺寸融合数据和 V2 分位锚点。
# [POS]: 由网页服务调用。融合保留 V2 的全局层次，采用 H+ 的前景高频。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image, PngImagePlugin

from depth_pro_2.cli import COLOR_LUT
from depth_pro_2 import load_rgb


V2_ROOT = Path(__file__).resolve().parents[1] / "models/v2"


def predict_v2(source, directory):
    if not (V2_ROOT / "model.safetensors").is_file():
        raise RuntimeError("V2 本地 Python 环境或权重缺失。")
    pixels, _ = load_rgb(source)
    array = directory / "v2-rgb.npy"
    try:
        np.save(array, pixels)
        del pixels
        subprocess.run(
            [sys.executable, Path(__file__).with_name("depth_anything.py"), array,
             directory / "v2.npz", V2_ROOT],
            env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                 "PYTORCH_ENABLE_MPS_FALLBACK": "1"},
            check=True, timeout=900,
        )
        with np.load(directory / "v2.npz", allow_pickle=False) as payload:
            values = payload["relative_inverse_depth"]
            width, height = (int(value) for value in payload["inference_size"])
    finally:
        array.unlink(missing_ok=True)
    write_relative(directory, "v2", values)
    return values, (width, height)


def sample_stride(values):
    return max(1, round(min(values.shape) / 675))


def percentile_bounds(sample):
    finite = sample[np.isfinite(sample)]
    if not finite.size:
        raise ValueError("没有有效的逆深度样本")
    return np.quantile(finite, [.02, .98]).astype(np.float32)


def normalized(values):
    stride = sample_stride(values)
    lo, hi = percentile_bounds(values[::stride, ::stride])
    if hi <= lo:
        # 仅占少数的前景或孔洞可能落在分位区间之外。
        lo, hi = np.min(values), np.max(values)
    return (values - lo) / max(np.float32(1e-8), hi - lo), (lo, hi)


def inverse_metric(depth):
    usable = (depth > 0) & np.isfinite(depth)
    return np.divide(1, depth, out=np.zeros_like(depth), where=usable)


def color_relative(signal, path):
    scaled, _ = normalized(signal)
    indices = (np.clip(scaled, 0, 1) * 255).astype(np.uint8)
    Image.fromarray(COLOR_LUT[indices]).save(path, compress_level=2)


def write_relative(directory, stem, signal, *, bounds=None, only=None):
    if bounds is None:
        scaled, (lo, hi) = normalized(signal)
    else:
        lo, hi = bounds
        scaled = (signal - lo) / max(np.float32(1e-8), hi - lo)
    scaled = np.clip(scaled, 0, 1)
    if only in (None, f"{stem}.png"):
        indices = (scaled * 255).astype(np.uint8)
        Image.fromarray(COLOR_LUT[indices]).save(directory / f"{stem}.png", compress_level=2)
    if only in (None, f"{stem}16.png"):
        info = PngImagePlugin.PngInfo()
        info.add_text("DepthEncoding", "relative inverse depth; brighter is nearer")
        info.add_text("ScaleClamp", f"{float(lo):.9g}, {float(hi):.9g}")
        Image.fromarray(np.rint(scaled * 65535).astype(np.uint16)).save(
            directory / f"{stem}16.png", pnginfo=info, compress_level=2,
        )


def merge_depth(relative, metric):
    if relative.shape != metric.shape or not np.isfinite(relative).all():
        raise ValueError("Depth maps must share the original image grid")
    near, (lo, hi) = normalized(relative)
    weights = np.clip((near - .70) / .25, 0, 1)
    weights *= weights * (3 - 2 * weights)
    inverse = inverse_metric(metric)
    usable = inverse > 0
    hplus, _ = normalized(inverse)
    hplus = np.clip(hplus, 0, 1)
    # 高通仅改变局部起伏，权重为零时保留 V2 原始数值。
    radius = max(4, round(min(relative.shape) / 300))
    height, width = relative.shape
    image = Image.fromarray(hplus)
    small = image.resize((max(1, width // radius), max(1, height // radius)), Image.Resampling.BOX)
    smooth = np.asarray(small.resize((width, height), Image.Resampling.BILINEAR))
    detail = np.clip(hplus - smooth, -.12, .12)
    # 孔洞边缘常有不可靠的高频。仅使用邻域也有效的 H+ 结果。
    valid = Image.fromarray(usable.astype(np.float32))
    valid = valid.resize(small.size, Image.Resampling.BOX).resize((width, height), Image.Resampling.BILINEAR)
    weights *= usable & (np.asarray(valid) > .99)
    return np.maximum(relative + detail * weights * np.float32(.8 * (hi - lo)), 0)
