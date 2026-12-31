# [INPUT]: 已解压的 HANIS CUDA 包、照片和测试视频。
# [OUTPUT]: CUDA 与模型推理证据、导出项目、验收日志。
# [POS]: Windows 目标机的离线验收入口。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description="HANIS NVIDIA 实机烟测")
    parser.add_argument("--expect-gpu", required=True, help="例如 RTX 5080 或 RTX PRO 6000")
    parser.add_argument("--photo", required=True, type=Path)
    parser.add_argument("--video", required=True, action="append", type=Path)
    parser.add_argument("--output", required=True, type=Path, help="新建的验收目录")
    parser.add_argument("--standard-window", action="store_true", help="试跑标准四帧窗口")
    args = parser.parse_args()
    for path in (args.photo, *args.video):
        if not path.is_file():
            parser.error(f"找不到测试素材 {path}")
    resources = Path(__file__).resolve().parents[1]
    engine = resources / "engine"
    if not (engine / "web/hanis.py").is_file():
        parser.error("请用离线包 resources 目录中的 smoke.py")
    args.output.mkdir(parents=True)
    env = {**os.environ, "PYTHONPATH": str(engine / "src"), "PYTHONUTF8": "1"}
    worker = [sys.executable, "-B", str(engine / "web/hanis.py"),
              "--device", "cuda", "--weights", str(resources / "models")]

    def run(label, *command):
        log = args.output / f"{label}.log"
        print(f"{label} -> {log}", flush=True)
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run([*worker, *map(str, command)], env=env,
                                    stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError(f"{label} 失败。查看 {log}")
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
                if line.startswith("{")]

    device = next(item for item in run("gpu", "check-device") if item["event"] == "device")
    if args.expect_gpu.casefold() not in device["gpu"].casefold():
        raise ValueError(f"实际使用 {device['gpu']}，预期 {args.expect_gpu}")
    run("weights", "check-models")
    report = {"device": device, "cases": []}
    smi = shutil.which("nvidia-smi")
    if smi:
        info = subprocess.run([smi, "--query-gpu=name,driver_version,memory.total",
                               "--format=csv,noheader"], capture_output=True, text=True)
        report["nvidia_smi"] = info.stdout.strip()

    def verify(label):
        project = args.output / label
        job = json.loads((project / "job.json").read_text(encoding="utf-8"))
        if job["state"] != "done" or job["device_info"]["gpu"] != device["gpu"] or not job["peak_vram_mib"]:
            raise RuntimeError(f"{label} 未记录完整 CUDA 推理")
        report["cases"].append({"case": label, "media": job["media"],
                                "elapsed_seconds": job["elapsed_seconds"],
                                "peak_vram_mib": job["peak_vram_mib"]})
        return project, job

    for mode in ("hplus", "v2"):
        label = f"photo-{mode}"
        run(label, "run", "--input", args.photo.resolve(), "--project", args.output / label, "--mode", mode)
        project, job = verify(label)
        if not (project / job["outputs"][mode]["download"]).is_file():
            raise RuntimeError(f"{label} 缺少深度图")

    for index, video in enumerate(args.video, 1):
        label = f"video-{index:02d}"
        input_spec = next(item for item in run(f"{label}-input", "inspect", "--input", video.resolve())
                          if item["event"] == "input")
        window = [] if args.standard_window else ["--low-memory"]
        run(label, "run", "--input", video.resolve(), "--project", args.output / label,
            "--deflicker", "--lossless", *window)
        project, job = verify(label)
        media, outputs = job["media"], job["outputs"]
        if (media["size"], media["rate"], media["frames"]) != (
                input_spec["size"], input_spec["rate"], input_spec["count"]):
            raise RuntimeError(f"{label} 导出规格与源视频不同")
        for name in ("baseline", "preview", "lossless"):
            if not (project / outputs[name]["path"]).is_file():
                raise RuntimeError(f"{label} 缺少 {name}")
        if len(list((project / outputs["frames"]["path"]).glob("*.png"))) != media["frames"]:
            raise RuntimeError(f"{label} PNG 序列不完整")
    evidence = args.output / "report.json"
    evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(evidence)


if __name__ == "__main__":
    main()
