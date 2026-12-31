# [INPUT]: Depth Pro 2 H+ 的半分辨率特征与官方逆深度输出层。
# [OUTPUT]: 原分辨率逆深度。超出 MPS 卷积索引容量时分条计算。
# [POS]: 网页模型的 MPS 兼容层。编码器、解码器和模型权重沿用官方实现。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import logging

from torch import Tensor, cat, nn


MPS_INDEX_LIMIT = (1 << 31) - 1
TILE_PIXELS = 4 * 1024 * 1024
# 前后各一层 3×3 卷积。中间以步幅 2 和核宽 2 上采样。
# 每条带在半分辨率保留两行邻域，裁掉对应的高分辨率边缘。
HALO = 2


class MPSDepthHead(nn.Module):
    def __init__(self, head: nn.Sequential):
        super().__init__()
        self.head = head

    def forward(self, features: Tensor) -> Tensor:
        batch, _, height, width = features.shape
        output_elements = batch * self.head[1].out_channels * height * width * 4
        if features.device.type != "mps" or output_elements <= MPS_INDEX_LIMIT:
            return self.head(features)

        rows = max(1, TILE_PIXELS // (batch * width * 4))
        logging.getLogger("depth-pro-web").debug("分条计算深度输出层：%d×%d", width * 2, height * 2)
        stripes = []
        for start in range(0, height, rows):
            end = min(start + rows, height)
            top = max(0, start - HALO)
            bottom = min(height, end + HALO)
            strip = self.head(features[..., top:bottom, :].contiguous())
            stripes.append(strip[..., 2 * (start - top):2 * (end - top), :].contiguous())
        return cat(stripes, dim=-2)
