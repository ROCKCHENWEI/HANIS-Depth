# [INPUT]: 统一模型目录中的清单、H+、焦距和 V2 Large 权重。
# [OUTPUT]: CUDA、MPS 与 CPU 推理接口、设备探测及权重指纹。
# [POS]: HANIS 图片和视频工作进程的模型边界。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

from dataclasses import replace
from functools import cached_property
import json
import os
from pathlib import Path
import sys

import numpy as np
import torch

from depth_pro_2.model import PRESETS, create_model_and_transforms
from hanis_task import fingerprint
from mps_head import MPSDepthHead


ROOT = Path(__file__).resolve().parent.parent
HPLUS = PRESETS["depthpro2-h"]
H_WEIGHTS = (HPLUS.checkpoint_uri.rsplit("/", 1)[-1], HPLUS.fov_checkpoint_uri.rsplit("/", 1)[-1])
V2_ASSETS = ("config.json", "preprocessor_config.json", "model.safetensors")
DEVICES = ("auto", "cuda", "mps", "cpu")


def select_device(requested):
    if requested not in DEVICES:
        raise ValueError(f"未知设备 {requested}")
    if requested == "auto":
        if (sys.platform == "win32" and torch.version.cuda) or torch.cuda.is_available():
            return "cuda"
        return "mps" if torch.backends.mps.is_available() else "cpu"
    if requested == "mps" and not torch.backends.mps.is_available():
        raise ValueError("当前机器无法使用 MPS，请选择 CPU")
    return requested


def probe_device(device):
    details = {"device": device, "torch": str(torch.__version__)}
    if device != "cuda":
        return details
    runtime = torch.version.cuda
    if not runtime:
        raise RuntimeError("当前 PyTorch 不含 CUDA，请使用 HANIS NVIDIA 版运行时")
    try:
        # 用真实内核验证驱动、架构和 BF16，而不是只验证显卡枚举。
        torch.cuda.init()
        gpu = torch.cuda.current_device()
        name = torch.cuda.get_device_name(gpu)
        capability = torch.cuda.get_device_capability(gpu)
        if not torch.cuda.is_bf16_supported(including_emulation=False):
            raise RuntimeError(f"{name} 不支持本机 BF16")
        matrix = torch.ones((16, 16), device="cuda", dtype=torch.bfloat16)
        if (matrix @ matrix).float().mean().item() != 16.0:
            raise RuntimeError("BF16 运算结果异常")
    except RuntimeError as error:
        raise RuntimeError(f"CUDA {runtime} 预检失败。核对此显卡的 NVIDIA 驱动：{error}") from error
    return {**details, "cuda": runtime, "gpu": name, "capability": list(capability),
            "vram_mib": torch.cuda.get_device_properties(gpu).total_memory // 1024**2,
            "wheel_arches": torch.cuda.get_arch_list()}


class Weights:
    def __init__(self, root=None):
        self.root = Path(root).resolve() if root else ROOT / "models"
        self.hplus = self.root / "hplus"
        self.v2 = self.root / "v2"

    def verify(self, mode):
        paths = []
        if mode in ("hplus", "regional", "video", "all"):
            paths.extend(self.hplus / name for name in H_WEIGHTS)
        if mode in ("v2", "regional", "all"):
            paths.extend(self.v2 / name for name in V2_ASSETS)
        result = {}
        for path in paths:
            if not path.is_file() or not path.stat().st_size:
                raise FileNotFoundError(f"找不到已安装的模型文件 {path.name}")
            result[path.name] = fingerprint(path)
        expected = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        for path in paths:
            if result[path.name] != expected[path.relative_to(self.root).as_posix()]:
                raise ValueError(f"模型指纹校验失败 {path.name}")
        return result


class Models:
    def __init__(self, weights, device="auto"):
        self.device = select_device(device)
        self.device_info = probe_device(self.device)
        self.weights = weights
        if self.device == "cpu":
            torch.set_num_threads(min(12, os.cpu_count() or 1))

    def reset_memory_peak(self):
        if self.device == "cuda":
            torch.cuda.reset_peak_memory_stats()

    def memory_peak_mib(self):
        if self.device == "cuda":
            return round(torch.cuda.max_memory_allocated() / 1024**2, 1)
        return None

    @cached_property
    def hplus(self):
        config = replace(HPLUS, checkpoint_uri=self.weights.hplus / H_WEIGHTS[0],
                         fov_checkpoint_uri=self.weights.hplus / H_WEIGHTS[1])
        model, transform = create_model_and_transforms(config, self.device)
        if self.device == "mps":
            model.head = MPSDepthHead(model.head).eval()
        return model, transform

    @cached_property
    def v2(self):
        from depth_anything import create
        return create(self.weights.v2, self.device)

    def photo_v2(self, image):
        from depth_anything import infer
        return infer(image, self.v2, self.device)

    def photo_metric(self, rgb, focal=None):
        model, transform = self.hplus
        output = model.infer(transform(rgb), f_px=focal)
        return output["depth"].float().cpu().numpy(), float(output["focallength_px"])

    def photo_inverse(self, rgb, focal):
        model, transform = self.hplus
        return self.inverse(model.infer(transform(rgb), f_px=focal))

    def focal(self, images):
        model, transform = self.hplus
        with torch.inference_mode():
            return float(model.fov.focal_length_px(torch.stack([transform(rgb) for rgb in images])))

    def video_inverse(self, images, window, focal):
        model, transform = self.hplus
        for output in model.infer_video(map(transform, images), window=window, overlap=1, f_px=focal):
            yield self.inverse(output)

    @staticmethod
    def inverse(output):
        inverse = output["inverse_depth"].float().cpu().numpy()
        return inverse * np.float32(inverse.shape[-1] / float(output["focallength_px"]))
