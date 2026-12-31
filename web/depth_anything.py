# [INPUT]: 原图 RGB、设备和本机 V2 Large 权重。
# [OUTPUT]: 输出原图尺寸的相对逆深度 NPZ，并记录实际推理尺寸。
# [POS]: 桌面进程直接推理。网页子进程按本机设备推理。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

from math import ceil, sqrt
from contextlib import nullcontext
from pathlib import Path
import sys

import numpy as np
from PIL import Image
import torch
from torch import nn
from torch.nn.functional import grid_sample
from transformers import AutoModelForDepthEstimation
from depth_pro_2.utils import default_device

PATCH = 14
MAX_PATCHES = ((1 << 31) - 1) // (256 * 8**2)


def patch_count(width, height):
    return max(2, ceil(width / PATCH)) * max(2, ceil(height / PATCH))


class MPSOutputHead(nn.Module):
    """分条执行 V2 输出层，保持双线性采样坐标和卷积邻域。"""

    def __init__(self, head):
        super().__init__()
        self.head = head

    def forward(self, features, patch_height, patch_width):
        head = self.head
        height, width = patch_height * head.patch_size, patch_width * head.patch_size
        if height * width * head.conv2.in_channels < 2**31:
            return head(features, patch_height, patch_width)

        projected = head.conv1(features[head.head_in_index])
        input_height = projected.shape[-2]
        x = torch.linspace(-1, 1, width, device=projected.device)
        scale = (input_height - 1) / (height - 1)
        result = []
        rows = max(2, min(168, 1_050_000 // width))
        for start in range(0, height, rows):
            end = min(start + rows, height)
            # 输出卷积需要相邻一行。采样坐标以整图为基准。
            top, bottom = max(0, start - 1), min(height, end + 1)
            src_top = int(top * scale)
            src_bottom = min(input_height, int((bottom - 1) * scale) + 2)
            strip = projected[..., src_top:src_bottom, :].float().contiguous()
            y = torch.arange(top, bottom, device=projected.device, dtype=torch.float32)
            y = (y * scale - src_top) * (2 / (src_bottom - src_top - 1)) - 1
            yy, xx = torch.meshgrid(y, x, indexing="ij")
            grid = torch.stack((xx, yy), dim=-1).unsqueeze(0)
            sampled = grid_sample(strip, grid, padding_mode="border", align_corners=True)
            depth = head.conv3(head.activation1(head.conv2(sampled)))
            result.append(head.activation2(depth[..., start-top:end-top, :]).contiguous())
        return torch.cat(result, dim=-2).squeeze(1) * head.max_depth


def create(weights, device):
    model = AutoModelForDepthEstimation.from_pretrained(weights, local_files_only=True)
    if model.config.patch_size != PATCH or model.config.depth_estimation_type != "relative":
        raise ValueError("V2 权重配置与相对逆深度模型不符")
    model = model.to(device).eval()
    if device == "mps":
        model.head = MPSOutputHead(model.head).eval()
    return model


def infer(rgb, model, device):
    original_height, original_width = rgb.shape[:2]
    width, height = original_width, original_height
    if patch_count(width, height) > MAX_PATCHES:
        scale = sqrt(MAX_PATCHES / patch_count(width, height))
        width, height = max(1, int(width * scale)), max(1, int(height * scale))
        while patch_count(width, height) > MAX_PATCHES:
            width, height = max(1, int(width * .98)), max(1, int(height * .98))
        rgb = np.array(Image.fromarray(rgb).resize((width, height), Image.Resampling.LANCZOS))
    pad = lambda side: max(2, ceil(side / PATCH)) * PATCH - side
    rgb = np.pad(rgb, ((0, pad(height)), (0, pad(width)), (0, 0)), mode="edge")
    image = torch.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).to(device, dtype=torch.float32)
    mean = image.new_tensor([.485, .456, .406]).view(1, 3, 1, 1)
    std = image.new_tensor([.229, .224, .225]).view(1, 3, 1, 1)
    image = (image.div_(255) - mean) / std
    precision = torch.autocast(device, dtype=torch.bfloat16) if device in ("mps", "cuda") else nullcontext()
    with torch.inference_mode(), precision:
        predicted = model(pixel_values=image).predicted_depth
    depth = predicted[0, :height, :width].float().cpu().numpy()
    if (width, height) != (original_width, original_height):
        resized = Image.fromarray(depth).resize(
            (original_width, original_height), Image.Resampling.BICUBIC,
        )
        depth = np.maximum(np.asarray(resized), 0)
    if not np.isfinite(depth).all():
        raise ValueError("Non-finite relative depth")
    return depth, (width, height)


def run(source: Path, target: Path, weights: Path, device=None):
    device = device or default_device().type
    if device == "mps" and not torch.backends.mps.is_available():
        raise RuntimeError("当前系统无法使用 MPS")
    rgb = np.load(source, allow_pickle=False)
    depth, size = infer(rgb, create(weights, device), device)
    np.savez(target, relative_inverse_depth=depth, inference_size=np.array(size))


if __name__ == "__main__":
    if len(sys.argv) not in (4, 5):
        raise SystemExit("usage: depth_anything.py INPUT.npy OUTPUT.npz WEIGHTS_DIR [mps|cuda|cpu]")
    run(*(Path(path) for path in sys.argv[1:4]), *sys.argv[4:])
