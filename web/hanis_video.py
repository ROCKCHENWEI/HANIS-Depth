# [INPUT]: MP4/MOV、连续 H+ 逆深度接口与 HANIS 项目目录。
# [OUTPUT]: 序列时间戳与原尺寸导出。去闪版另存 16 位序列和原版预览。
# [POS]: 用固定标尺与独立分段提交，实现可校验的逐帧续算。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

from contextlib import ExitStack
from fractions import Fraction
import json
from pathlib import Path
import shutil
import struct
from tempfile import TemporaryDirectory
from time import monotonic

import av
import numpy as np
from PIL import Image, PngImagePlugin

from depth_pro_2.utils import upright
from depth_scale import PALETTE
from hanis_deflicker import PRESET, depth_lookup, estimate_corrections
from hanis_task import fingerprint, write_json


RATES = (24, 25, 50)
SEGMENT = 96
VIDEO_EXTENSIONS = {".mp4", ".mov"}


def inspect_video(source, check, status=lambda *args: None):
    entries, positions, cuts = [], [], [0]
    prior = None
    with av.open(str(source)) as container:
        if not container.streams.video:
            raise ValueError("文件里没有视频轨道")
        track = container.streams.video[0]
        if track.codec_context.name not in ("h264", "hevc"):
            raise ValueError("视频需使用 H.264 或 HEVC 编码")
        track.thread_type = "AUTO"
        for index, frame in enumerate(container.decode(track)):
            check()
            if frame.pts is None or frame.time_base is None or frame.is_corrupt:
                raise ValueError(f"第 {index + 1} 帧缺少有效时间戳或帧已损坏")
            rotation = frame.rotation % 360
            if rotation not in (0, 90, 180, 270) or frame.interlaced_frame:
                raise ValueError("请选择逐行视频与标准方向信息")
            size = (frame.height, frame.width) if rotation in (90, 270) else (frame.width, frame.height)
            if index == 0:
                expected_size = size
                if min(size) < 2 or max(size) > 4096 or min(size) > 2160 or any(side % 2 for side in size):
                    raise ValueError("首版支持转正后最大 4096 × 2160 的偶数边长视频")
            if size != expected_size:
                raise ValueError("视频中途切换了像素尺寸")
            time = frame.pts * frame.time_base
            positions.append(time)
            entries.append([frame.pts, frame.time_base.numerator, frame.time_base.denominator])
            thumb = frame.reformat(width=96, height=54, format="gray").to_ndarray().astype(np.int16)
            histogram = np.bincount((thumb // 16).ravel(), minlength=16) / thumb.size
            if prior is not None:
                prior_thumb, prior_hist = prior
                if (np.mean(np.abs(thumb - prior_thumb)) > 42
                        and np.abs(histogram - prior_hist).sum() > .48 and index - cuts[-1] >= 2):
                    cuts.append(index)
            prior = thumb, histogram
            if index % 32 == 0:
                status("检查源帧", index + 1, track.frames)
        nominal = track.average_rate
        declared = Fraction(nominal.numerator, nominal.denominator) if nominal else None
    if not entries:
        raise ValueError("没有可解码的视频帧")
    if any(right <= left for left, right in zip(positions, positions[1:])):
        raise ValueError("源视频的帧时间戳不连续")
    matched = [rate for rate in RATES
               if all(abs(position - positions[0] - Fraction(i, rate)) <= Fraction(1, 2 * entries[i][2])
                      for i, position in enumerate(positions))]
    if declared in matched:
        rate = int(declared)
    elif len(matched) == 1:
        rate = matched[0]
    else:
        raise ValueError("请选择恒定 24、25 或 50 fps 的视频")
    return {"rate": rate, "size": list(expected_size), "cuts": cuts + [len(entries)], "source_frames": entries}


def segments(cuts, window):
    halo = 2 * (window - 1)
    for shot, (first, last) in enumerate(zip(cuts, cuts[1:])):
        for start in range(first, last, SEGMENT):
            stop = min(start + SEGMENT, last)
            yield shot, start, stop, max(first, start - halo), min(last, stop + halo)


class Frames:
    def __init__(self, track, count):
        from collections import deque
        self.track = iter(track)
        self.hold = deque(maxlen=count)
        self.position = 0

    def get(self, index):
        if index < self.position:
            if not self.hold or index < self.hold[0][0]:
                raise RuntimeError("请求的视频邻帧已移出缓存")
            return self.hold[index - self.hold[0][0]][1]
        while self.position < index:
            next(self.track)
            self.position += 1
            self.hold.clear()
        image = upright(next(self.track))
        self.hold.append((index, image))
        self.position += 1
        return image


def calibrate(job, models, index, status):
    count = len(index["source_frames"])
    points = set(np.linspace(0, count - 1, min(16, count)).round().astype(int).tolist())
    cuts = index["cuts"]
    window = job.record["options"]["window"]
    probe_at = max(zip(cuts, cuts[1:]), key=lambda bounds: bounds[1] - bounds[0])[0]
    focal, samples = [], []
    with av.open(str(job.source)) as container:
        track = container.streams.video[0]
        track.thread_type = "AUTO"
        frames = Frames(container.decode(track), 12)
        for first, last in zip(cuts, cuts[1:]):
            job.cancelled()
            images = [frames.get(i) for i in range(first, min(first + 4, last))]
            fpx = models.focal(images)
            if not np.isfinite(fpx) or fpx <= 0:
                raise ValueError("H+ 未生成有效焦距")
            focal.append(fpx)
            if first == probe_at:
                status("试跑原尺寸推理", 0, count)
                try:
                    list(models.video_inverse(iter(images[:window]), window, fpx))
                except RuntimeError as error:
                    if window != 4 or "out of memory" not in str(error).lower():
                        raise
                    window = 2
                # 若切换内存档，在发布任何帧之前再用新档验证。
                if window == 2 and job.record["options"]["window"] == 4:
                    import gc
                    gc.collect()
                    if getattr(models, "device", None) == "mps":
                        import torch
                        torch.mps.empty_cache()
                    elif getattr(models, "device", None) == "cuda":
                        import torch
                        torch.cuda.empty_cache()
                    list(models.video_inverse(iter(images[:2]), 2, fpx))
            for position in sorted(i for i in points if first <= i < last):
                job.cancelled()
                predicted = models.photo_inverse(frames.get(position), fpx)
                sample = predicted[::32, ::32]
                samples.append(sample[np.isfinite(sample) & (sample >= 0)])
                status("统一视频色标", len(samples), len(points))
    pool = np.concatenate(samples)
    if not pool.size:
        raise ValueError("视频没有可用的逆深度样本")
    lo, hi = map(float, np.quantile(pool, (.02, .98)))
    return {**index, "focal_px": focal, "anchors": [lo, max(lo + 1e-8, hi)], "window": window}


def depth_pixels(inverse, bounds):
    lo, hi = bounds
    return np.rint(np.clip((inverse - lo) / max(1e-8, hi - lo), 0, 1) * 65535).astype(np.uint16)


def verify_header(path, size):
    with path.open("rb") as stream:
        header = stream.read(26)
    if (len(header) < 26 or header[:8] != b"\x89PNG\r\n\x1a\n"
            or header[12:16] != b"IHDR" or struct.unpack(">IIBB", header[16:26]) != (*size, 16, 0)):
        raise ValueError(f"深度 PNG 尺寸或位深有误 {path.name}")


def frame_name(index):
    return f"depth_{index + 1:08d}.png"


def frame_records(job, plan, block, verify=False):
    shot, start, stop, _, _ = block
    target = job.root / "frames" / f"{start + 1:08d}"
    manifest = target / "frames.json"
    if not manifest.is_file():
        if target.exists():
            raise ValueError(f"分段缺少提交记录 {target.name}")
        return None
    rows = json.loads(manifest.read_text(encoding="utf-8"))
    if len(rows) != stop - start:
        raise ValueError(f"分段帧数异常 {target.name}")
    for index, item in zip(range(start, stop), rows):
        path = target / frame_name(index)
        if (item["index"] != index or item["source"] != plan["source_frames"][index]
                or item["shot"] != shot or item["file"] != path.relative_to(job.root).as_posix()):
            raise ValueError(f"分段与源帧不符 {target.name}")
        verify_header(path, plan["size"])
        if verify and fingerprint(path) != item["sha256"]:
            raise ValueError(f"已提交 PNG 的指纹有变化 {path.name}")
    return rows


def require_space(root, size, count):
    estimate = max(48 * 1024**2, size[0] * size[1] * 2 * min(count, SEGMENT))
    if shutil.disk_usage(root).free < estimate:
        raise OSError(f"当前分段需要约 {estimate / 1024**2:.0f} MiB 可用空间，可释放空间后续算")


def run_video(job, models, status):
    path = job.root / "video.json"
    if path.is_file():
        plan = json.loads(path.read_text(encoding="utf-8"))
    else:
        index = inspect_video(job.source, job.cancelled, status)
        require_space(job.root, index["size"], len(index["source_frames"]))
        plan = calibrate(job, models, index, status)
        write_json(path, plan)
    total = len(plan["source_frames"])
    job.save(media={"size": plan["size"], "rate":plan["rate"], "frames":total,
                    "shots":len(plan["cuts"]) - 1, "window":plan["window"], "anchors":plan["anchors"]})
    target_root = job.root / "frames"
    target_root.mkdir(exist_ok=True)
    bounds = plan["anchors"]
    timing = monotonic()
    done = 0
    with av.open(str(job.source)) as container:
        track = container.streams.video[0]
        track.thread_type = "AUTO"
        frames = Frames(container.decode(track), 4 * plan["window"] + 4)
        for block in segments(plan["cuts"], plan["window"]):
            job.cancelled()
            shot, start, stop, head, tail = block
            prior = frame_records(job, plan, block, verify=True)
            if prior is not None:
                done += stop - start
                status("推理", done, total)
                continue
            require_space(job.root, plan["size"], stop - start)
            with TemporaryDirectory(dir=job.root, prefix=".frames-") as temporary:
                staged = Path(temporary) / str(start)
                staged.mkdir()
                rows = []
                info = PngImagePlugin.PngInfo()
                info.add_text("DepthEncoding", "normalized metric inverse depth; brighter is nearer")
                info.add_text("ScaleClamp", f"{bounds[0]:.10g}, {bounds[1]:.10g}")

                def inputs():
                    for i in range(head, tail):
                        job.cancelled()
                        yield frames.get(i)

                stream = models.video_inverse(inputs(), plan["window"], plan["focal_px"][shot])
                for index, inverse in zip(range(head, tail), stream, strict=True):
                    job.cancelled()
                    if start <= index < stop:
                        if list(inverse.shape[::-1]) != plan["size"] or not np.isfinite(inverse).all():
                            raise ValueError(f"H+ 第 {index + 1} 帧的数值或尺寸异常")
                        file = staged / frame_name(index)
                        Image.fromarray(depth_pixels(inverse, bounds)).save(file, pnginfo=info, compress_level=2)
                        verify_header(file, plan["size"])
                        rel = f"frames/{start + 1:08d}/{file.name}"
                        rows.append({"index":index, "source":plan["source_frames"][index], "file":rel,
                                     "shot":shot, "sha256":fingerprint(file)})
                        if len(rows) < stop - start:
                            status("推理", done + len(rows), total)
                write_json(staged / "frames.json", rows)
                job.cancelled()
                staged.rename(target_root / f"{start + 1:08d}")
            done += stop - start
            status("推理", done, total)
    inference_seconds = monotonic() - timing
    png_bytes = sum(file.stat().st_size for file in target_root.rglob("*.png"))
    job.save(inference_seconds=inference_seconds, png_bytes=png_bytes)


def all_frames(job, plan):
    for block in segments(plan["cuts"], plan["window"]):
        rows = frame_records(job, plan, block, verify=True)
        if rows is None:
            raise ValueError("序列尚未完成，请先续算缺少的分段")
        yield from rows


class Movie:
    def __init__(self, filename, codec, size, fps):
        self.stack = ExitStack()
        lossless = codec == "ffv1"
        settings = {} if lossless else {"options":{"movflags":"+faststart"}}
        kind = "matroska" if lossless else "mp4"
        self.container = self.stack.enter_context(av.open(str(filename), "w", format=kind, **settings))
        codec_options = None if lossless else {"preset":"veryfast", "crf":"17"}
        self.track = self.container.add_stream(codec, rate=Fraction(fps), options=codec_options)
        self.track.width, self.track.height = size
        self.track.pix_fmt = "gray16le" if lossless else "yuv420p"
        self.track.time_base = Fraction(1, fps)
        if not lossless:
            self.track.gop_size = fps
            self.track.max_b_frames = 0
            self.track.codec_context.thread_count = 6
            # PyAV 的 RGB→YUV 默认矩阵与网页的播放器标签一致。
            self.track.colorspace, self.track.color_range = 6, 1
            self.track.color_primaries, self.track.color_trc = 1, 13
        self.pixels = "gray16le" if lossless else "rgb24"
        self.rate = fps

    def write(self, index, pixels):
        frame = av.VideoFrame.from_ndarray(pixels, self.pixels)
        frame.pts, frame.time_base = index, Fraction(1, self.rate)
        self.container.mux(self.track.encode(frame))

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, trace):
        try:
            if exc_type is None:
                self.container.mux(self.track.encode())
        finally:
            self.stack.close()


def check_movie(path, size, fps, rows, job, lossless=False, frame_root=None):
    with av.open(str(path)) as container:
        track = container.streams.video[0]
        if [track.width, track.height] != size or track.average_rate != fps:
            raise ValueError(f"合成尺寸或帧率异常 {path.name}")
        previous = None
        for frame, row in zip(container.decode(track), rows, strict=True):
            job.cancelled()
            tick = Fraction(frame.time_base.numerator, frame.time_base.denominator)
            timestamp = frame.pts * tick
            # Matroska 的毫秒时间基需要对 24 fps 的时间戳做最邻近取整。
            if (abs(timestamp - Fraction(row["index"], fps)) > tick / 2
                    or (previous is not None and timestamp <= previous)):
                raise ValueError(f"合成时间戳异常 {path.name}")
            previous = timestamp
            if lossless:
                with Image.open((frame_root or job.root) / row["file"]) as image:
                    if not np.array_equal(np.asarray(image), frame.to_ndarray(format="gray16le")):
                        raise ValueError(f"无损视频像素校验失败 第 {row['index'] + 1} 帧")


def assemble(job, status, lossless=False, source_preview=True, deflicker=False):
    plan = json.loads((job.root / "video.json").read_text(encoding="utf-8"))
    rows = list(all_frames(job, plan))
    frames, fps, size = len(rows), plan["rate"], plan["size"]
    require_space(job.root, size, min(frames, SEGMENT if deflicker else 12))
    seams = [first for _, first, _, _, _ in segments(plan["cuts"], plan["window"]) if first not in plan["cuts"]]
    corrections = estimate_corrections(job, plan, rows, seams, status) if deflicker else None
    names = {"preview":"cividis.mp4"}
    if lossless or deflicker:
        names["lossless"] = "depth16.mkv"
    if deflicker:
        names["baseline"] = "original-depth.mp4"
    if source_preview:
        names["original"] = "source-preview.mp4"
    published = job.root / "exports"
    published.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=job.root, prefix=".assemble-") as temporary:
        pending = Path(temporary)
        export_rows = [] if deflicker else rows
        if deflicker:
            (pending / "png16").mkdir()
        with ExitStack() as stack:
            preview = stack.enter_context(Movie(pending / names["preview"], "libx264", size, fps))
            archive = stack.enter_context(Movie(pending / names["lossless"], "ffv1", size, fps)) if "lossless" in names else None
            baseline = stack.enter_context(Movie(pending / names["baseline"], "libx264", size, fps)) if deflicker else None
            originals = None
            if source_preview:
                decoder = stack.enter_context(av.open(str(job.source)))
                originals = iter(decoder.decode(video=0))
                factor = min(1, 1280 / max(size))
                preview_size = [max(2, 2 * round(axis * factor / 2)) for axis in size]
                original = stack.enter_context(Movie(pending / names["original"], "libx264", preview_size, fps))
            for row in rows:
                job.cancelled()
                i = row["index"]
                with Image.open(job.root / row["file"]) as image:
                    depth = np.asarray(image)
                    if baseline:
                        baseline.write(i, depth_colors(depth))
                        depth = depth_lookup(corrections[i])[depth]
                        relative = f"png16/{frame_name(i)}"
                        path = pending / relative
                        info = PngImagePlugin.PngInfo()
                        for key in ("DepthEncoding", "ScaleClamp"):
                            if key in image.info:
                                info.add_text(key, image.info[key])
                        Image.fromarray(depth).save(path, pnginfo=info, compress_level=2)
                        verify_header(path, size)
                        export_rows.append({**row, "file":relative, "sha256":fingerprint(path)})
                preview.write(i, depth_colors(depth))
                if archive:
                    archive.write(i, depth)
                if originals is not None:
                    source = Image.fromarray(upright(next(originals))).resize(preview_size, Image.Resampling.BILINEAR)
                    original.write(i, np.asarray(source))
                status("拼合视频", i + 1, frames)
        for key, name in names.items():
            status("校验视频", 0, frames)
            check_movie(pending / name, preview_size if key == "original" else size,
                        fps, export_rows, job, key == "lossless", pending if deflicker else None)
        job.cancelled()
        # 同一次导出分开存放，可保留此前已确认的成品。
        revision = max((int(item.name) for item in published.iterdir() if item.name.isdigit()), default=0) + 1
        final = published / f"{revision:04d}"
        manifest = {"rate":fps, "size":size, "anchors":plan["anchors"], "frames":rows}
        if deflicker:
            prefix = final.relative_to(job.root).as_posix()
            manifest.update(preset=PRESET, corrections=corrections,
                            frames=[{**row,"file":f"{prefix}/{row['file']}"} for row in export_rows])
        write_json(pending / "frames.json", manifest)
        pending.rename(final)
    outputs = {key:{"path":(final / name).relative_to(job.root).as_posix()} for key, name in names.items()}
    outputs["frames"] = {"path":(final / "png16").relative_to(job.root).as_posix() if deflicker else "frames", "count":frames,
                         "manifest":(final / "frames.json").relative_to(job.root).as_posix()}
    return outputs


def depth_colors(depth):
    return PALETTE[((depth.astype(np.uint32) * 255 + 32767) // 65535).astype(np.uint8)]
