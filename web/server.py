# [INPUT]: 浏览器上传的单个文件。使用本机 models 目录和上游示例图。
# [OUTPUT]: 共享推理流程、任务状态、相对深度标尺和下载。
# [POS]: 只在本机回环地址运行。串行使用模型，退出时清理网页任务文件。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import cached_property
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import parse_qs, quote, unquote, urlsplit
from uuid import uuid4
from zipfile import ZipFile

import av
import numpy as np
from PIL import Image, UnidentifiedImageError

from depth_pro_2 import create_model_and_transforms, load_rgb, upright
from depth_pro_2.cli import VIDEO_EXTENSIONS, VideoWriter, predict_image, predict_video
from depth_pro_2.model import PRESETS
from depth_pro_2.utils import default_device, get_supported_image_extensions

import depth_scale
import fusion_preset
from image_depth import color_relative, inverse_metric, merge_depth, normalized, predict_v2, write_relative
from mps_head import MPSDepthHead


WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
MAX_UPLOAD = 1024**3
CHUNK = 1024**2
VIDEO_WINDOW = 4
VIDEO_OVERLAP = 1
MODEL = "depthpro2-h"
PHOTO_MODELS = {"v2": "Depth Anything V2 Large", "hplus": "Depth Pro 2 H+", "merged": "融合深度"}
PHOTO_MODES = {"v2", "hplus", "compare"}
PHOTO_FILES = {
    "v2": {
        "v2.png": ("v2.png", "image/png", "彩色 PNG"),
        "v216.png": ("v216.png", "image/png", "16 位相对逆深度 PNG"),
        "v2.npz": ("v2.npz", "application/octet-stream", "相对逆深度 NPZ"),
    },
    "hplus": {
        "hplus.png": ("source-depth.png", "image/png", "彩色 PNG"),
        "hplus16.png": ("source-depth16.png", "image/png", "16 位逆深度 PNG"),
        "hplus.npz": ("source-depth.npz", "application/octet-stream", "米制深度 NPZ"),
    },
    "merged": {
        "merged.png": ("merged.png", "image/png", "融合彩色 PNG"),
        "merged16.png": ("merged16.png", "image/png", "合并 16 位相对逆深度 PNG"),
        "merged.npz": ("merged.npz", "application/octet-stream", "融合相对逆深度 NPZ"),
    },
}
LOCAL_WEIGHTS = tuple(
    ROOT / "models/hplus" / uri.rsplit("/", 1)[-1]
    for uri in (PRESETS[MODEL].checkpoint_uri, PRESETS[MODEL].fov_checkpoint_uri)
)
STATIC = {
    "/": (WEB / "index.html", "text/html; charset=utf-8"),
    "/style.css": (WEB / "style.css", "text/css; charset=utf-8"),
    "/app.js": (WEB / "app.js", "text/javascript; charset=utf-8"),
    "/fusion-preview.js": (WEB / "fusion-preview.js", "text/javascript; charset=utf-8"),
    "/sample.jpg": (ROOT / "vendor/depth-pro-2/assets/example.jpg", "image/jpeg"),
}
LOGGER = logging.getLogger("depth-pro-web")


@dataclass
class Job:
    directory: Path
    stem: str
    state: dict = field(default_factory=lambda: {"status": "running"})
    files: dict = field(default_factory=dict)


class DepthPipeline:
    @cached_property
    def model(self):
        device = default_device()
        LOGGER.info("正在加载 %s / %s", MODEL, device)
        config = replace(
            PRESETS[MODEL], checkpoint_uri=LOCAL_WEIGHTS[0], fov_checkpoint_uri=LOCAL_WEIGHTS[1],
        )
        model, transform = create_model_and_transforms(config, device)
        if device.type == "mps":
            model.head = MPSDepthHead(model.head).eval()
        return model, transform

    @staticmethod
    def validate_files(job, files):
        if not all((job.directory / item[0]).stat().st_size for item in files.values()):
            raise OSError("推理输出为空")

    def video_results(self, job, source, sequence):
        model, transform = self.model
        predict_video(
            model, transform, source, job.directory, "buffered",
            VIDEO_WINDOW, VIDEO_OVERLAP, False, sequence,
        )
        results = {"depth.mp4": ("source-depth.mp4", "video/mp4", "彩色深度 MP4")}
        if sequence:
            frames = job.directory / "source-depth16"
            with ZipFile(job.directory / "source-depth16.zip", "w") as archive:
                for frame in sorted(frames.glob("*.png")):
                    archive.write(frame, frame.name)
            shutil.rmtree(frames)
            results["depth16.zip"] = (
                "source-depth16.zip", "application/zip", "16 位 PNG 序列",
            )
        self.validate_files(job, results)
        return {"hplus": results}

    def photo_results(self, job, source, mode):
        outputs, failed = {}, []
        v2, metric, inference_size = None, None, None
        variants = ("v2", "hplus") if mode == "compare" else (mode,)
        for variant in variants:
            stage = PHOTO_MODELS[variant] + " 正在推理…"
            job.state = {"status": "running", "stage": stage}
            try:
                if variant == "v2":
                    v2, inference_size = predict_v2(source, job.directory)
                else:
                    model, transform = self.model
                    predict_image(model, transform, source, job.directory, True, True)
                    if mode == "compare":
                        with np.load(job.directory / "source-depth.npz", allow_pickle=False) as data:
                            metric = data["depth"]
                        color_relative(inverse_metric(metric), job.directory / "source-depth.png")
                output = PHOTO_FILES[variant]
                self.validate_files(job, output)
                outputs[variant] = output
            except Exception as exc:
                if not isinstance(exc, UnidentifiedImageError) and mode == "compare":
                    LOGGER.exception("任务 %s 的 %s 阶段失败", job.directory.name, variant)
                    failed.append(PHOTO_MODELS[variant])
                    continue
                raise
        if len(outputs) == 2:
            job.state = {"status": "running", "stage": "正在融合前景细节…"}
            try:
                fused = merge_depth(v2, metric)
                _, bounds = normalized(v2)
                write_relative(job.directory, "merged", fused, bounds=bounds)
                np.savez(job.directory / "merged.npz", relative_inverse_depth=fused)
                output = PHOTO_FILES["merged"]
                self.validate_files(job, output)
                outputs["merged"] = output
            except Exception:
                LOGGER.exception("任务 %s 的融合阶段失败", job.directory.name)
                failed.append(PHOTO_MODELS["merged"])
        if not outputs:
            raise RuntimeError("双模型都未能生成深度。")
        return outputs, failed, inference_size


class DepthServer(DepthPipeline, ThreadingHTTPServer):
    def __init__(self, port: int, scratch: Path, worker: ThreadPoolExecutor):
        super().__init__(("127.0.0.1", port), Handler)
        self.scratch = scratch
        self.worker = worker
        self.busy = Lock()
        self.preset_lock = Lock()
        self.jobs = {}
        self.image_extensions = get_supported_image_extensions()

    @staticmethod
    def review_reference(job, source, fallback):
        media_type = mimetypes.guess_type(source.name)[0]
        if not fallback and media_type in {"image/jpeg", "image/png", "image/webp", "image/avif"}:
            reference = job.directory / ("review-original" + source.suffix)
            os.link(source, reference)
        else:
            reference = job.directory / "review-original.jpg"
            pixels, _ = load_rgb(source)
            Image.fromarray(pixels).save(reference, quality=94)
            media_type = "image/jpeg"
        job.files["reference"] = (reference.name, media_type, "")
        return "reference"

    def predict(self, job: Job, source: Path, video: bool, sequence: bool, fallback: bool, mode: str):
        try:
            preview = self.source_preview(job, source, video) if fallback else None
            if video:
                groups, failed, inference_size = self.video_results(job, source, sequence), [], None
            else:
                groups, failed, inference_size = self.photo_results(job, source, mode)
            base = f"/api/jobs/{job.directory.name}/"
            previews = {variant: base + next(iter(files)) for variant, files in groups.items()}
            for files in groups.values():
                job.files.update(files)
            reference = None
            if mode == "compare" and "merged" in groups:
                try:
                    reference = self.review_reference(job, source, fallback)
                except (OSError, ValueError):
                    LOGGER.exception("任务 %s 的原图预览无法保存", job.directory.name)
            size = None
            if not video:
                first = next(iter(next(iter(groups.values())).values()))
                with Image.open(job.directory / first[0]) as image:
                    size = image.size
            job.state = {
                "status": "done",
                "preview": next(iter(previews.values())),
                "previews": previews,
                "original": base + preview if preview else None,
                "reviewOriginal": base + reference if reference else None,
                "size": size,
                "v2InputSize": inference_size if "v2" in groups else None,
                "failed": failed,
                "downloads": [
                    {"label": item[2], "url": base + name + "?download=1", "group": PHOTO_MODELS[variant]}
                    for variant, files in groups.items()
                    for name, item in files.items()
                ],
            }
        except Exception as exc:
            LOGGER.exception("任务 %s 失败", job.directory.name)
            shutil.rmtree(job.directory, ignore_errors=True)
            job.files.clear()
            if isinstance(exc, (UnidentifiedImageError, av.error.InvalidDataError)):
                error = "无法解码文件。请确认文件可以打开，或导出为 JPEG、PNG 或 H.264 MP4 后重试。"
            elif isinstance(exc, (NotImplementedError, RuntimeError)) and any(
                part in str(exc).lower()
                for part in ("convolution_overrideable", "out of memory", "32-bit index")
            ):
                error = "这组画面的分辨率或视频窗口超出当前 GPU 的处理范围。请用较低分辨率重试。"
            elif str(exc) == "V2 本地 Python 环境或权重缺失。":
                error = str(exc)
            elif isinstance(exc, ValueError) and str(exc).startswith("Unsupported image mode"):
                error = "该图片的像素格式暂不支持。请转换为 JPEG 或 RGB PNG 后重试。"
            else:
                error = "深度任务失败。具体原因已记录在本机服务日志。"
            job.state = {"status": "error", "error": error}
        finally:
            try:
                source.unlink(missing_ok=True)
            finally:
                self.busy.release()

    @staticmethod
    def source_preview(job: Job, source: Path, video: bool):
        if video:
            name, media_type = "original.mp4", "video/mp4"
            with av.open(str(source)) as clip:
                stream = clip.streams.video[0]
                fps = float(stream.average_rate or 30)
                with VideoWriter(job.directory / name, fps) as writer:
                    for frame in clip.decode(stream):
                        image = Image.fromarray(upright(frame))
                        image.thumbnail((960, 960), Image.Resampling.BILINEAR)
                        writer.write(np.asarray(image))
        else:
            name, media_type = "original.jpg", "image/jpeg"
            pixels, _ = load_rgb(source)
            image = Image.fromarray(pixels)
            image.thumbnail((1600, 1600))
            image.save(job.directory / name, quality=90)
        job.files[name] = (name, media_type, "")
        return name


class Handler(BaseHTTPRequestHandler):
    server: DepthServer

    def send_json(self, status: int, body: dict):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def local_request(self):
        expected_host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != expected_host:
            self.send_json(403, {"error": "请使用网页启动时显示的本机地址。"})
            return False
        return True

    def do_POST(self):
        if not self.local_request():
            return
        origin = f"http://{self.headers['Host']}"
        if self.path != "/api/jobs" or self.headers.get("Origin") != origin:
            self.send_json(403, {"error": "请从本机网页上传文件。"})
            return
        try:
            size = int(self.headers.get("Content-Length", ""))
            name = unquote(self.headers.get("X-Filename", ""), errors="strict")
        except (ValueError, UnicodeError):
            self.send_json(400, {"error": "无法读取文件信息。"})
            return
        if size < 1 or size > MAX_UPLOAD:
            self.send_json(413, {"error": "请选择大于 0 字节且不超过 1 GB 的文件。"})
            return
        display_name = Path(name.replace("\\", "/")).name
        extension = Path(display_name).suffix.lower()
        video = extension in VIDEO_EXTENSIONS
        if not video and extension not in self.server.image_extensions:
            self.send_json(415, {"error": "请上传常见的图片或视频文件。"})
            return
        mode = "hplus" if video else self.headers.get("X-Model", "v2")
        if mode not in PHOTO_MODES:
            self.send_json(400, {"error": "无法识别所选模型。"})
            return
        if not self.server.busy.acquire(blocking=False):
            self.send_json(409, {"error": "已有文件在处理中，请稍后重试。"})
            return

        job_id = uuid4().hex
        directory = self.server.scratch / job_id
        try:
            directory.mkdir()
            source = directory / ("source" + extension)
            self.connection.settimeout(30)
            with source.open("xb") as target:
                remaining = size
                while remaining:
                    data = self.rfile.read(min(CHUNK, remaining))
                    if not data:
                        raise OSError("上传未完成")
                    target.write(data)
                    remaining -= len(data)
            job = Job(directory, Path(display_name).stem[:90].strip() or "depth")
            self.server.jobs[job_id] = job
            self.server.worker.submit(
                self.server.predict, job, source, video,
                self.headers.get("X-Sequence") == "1",
                self.headers.get("X-Source-Preview") == "1",
                mode,
            )
        except (OSError, RuntimeError):
            shutil.rmtree(directory, ignore_errors=True)
            self.server.jobs.pop(job_id, None)
            self.server.busy.release()
            self.send_json(400, {"error": "上传未完成。请重新选择文件。"})
            return
        self.send_json(202, {"statusUrl": f"/api/jobs/{job_id}"})

    def do_GET(self):
        if not self.local_request():
            return
        url = urlsplit(self.path)
        if url.path in STATIC:
            file, media_type = STATIC[url.path]
            self.serve_file(file, media_type)
            return
        match = re.fullmatch(r"/api/jobs/([a-f0-9]{32})(?:/([a-z0-9.-]+))?", url.path)
        if match:
            job_id, name = match.groups()
            job = self.server.jobs.get(job_id)
            if job and not name:
                self.send_json(200, job.state)
                return
            if job and job.state["status"] == "done":
                if name == "fusion-data" and fusion_preset.available(job.files):
                    cividis = parse_qs(url.query).get("palette") == ["cividis"]
                    self.serve_preset(job, cividis)
                    return
                if name in depth_scale.OUTPUTS and depth_scale.available(job.files):
                    self.serve_relative(job, name)
                    return
                if name in PHOTO_FILES["merged"] and "strength" in parse_qs(url.query, keep_blank_values=True):
                    self.serve_strength(job, name, url.query)
                    return
            if job and job.state["status"] == "done" and name in job.files:
                file, media_type, _ = job.files[name]
                filename = f"{job.stem}-{name}" if url.query == "download=1" else None
                self.serve_file(job.directory / file, media_type, filename)
                return
        self.send_json(404, {"error": "找不到这个文件或任务。"})

    do_HEAD = do_GET

    def serve_relative(self, job, name):
        reference = job.files.get("reference")
        try:
            with self.server.preset_lock:
                directory = depth_scale.build(job.directory, job.directory / reference[0] if reference else None)
        except (OSError, ValueError, KeyError, np.linalg.LinAlgError):
            LOGGER.exception("任务 %s 的相对标尺无法生成", job.directory.name)
            self.send_json(422, {"error": "当前任务无法建立共同相对标尺。"})
            return
        file, media_type = depth_scale.OUTPUTS[name]
        path = directory / file
        if not path.is_file():
            self.send_json(404, {"error": "H+ 没有可用的全局对齐候选。"})
            return
        self.serve_file(path, media_type)

    def serve_preset(self, job, cividis):
        path = job.directory / ("fusion-preview-cividis.gz" if cividis else "fusion-preview.gz")
        with self.server.preset_lock:
            if not path.is_file():
                pending = path.with_suffix(".tmp")
                try:
                    if cividis:
                        fusion_preset.encode_preview(job.directory, pending, depth_scale.PALETTE)
                    else:
                        fusion_preset.encode_preview(job.directory, pending)
                    pending.replace(path)
                except (OSError, ValueError):
                    LOGGER.exception("无法编码融合预览")
                    self.send_json(500, {"error": "无法打开融合预设。"})
                    return
                finally:
                    pending.unlink(missing_ok=True)
        self.serve_file(path, "application/gzip")

    def serve_strength(self, job, name, query):
        params = parse_qs(query, keep_blank_values=True)
        values = params.get("strength", [])
        if (len(values) != 1 or not re.fullmatch(r"[0-9]{1,3}", values[0])
                or int(values[0]) > 150 or not fusion_preset.available(job.files)):
            self.send_json(400, {"error": "前景强度必须在 0% 到 150% 之间。"})
            return
        strength = int(values[0])
        file, media_type, _ = job.files[name]
        filename = f"{job.stem}-{strength}pct-{name}" if params.get("download") == ["1"] else None
        if strength == 100:
            self.serve_file(job.directory / file, media_type, filename)
            return
        with TemporaryDirectory(prefix="depth-fusion-export-") as directory:
            try:
                with self.server.preset_lock:
                    path = fusion_preset.export_strength(job.directory, Path(directory), name, strength)
            except (OSError, ValueError):
                LOGGER.exception("无法导出融合结果")
                self.send_json(500, {"error": "无法导出当前融合强度。"})
                return
            self.serve_file(path, media_type, filename)

    def serve_file(self, path: Path, media_type: str, filename: str | None = None):
        with path.open("rb") as file:
            length = path.stat().st_size
            start, end = 0, length - 1
            ranged = self.headers.get("Range")
            if ranged:
                match = re.fullmatch(r"bytes=(\d{0,16})-(\d{0,16})", ranged)
                if match and match[1]:
                    start = int(match[1])
                    end = min(end, int(match[2])) if match[2] else end
                elif match and match[2]:
                    start = max(0, length - int(match[2]))
                else:
                    start = length
                if not 0 <= start <= end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{length}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(206 if ranged else 200)
            self.send_header("Content-Type", media_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            if path == WEB / "index.html":
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; script-src 'self'; style-src 'self'; "
                    "img-src 'self' blob:; media-src 'self' blob:; connect-src 'self'; "
                    "base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
                )
            self.send_header("Cache-Control", "no-store")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if ranged:
                self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
            if filename:
                self.send_header(
                    "Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
                )
            self.end_headers()
            if self.command == "HEAD":
                return
            file.seek(start)
            remaining = end - start + 1
            try:
                while remaining and (chunk := file.read(min(CHUNK, remaining))):
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass


def main():
    parser = argparse.ArgumentParser(description="在本机运行 V2 Large 和 Depth Pro 2 H+ 网页")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    os.chdir(ROOT)
    for weight in LOCAL_WEIGHTS:
        if not weight.is_file():
            parser.exit(1, f"缺少本地权重 {weight.relative_to(ROOT)}\n")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with TemporaryDirectory(prefix="depth-pro-h-plus-") as scratch, ThreadPoolExecutor(1) as worker:
        with DepthServer(args.port, Path(scratch), worker) as server:
            print(f"深度工作台 · http://127.0.0.1:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
