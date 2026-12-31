# HANIS Depth

**离线图片与视频深度分析工作台** · 中文 | [English](README.en.md)

把一张照片或一段视频拖进桌面应用，联动放大原图与深度图，查看窗框、屋檐或运动轮廓。照片可选 V2、H+ 或区域融合。视频用 H+ 连续推理，支持逐帧检查、断点续算和从已有 PNG 重新导出。

![SDQH0149 海景对照，原图、V2、H+ 诊断和区域融合](docs/images/sea.jpg)

SDQH0149 的海面与窗框沿用 V2，桌椅和杯口由局部核验决定是否采用 H+。深蓝表示远处，黄色表示近处。图中 H+ 的全图对齐处于诊断状态。

## 图片 · 从全图对齐到局部选边

```mermaid
flowchart TD
    A["原图转正"] --> B["V2 Large 相对逆深度"]
    A --> C["H+ 米制深度 Z"]
    B --> D["P02 和 P98 建立 0–100 标尺"]
    C --> E["转换为 1/Z"]
    D --> F["拟合格校准"]
    E --> F
    F --> G["留出格评估 P50、P90 和秩相关"]
    D --> H["V2 保留场景层次"]
    E --> I["三条平行剖面核验候选边线"]
    A --> I
    I --> J{"边线可靠且在保护区外？"}
    J -->|是| K["用 H+ 形状细化过渡"]
    J -->|否| H
    K --> L["复查双边和过冲"]
    L -->|有风险| H
    L -->|通过| M["原尺寸 16 位 PNG"]
    H --> M
    G --> N["对齐状态与区域统计"]
```

- **共同标尺**　逐图采样 V2 的相对逆深度。P02 映射到 0，P98 映射到 100。Cividis 预览使用同一标尺。H+ 的米制估计和焦距另存为 NPZ。
- **全图诊断**　把图像分成 24 × 16 格，预留约四分之一用于验证。用其他有效格稳健拟合 `a × (1/Z) + b`。P50 描述典型分差，P90 描述较大的分差。通过条件包括 P50 ≤ 5、P90 ≤ 15、Spearman ρ ≥ 0.85，以及有效格数量和深度跨度达标。
- **区域融合**　以 V2 两侧深度为基准，检查 H+ 边线的位置、方向和宽度。可靠的远景轮廓也能参与。框选 V2 保护区或确认天空后，可复用缓存重算。原来的 100% 与 140% 预设可从旧项目载入。

![SDQH0219 飞檐局部，四种视图使用同一裁切范围](docs/images/roof.jpg)

SDQH0219 的全图对齐处于诊断状态。放大屋檐可见 H+ 在远处保留了清晰的轮廓。SDQH0228 的人工确认天空区清理了 12 处孤立亮斑。[七个案例的区域数据](docs/regional-validation.json)

## 视频 · 从连续推理到无损导出

```mermaid
flowchart TD
    A["MP4 或 MOV"] --> B["核对帧时间戳、方向和镜头切换"]
    B --> C["均匀抽取至多 16 帧确定全片色标"]
    C --> D["H+ 分镜头推理，窗口 4 帧，重叠 1 帧"]
    D --> E["每段最多 96 帧，校验后提交"]
    E --> F["16 位 PNG 序列和帧清单"]
    F --> G["Cividis MP4 预览"]
    F --> H["可选 FFV1 MKV"]
    F --> I["可选轻量去闪"]
    I --> J["独立导出与同步对照"]
```

支持 H.264 或 HEVC 的恒定 24、25、50 fps 素材，转正后最大 4096 × 2160，边长须为偶数。低内存档使用两帧窗口。续算核对源文件、权重和已提交帧的指纹。轻量去闪按镜头估计前景波动，平滑尺度为 2.5 帧，单帧修正最多 1 个标尺点。

![4K 25 fps 实拍片段的首帧和 H+ 深度图](docs/images/video.jpg)

## 验收记录

| 测试 | 结果 |
| --- | --- |
| [130 张照片](docs/photo-validation.json) | 全部通过 6192 × 4128 原尺寸 16 位输出验收。全图对齐通过 47 张，诊断 81 张，无法建立候选 2 张。 |
| [竖屏视频与去闪](docs/video-validation.json) | 1076 × 1926，24 fps，共 361 帧。无漏帧或重帧。原版与去闪版的 FFV1 解码像素分别与对应 PNG 逐值一致。 |
| [Apple Silicon 4K 短片](docs/video-validation.json) | 3840 × 2160，25 fps 共 10 帧，50 fps 共 8 帧。50 fps 双镜头测试保留前 4 帧后续算完成。 |
| [Windows CUDA 构建](docs/windows-build.json) | 0.1.3 测试包通过归档校验。RTX 5080 和 RTX PRO 6000 Blackwell 真机推理待验收。 |

这些记录来自本地测试。对齐指标衡量两个模型的相对一致性。视频帧率指素材和导出规格。仓库提供匿名统计和预览图，原始素材与安装包保存在本机。

## 桌面界面

用上游示例图测试联动缩放与保护区。截图中的输出目录使用示例路径。

![HANIS 桌面应用，原图和融合结果显示同一个取样框](docs/images/desktop.png)

## 从源码启动

准备 Git、uv、Node.js 24 和 npm。先阅读下方模型许可。首次安装联网下载依赖和约 4.6 GiB 模型文件，下载工具按 [SHA-256 清单](desktop/model-hashes.json) 核验。安装完成后可离线推理。Windows 需支持 CUDA 13.2 的 NVIDIA 驱动。

### macOS · Apple Silicon

```bash
git clone --recurse-submodules https://github.com/ROCKCHENWEI/HANIS-Depth.git
cd HANIS-Depth
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -r desktop/requirements-engine.txt
export PYTHONPATH="$PWD/vendor/depth-pro-2/src"
python desktop/fetch_models.py
python web/hanis.py check-models
npm ci --prefix desktop
npm --prefix desktop start
```

### Windows 11 x64 · NVIDIA CUDA

```powershell
git clone --recurse-submodules https://github.com/ROCKCHENWEI/HANIS-Depth.git
Set-Location HANIS-Depth
uv venv --python 3.12 .venv
$env:PYTHONPATH = (Resolve-Path .\vendor\depth-pro-2\src).Path
$Python = ".\.venv\Scripts\python.exe"
uv pip install --python $Python -r desktop/windows/requirements-cuda.txt
& $Python desktop/fetch_models.py
& $Python web/hanis.py --device cuda check-models
npm ci --prefix desktop
npm --prefix desktop start
```

## 命令行与测试

在仓库根目录执行。Windows 使用上面的 `& $Python` 代替 `python`。视频示例使用自己的 `clip.mp4`。中断时执行 `resume`。完成后用 `assemble` 从已有 PNG 生成去闪版。

```bash
python web/hanis.py run --input vendor/depth-pro-2/assets/example.jpg --mode regional --project jobs/photo
python web/hanis.py run --input clip.mp4 --project jobs/video --lossless
python web/hanis.py resume --project jobs/video
python web/hanis.py assemble --project jobs/video --deflicker --lossless
```

```bash
python -m unittest discover -s web -p 'test_*.py'
npm --prefix desktop test
```

[桌面与打包手册](desktop/README.md) · [Windows 真机验收](desktop/windows/README.md) · [macOS 批处理与对齐方法](web/HANIS.md) · [旧版融合预设](web/融合方案.md)

## 许可与归属

HANIS 自研代码采用 MIT 许可。Apple Depth Pro 2 代码通过固定版本的子模块引入，沿用上游软件许可。H+ 与焦距估计模型仅限非商业科研和学术开发。HANIS 在 MPS 上以分条计算适配 H+ 输出层，沿用原始权重。Depth Anything V2 Large 权重采用 CC BY-NC 4.0。第三方依赖遵循各自许可。请在使用模型前阅读相关条款。

[MIT](LICENSE) · [Apple software license](https://github.com/apple-aiml-research/ml-depth-pro-2/blob/aa389cbb0b74341664ed663a0966c859905cd6c0/LICENSE) · [Apple model license](https://github.com/apple-aiml-research/ml-depth-pro-2/blob/aa389cbb0b74341664ed663a0966c859905cd6c0/LICENSE_MODEL) · [Depth Anything V2 Large](https://huggingface.co/depth-anything/Depth-Anything-V2-Large-hf) · [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)

> Apple Machine Learning Research Model is licensed under the Apple Machine Learning Research Model License Agreement.

## Adversarial Review

- 纹理边缘或雾气可能误导模型。放大核对轮廓，必要时标记 V2 保护区。
- 0–100 标尺逐图或逐视频建立。跨场景比较距离时需要独立的测量基准。
- 4K50 每分钟的未压缩 16 位深度约为 50 GB。长任务需检查剩余空间和接缝。短片记录仅覆盖表中帧数。
