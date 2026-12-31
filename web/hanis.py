# [INPUT]: 命令行或 Electron 发起的本地文件操作。
# [OUTPUT]: 任务进度事件、可重开的项目以及校验后的成品。
# [POS]: HANIS 桌面进程与命令行的统一入口。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import argparse
import json
import os
from pathlib import Path
import sys
from time import monotonic
import traceback

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

from hanis_models import DEVICES, Models, Weights, probe_device, select_device
from hanis_task import Cancelled, Job, fingerprint, project_lock
from hanis_video import VIDEO_EXTENSIONS, assemble, run_video


def event(kind, **payload):
    print(json.dumps({"event":kind, **payload}, ensure_ascii=True, allow_nan=False), flush=True)


def progress(stage, done=0, total=0):
    event("progress", stage=stage, done=done, total=total)


def peak_memory_mib():
    if sys.platform != "win32":
        from resource import RUSAGE_SELF, getrusage
        peak = getrusage(RUSAGE_SELF).ru_maxrss
        return round(peak / (1024**2 if sys.platform == "darwin" else 1024), 1)
    import ctypes
    from ctypes import wintypes
    class Counter(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("faults", wintypes.DWORD),
                    *((key, ctypes.c_size_t) for key in ("peak", "working", "peak_pool", "pool",
                      "peak_nonpaged", "nonpaged", "page", "peak_page"))]
    counter = Counter()
    counter.length = ctypes.sizeof(counter)
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    return round(counter.peak / 1024**2, 1) if ctypes.windll.psapi.GetProcessMemoryInfo(
        wintypes.HANDLE(handle), ctypes.byref(counter), counter.length) else None


def load_box_options(path):
    boxes = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(boxes, list) or any(not isinstance(box, dict) for box in boxes):
        raise ValueError("区域配置须为 JSON 数组")
    return boxes


def execute(job, models, action, *, lossless=False, deflicker=False, boxes=None):
    started = monotonic()
    job.save(state="running", error=None)
    try:
        job.cancelled()
        if models:
            models.reset_memory_peak()
            job.save(device_info=models.device_info)
        if job.record["kind"] == "photo":
            from hanis_photo import run_photo
            run_photo(job, models, progress, regions=boxes)
        else:
            if action != "assemble":
                run_video(job, models, progress)
                deflicker = job.record["options"].get("deflicker", False)
            result = assemble(job, progress, lossless or job.record["options"]["lossless"],
                              source_preview=action != "assemble", deflicker=deflicker)
            if action == "assemble" and "original" in job.record["outputs"]:
                result["original"] = job.record["outputs"]["original"]
            job.save(outputs=result)
        if action != "assemble" and fingerprint(job.source) != job.record["input_sha256"]:
            raise ValueError("任务运行期间源文件已改变")
        if models:
            job.save(peak_vram_mib=models.memory_peak_mib())
        job.save(state="done", elapsed_seconds=round(monotonic() - started, 2),
                 peak_rss_mib=peak_memory_mib())
        event("result", project=str(job.root), job=job.record)
    except (Cancelled, KeyboardInterrupt):
        job.save(state="cancelled", error="已取消，可打开任务继续处理")
        event("cancelled", project=str(job.root))
        return 130
    except Exception as error:
        job.save(state="failed", error=str(error))
        raise
    return 0


def main():
    parser = argparse.ArgumentParser(description="HANIS 本地科研深度工具")
    parser.add_argument("--weights", type=Path, default=os.environ.get("HANIS_MODEL_ROOT"))
    parser.add_argument("--device", choices=DEVICES, default="auto")
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("run")
    run.add_argument("--input", type=Path, required=True)
    run.add_argument("--mode", choices=("v2","hplus","regional"), default="v2")
    run.add_argument("--low-memory", action="store_true")
    run.add_argument("--lossless", action="store_true")
    run.add_argument("--deflicker", action="store_true")
    run.add_argument("--reuse-cache", type=Path)
    resume = commands.add_parser("resume")
    render = commands.add_parser("assemble")
    render.add_argument("--lossless", action="store_true")
    render.add_argument("--deflicker", action="store_true")
    refine = commands.add_parser("refine")
    refine.add_argument("--regions", type=Path, required=True)
    for command in (run, resume, render, refine):
        command.add_argument("--project", type=Path, required=True)
    inspect = commands.add_parser("inspect")
    inspect.add_argument("--input", type=Path, required=True)
    commands.add_parser("check-models")
    commands.add_parser("check-device")
    args = parser.parse_args()
    weights = Weights(args.weights)
    try:
        if args.action == "check-models":
            event("models", files=weights.verify("all"), **probe_device(select_device(args.device)))
            return 0
        if args.action == "check-device":
            event("device", **probe_device(select_device(args.device)))
            return 0
        if args.action == "inspect":
            from hanis_video import inspect_video
            data = inspect_video(args.input, lambda: None, progress)
            event("input", size=data["size"], rate=data["rate"], count=len(data["source_frames"]),
                  cuts=data["cuts"])
            return 0
        root = args.project.resolve()
        with project_lock(root):
            if args.action == "run":
                models = Models(weights, args.device)
                video = args.input.suffix.lower() in VIDEO_EXTENSIONS
                options = {"window":2 if args.low_memory else 4, "lossless":args.lossless} if video else {
                    "mode":args.mode, "reuse_cache":str(args.reuse_cache.resolve()) if args.reuse_cache else None}
                options["device"] = models.device
                if video and args.deflicker:
                    options["deflicker"] = True
                signature = weights.verify("video" if video else args.mode)
                job = Job.open(root, args.input, "video" if video else "photo", options, signature)
            else:
                job = Job.load(root)
                if args.action == "assemble" and job.record["kind"] != "video":
                    raise ValueError("仅视频任务可拼合帧序列")
                if args.action == "refine" and job.record["options"].get("mode") != "regional":
                    raise ValueError("请先运行双模型区域融合")
                if args.action != "assemble" and fingerprint(job.source) != job.record["input_sha256"]:
                    raise ValueError("源文件指纹已改变")
                (root / ".cancel").unlink(missing_ok=True)
                models = None
                if args.action != "assemble":
                    mode = "video" if job.record["kind"] == "video" else job.record["options"]["mode"]
                    if weights.verify(mode) != job.record["models"]:
                        raise ValueError("续算要求原来的模型版本")
                    models = Models(weights, job.record["options"]["device"])
            boxes = load_box_options(args.regions) if args.action == "refine" else None
            return execute(job, models, args.action, lossless=getattr(args, "lossless", False),
                           deflicker=getattr(args, "deflicker", False), boxes=boxes)
    except Exception as error:
        event("error", message=str(error), type=type(error).__name__)
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
