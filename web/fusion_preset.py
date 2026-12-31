# [INPUT] 已保存的 V2 相对深度与 100% 融合深度。
# [OUTPUT] 浏览器实时预览数据、插值强度和原尺寸下载。
# [POS] 复用当前任务的两份深度数据。差值为零的区域保留 V2。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import gzip
import struct

import numpy as np

from depth_pro_2.cli import COLOR_LUT
from image_depth import normalized, write_relative


def load_signal(directory, name):
    with np.load(directory / name, allow_pickle=False) as result:
        return result["relative_inverse_depth"]


def available(files):
    return "v2.npz" in files and "merged.npz" in files


def encode_preview(directory, target, palette=COLOR_LUT):
    base = load_signal(directory, "v2.npz")
    full = load_signal(directory, "merged.npz")
    linear, (lo, hi) = normalized(base)
    delta = (full - base) / max(float(hi - lo), 1e-8)
    height, width = base.shape
    unit_base = max(float(np.max(np.abs(linear))), 1e-8) / 32760
    unit_delta = max(float(np.max(np.abs(delta))), 1e-8) / 32760
    with gzip.open(target, "wb", compresslevel=1) as stream:
        stream.write(struct.pack("<IIff", width, height, unit_base, unit_delta))
        stream.write(palette.tobytes())
        for signal, unit in ((linear, unit_base), (delta, unit_delta)):
            for stripe in np.array_split(signal, max(1, height // 128)):
                packed = np.rint(stripe / unit).clip(-32760, 32760).astype("<i2")
                stream.write(packed.tobytes())


def at_strength(base, full, strength):
    if strength == 100:
        return full
    return np.maximum(base + (full - base) * np.float32(strength / 100), 0)


def export_strength(directory, target, name, strength):
    base = load_signal(directory, "v2.npz")
    full = load_signal(directory, "merged.npz")
    adjusted = at_strength(base, full, strength)
    if name == "merged.npz":
        np.savez(target / name, relative_inverse_depth=adjusted)
    else:
        _, bounds = normalized(base)
        write_relative(target, "merged", adjusted, bounds=bounds, only=name)
    return target / name
