# [INPUT]: 每个镜头的原尺寸 16 位逆深度 PNG。
# [OUTPUT]: 每帧深度修正量及保持深度顺序的查找表。
# [POS]: HANIS 视频导出预设。从 PNG 估计前景共同波动。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import numpy as np
from PIL import Image


PRESET = "light-v1"
SIGMA = 2.5
RADIUS = 7
MAX_CORRECTION = 1.0
END_TAPER = 8
LEVELS = np.arange(65536, dtype=np.float64)


def smooth_corrections(shifts):
    trajectory = np.cumsum(shifts)
    steps = np.arange(-RADIUS, RADIUS + 1)
    weights = np.exp(-0.5 * (steps / SIGMA) ** 2)
    weights /= weights.sum()
    smoothed = np.convolve(np.pad(trajectory, RADIUS, mode="reflect"), weights, mode="valid")
    distance = np.minimum(np.arange(len(shifts)), np.arange(len(shifts))[::-1])
    return np.clip(smoothed - trajectory, -MAX_CORRECTION, MAX_CORRECTION) * np.minimum(distance / END_TAPER, 1)


def smoothstep(values):
    clipped = np.clip(values, 0, 1)
    return clipped * clipped * (3 - 2 * clipped)


def depth_lookup(correction):
    score = LEVELS * (100 / 65535)
    amount = smoothstep((score - 25) / 35) * smoothstep((100 - score) / 5)
    return np.rint(LEVELS + correction * amount * (65535 / 100)).astype(np.uint16)


def foreground_shift(previous, current):
    if min(current.shape) <= 12:
        return 0.0
    cy, cx = np.mgrid[6:current.shape[0]-6:6, 6:current.shape[1]-6:6].reshape(2, -1)
    py, px = np.mgrid[-3:4, -3:4].reshape(2, -1)
    yy, xx = cy[:, None] + py, cx[:, None] + px
    tiles = current[yy, xx]
    stable = (tiles.min(axis=1) >= 58) & (tiles.max(axis=1) <= 95) & (tiles.std(axis=1) >= .18)
    yy, xx, tiles = yy[stable], xx[stable], tiles[stable]
    if len(tiles) < 6:
        return 0.0
    # 先去均值匹配局部形状，再从匹配位置计算有符号分差。
    dy, dx = np.mgrid[-3:4, -3:4].reshape(2, -1)
    neighbors = previous[yy[:, None, :] + dy[None, :, None], xx[:, None, :] + dx[None, :, None]]
    bias = .015 * (np.abs(dx) + np.abs(dy))
    neighbor_shape = neighbors - neighbors.mean(axis=-1, keepdims=True)
    tile_shape = tiles - tiles.mean(axis=-1, keepdims=True)
    error = np.mean(np.abs(neighbor_shape - tile_shape[:, None, :]), axis=-1) + bias
    selected = error.argmin(axis=1)
    reliable = error[np.arange(len(tiles)), selected] < .4
    if reliable.sum() < 6:
        return 0.0
    changes = (tiles - neighbors[np.arange(len(tiles)), selected]).mean(axis=1)
    return float(np.median(changes[reliable]))


def estimate_corrections(job, plan, rows, seams, status):
    width, height = plan["size"]
    ratio = min(1, 482 / max(width, height))
    size = (max(1, round(width * ratio)), max(1, round(height * ratio)))
    corrections = []
    for first, last in zip(plan["cuts"], plan["cuts"][1:]):
        shifts = [0.0]
        previous = None
        for i in range(first, last):
            job.cancelled()
            with Image.open(job.root / rows[i]["file"]) as image:
                pixels = np.asarray(image.convert("F").resize(size, Image.Resampling.BOX)) * (100 / 65535)
            if previous is not None:
                shifts.append(foreground_shift(previous, pixels))
            previous = pixels
            if (i + 1) % 16 == 0 or i + 1 == len(rows):
                status("估计轻量去闪", i + 1, len(rows))
        curve = smooth_corrections(shifts)
        for seam in seams:
            if not first < seam < last:
                continue
            boundary = seam - first
            middle = (curve[boundary - 1] + curve[boundary]) / 2
            # 分段相邻两帧共用修正量，避免给已有接缝叠加色阶跳变。
            for point in range(max(1, boundary - 3), min(len(curve) - 1, boundary + 3)):
                weight = 1 - min(boundary - point - 1 if point < boundary else point - boundary, 3) / 3
                curve[point] += weight * (middle - curve[point])
            curve[boundary - 1:boundary + 1] = middle
        corrections.extend(curve.tolist())
    return corrections
