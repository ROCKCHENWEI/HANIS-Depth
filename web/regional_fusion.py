# [INPUT]: 同坐标的原图亮度、V2 分值、H+ 逆深度和批准的局部区域。
# [OUTPUT]: 通过边缘审查的局部融合、天空孤立斑点修正及采用统计。
# [POS]: 区域融合试算的纯数组算子。V2 提供深度平台，H+ 提供过渡形状。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import numpy as np


def sample_bilinear(image, x, y):
    xi, yi = x.astype(np.intp), y.astype(np.intp)
    dx, dy = (x - xi).astype(np.float32), (y - yi).astype(np.float32)
    top = image[yi, xi] * (1 - dx) + image[yi, xi + 1] * dx
    bottom = image[yi + 1, xi] * (1 - dx) + image[yi + 1, xi + 1] * dx
    return top * (1 - dy) + bottom * dy


def edge_seeds(inverse, enabled, radius):
    # 原尺寸梯度定位 H+ 边线，每个 4 × 4 格保留一个峰值。
    usable = np.where(np.isfinite(inverse), inverse, 0)
    gy, gx = np.gradient(usable)
    magnitude = np.hypot(gx, gy)
    ys, xs = np.nonzero(enabled & (magnitude >= .065) & np.isfinite(inverse))
    margin = radius + 8
    inside = ((ys >= margin) & (xs >= margin)
              & (ys < inverse.shape[0] - margin) & (xs < inverse.shape[1] - margin))
    xs, ys = xs[inside], ys[inside]
    mag = magnitude[ys, xs]
    nx, ny = gx[ys, xs] / mag, gy[ys, xs] / mag
    keep = ((mag >= sample_bilinear(magnitude, xs + nx * 2, ys + ny * 2))
            & (mag >= sample_bilinear(magnitude, xs - nx * 2, ys - ny * 2)))
    xs, ys, nx, ny, mag = (item[keep] for item in (xs, ys, nx, ny, mag))
    tile = ys // 4 * ((inverse.shape[1] + 3) // 4) + xs // 4
    order = np.lexsort((-mag, tile))
    selected = order[np.r_[True, np.diff(tile[order]) != 0]] if order.size else order
    return np.column_stack((xs[selected], ys[selected], nx[selected], ny[selected])).astype(np.float32)


def smooth(profile):
    return np.concatenate((profile[:, :1],
                           (profile[:, :-2] + 2 * profile[:, 1:-1] + profile[:, 2:]) / 4,
                           profile[:, -1:]), axis=1)


def band_weight(offsets, radius):
    x = np.clip((radius - np.abs(offsets)) / (radius * .38), 0, 1)
    return x * x * (3 - 2 * x)


def crossing(profile, t, level):
    hits = (profile[:, :-1] <= level) & (profile[:, 1:] > level)
    row = np.arange(profile.shape[0])
    index = hits.argmax(axis=1)
    fraction = (level - profile[row, index]) / np.maximum(
        profile[row, index + 1] - profile[row, index], 1e-8,
    )
    return t[index] + (t[index + 1] - t[index]) * fraction, hits.sum(axis=1)


def step_features(profile, t):
    left = np.median(profile[:, :4], axis=1)
    jump = np.median(profile[:, -4:], axis=1) - left
    unit = (smooth(profile) - left[:, None]) / np.maximum(jump[:, None], 1e-8)
    lo, have_lo = crossing(unit, t, .10)
    center, centers = crossing(unit, t, .50)
    hi, have_hi = crossing(unit, t, .90)
    return left, jump, unit, center, hi - lo, centers, (have_lo > 0) & (have_hi > 0)


def validate_seeds(base, inverse, light, seeds, radius, strict_photo=False):
    t = np.arange(-radius, radius + 1, 2, dtype=np.float32)
    x, y, nx, ny = (item[:, None, None] for item in seeds.T)
    k = np.array([-4, 0, 4], dtype=np.float32)[None, :, None]
    xx = x + nx * t - ny * k
    yy = y + ny * t + nx * k
    h_rays = sample_bilinear(inverse, xx, yy)
    valid = np.isfinite(h_rays).all(axis=(1, 2))
    # 无效邻域直接出局。计算阶段避免 NaN 扩散。
    h_rays = np.where(valid[:, None, None], h_rays, 0)
    v = np.median(sample_bilinear(base, xx, yy), axis=1)
    h = np.median(h_rays, axis=1)
    # H+ 的窄窗描述跃迁形状，V2 的宽窗提供场景两侧的平台。
    inner = np.abs(t) <= np.clip(radius * .39, 16, 34)
    hl, hj, hu, hc, hw, h_count, h_ends = step_features(h[:, inner], t[inner])
    vl, vj, _, _, vw, _, v_ends = step_features(v, t)
    h_center_rays = h_rays[:, :, inner]
    ray_jumps = np.median(h_center_rays[:, :, -4:], axis=2) - np.median(h_center_rays[:, :, :4], axis=2)
    photo = sample_bilinear(light, xx, yy)
    photo_slope = (photo[:, :, 2:] - photo[:, :, :-2]) / 2
    photo_coord = t[1:-1]
    close = np.abs(photo_coord[None, :] - hc[:, None]) <= 10
    peaks = np.argmax(np.where(close[:, None, :], np.abs(photo_slope), -1), axis=2)
    ridge = np.take_along_axis(photo_slope, peaks[:, :, None], axis=2)[:, :, 0]
    positions = photo_coord[peaks]
    aligned = ((np.min(np.abs(ridge), axis=1) >= 1.8)
               & (np.abs(np.sign(ridge).sum(axis=1)) == 3)
               & (np.ptp(positions, axis=1) <= 12))
    if strict_photo:
        # 原图邻域内更强的平行轮廓会让局部弱纹理的匹配不可靠。
        near = np.abs(photo_coord[None, :] - hc[:, None]) <= 32
        strongest = np.max(np.where(near[:, None, :], np.abs(photo_slope), 0), axis=2)
        aligned &= np.all(np.abs(ridge) >= .60 * strongest, axis=1)

    # 同向、单次穿越、近原图且更窄。检查混合后剖面的回摆。
    full_shape = (smooth(h) - hl[:, None]) / np.maximum(hj[:, None], 1e-8)
    correction = band_weight(t, radius) * (vl[:, None] + vj[:, None] * np.clip(full_shape, 0, 1) - v)
    old_reverse = np.maximum(-np.diff(smooth(v), axis=1), 0).sum(axis=1)
    new_reverse = np.maximum(-np.diff(smooth(v + correction), axis=1), 0).sum(axis=1)
    reverse_h = np.maximum(-np.diff(hu, axis=1), 0).sum(axis=1)
    keep = (valid & aligned & h_ends & v_ends & (hj >= 1.25) & (vj >= .65)
            & (np.min(ray_jumps, axis=1) >= .45 * hj)
            & (h_count == 1) & (np.abs(hc) <= 11) & (hw > 0)
            & (hw <= np.minimum(22, .80 * vw)) & (reverse_h <= .22)
            & (np.min(hu, axis=1) >= -.14) & (np.max(hu, axis=1) <= 1.14)
            & (np.min(full_shape, axis=1) >= -.26) & (np.max(full_shape, axis=1) <= 1.26)
            & (new_reverse <= np.maximum(.17 * vj + .14, old_reverse + .08)))
    return keep, (vl, vj, hl, hj), (vw, hw)


def deposit_edges(base, inverse, seeds, values, radius, correction, weights):
    t = np.arange(-radius, radius + 1, dtype=np.float32)[None, :, None]
    k = np.arange(-6, 7, dtype=np.float32)[None, None, :]
    x, y, nx, ny = (item[:, None, None] for item in seeds.T)
    xx = np.rint(x + nx * t - ny * k).astype(np.intp)
    yy = np.rint(y + ny * t + nx * k).astype(np.intp)
    vl, vj, hl, hj = (item[:, None, None] for item in values)
    pixels = inverse[yy, xx]
    valid = np.isfinite(pixels)
    unit = np.clip(np.where(valid, (pixels - hl) / hj, 0), 0, 1)
    gain = band_weight(t, radius) * np.square(np.maximum(0, 1 - np.abs(k) / 7))
    gain = np.broadcast_to(gain, valid.shape) * valid
    delta = vl + vj * unit - base[yy, xx]
    np.add.at(correction, (yy, xx), gain * delta)
    np.add.at(weights, (yy, xx), gain)


def smooth_correction(delta, inverse, selected):
    # 在 H+ 同一侧平均条带接缝。权重随逆深度差下降，避免跨过深度边线。
    h, w = delta.shape
    radius = 4
    padded_h = np.pad(inverse, radius, mode="edge")
    for step in (2, 4):
        padded = np.pad(delta, radius, mode="constant")
        total = delta * 2
        weight = np.full_like(delta, 2)
        for dy, dx in ((step, 0), (-step, 0), (0, step), (0, -step)):
            view = np.s_[radius+dy:radius+dy+h, radius+dx:radius+dx+w]
            diff = np.abs(padded_h[view] - inverse)
            mix = np.clip(1 - np.where(np.isfinite(diff), diff, .7) / .7, 0, 1)
            total += padded[view] * mix
            weight += mix
        delta[selected] = total[selected] / weight[selected]


def audit_correction(base, adjusted, candidates, radius):
    # 用二维合成后的结果重测同一批法线。发现新双边时，平滑退回 V2。
    penalty = np.zeros_like(base)
    t = np.arange(-radius, radius + 1, 2, dtype=np.float32)[None, :]
    dense = np.arange(-radius, radius + 1, dtype=np.float32)[None, :, None]
    tangent = np.arange(-7, 8, dtype=np.float32)[None, None, :]
    rejected = 0
    for seeds in candidates:
        x, y, nx, ny = (column[:, None] for column in seeds.T)
        xx, yy = x + nx * t, y + ny * t
        original = sample_bilinear(base, xx, yy)
        result = sample_bilinear(adjusted, xx, yy)
        _, jump, unit, _, _, crossings, _ = step_features(original, t[0])
        _, new_jump, new_unit, _, _, new_crossings, _ = step_features(result, t[0])
        excess = np.maximum(unit.max(axis=1) - 1, -unit.min(axis=1))
        new_excess = np.maximum(new_unit.max(axis=1) - 1, -new_unit.min(axis=1))
        bad = ((jump >= .65) & ((new_jump < .5 * jump)
               | (new_crossings > np.maximum(crossings, 1))
               | (new_excess > np.maximum(.15, excess + .04))))
        if not np.any(bad):
            continue
        rejected += int(bad.sum())
        x, y, nx, ny = (column[bad, None, None] for column in seeds.T)
        px = np.rint(x + nx * dense - ny * tangent).astype(np.intp)
        py = np.rint(y + ny * dense + nx * tangent).astype(np.intp)
        gain = band_weight(dense, radius) * np.clip((8 - np.abs(tangent)) / 3, 0, 1)
        np.maximum.at(penalty, (py, px), np.broadcast_to(gain, px.shape))
    return base + (adjusted - base) * (1 - penalty), rejected


def edge_transfer(base, inverse, light, enabled, radius, audit=False):
    if radius < 18 or radius % 2:
        raise ValueError("边缘剖面半径须为至少 18 的偶数")
    seeds = edge_seeds(inverse, enabled, radius)
    correction, weights = np.zeros_like(base), np.zeros_like(base)
    widths, candidates = [], []
    for start in range(0, len(seeds), 512):
        tile = seeds[start:start + 512]
        keep, depth, width = validate_seeds(base, inverse, light, tile, radius, strict_photo=audit)
        if np.any(keep):
            deposit_edges(base, inverse, tile[keep], [item[keep] for item in depth],
                          radius, correction, weights)
            widths.append(np.column_stack([item[keep] for item in width]))
            if audit:
                candidates.append(tile[keep])
    widths = np.concatenate(widths) if widths else np.zeros((0, 2))
    out = base.copy()
    selected = enabled & (weights > 0)
    correction[~selected] = 0
    correction[selected] /= np.maximum(weights[selected], .62)
    if len(widths):
        smooth_correction(correction, inverse, selected)
    out[selected] = np.clip(base[selected] + correction[selected],
                            np.min(base), np.max(base))
    rejected = 0
    if candidates:
        out, rejected = audit_correction(base, out, candidates, radius)
    return out, {
        "seeds": len(seeds),
        "accepted": len(widths),
        "postcheck_rejected": rejected,
        "pixels": int(np.count_nonzero(out != base)),
        "median_v2_width": float(np.median(widths[:, 0])) if len(widths) else None,
        "median_hplus_width": float(np.median(widths[:, 1])) if len(widths) else None,
    }


def islands(mask):
    height, width = mask.shape
    pending = mask.copy()
    for y, x in zip(*np.nonzero(mask)):
        if not pending[y, x]:
            continue
        pending[y, x] = False
        queue = [(y, x)]
        x0 = x1 = x
        y0 = y1 = y
        for yy, xx in queue:
            x0, x1 = min(x0, xx), max(x1, xx)
            y0, y1 = min(y0, yy), max(y1, yy)
            for j, i in ((yy - 1, xx), (yy + 1, xx), (yy, xx - 1), (yy, xx + 1)):
                if 0 <= j < height and 0 <= i < width and pending[j, i]:
                    pending[j, i] = False
                    queue.append((j, i))
        yield x0, y0, x1, y1, len(queue)


def sky_cleanup(base, metric, light, *, observed=None, bright_sky_luma=None):
    # 只修正独立的小岛。小岛、外圈与原图亮度须同时支持纯天空。
    step = 4
    usable_sky = np.isposinf(metric)
    sky_sample = base[::step, ::step][usable_sky[::step, ::step]]
    out = (base if observed is None else observed).copy()
    if not sky_sample.size:
        return out, [], 0
    sky_floor = float(np.median(sky_sample))
    removed = []
    for x0, y0, x1, y1, count in islands(base[::step, ::step] > sky_floor + .35):
        if not 3 <= count <= 1800:
            continue
        left, top = (x0 - 3) * step, (y0 - 3) * step
        right, bottom = (x1 + 4) * step, (y1 + 4) * step
        if left < 0 or top < 0 or right >= base.shape[1] or bottom >= base.shape[0]:
            continue
        area = np.s_[top:bottom, left:right]
        if not usable_sky[area].all() or np.ptp(light[area]) > 9:
            continue
        patch = base[area]
        rim = np.concatenate((patch[0], patch[-1], patch[:, 0], patch[:, -1]))
        level = float(np.median(rim))
        if np.max(np.abs(rim - level)) > .35 or abs(level - sky_floor) > .35:
            continue
        out[area] = level
        removed.append({"box": [int(i) for i in (left, top, right, bottom)],
                        "peak": float(patch.max()), "floor": level})
    fringe = 0
    if bright_sky_luma is not None:
        # 专用于人工确认的雾白天空。保留贴住 H+ 实体轮廓的两个像素。
        sky = usable_sky[2:-2, 2:-2].copy()
        sky &= usable_sky[:-4, 2:-2] & usable_sky[4:, 2:-2]
        sky &= usable_sky[2:-2, :-4] & usable_sky[2:-2, 4:]
        confidence = np.clip((light[2:-2, 2:-2] - bright_sky_luma) / (255 - bright_sky_luma), 0, 1)
        patch = out[2:-2, 2:-2]
        drop = np.maximum(patch - sky_floor, 0) * confidence * sky
        fringe = int(np.count_nonzero(drop > .35))
        patch -= drop
    return out, removed, fringe
