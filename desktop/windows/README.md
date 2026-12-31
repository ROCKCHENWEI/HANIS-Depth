# HANIS Depth 0.1.3 Windows CUDA 迁移

公开仓库提供源码。源码启动见[项目说明](../../README.md)。以下步骤适用于已构建的迁移包。

本包用于 Windows 11 x64 非商业科研。将迁移目录完整复制到目标机。建议留出至少 30 GB 空间，用于解压、安装和测试输出。

| 显卡 | 计算能力 | 首轮实机测试 |
| --- | --- | --- |
| GeForce RTX 5080 | 12.0 | 先验证 1080p，再用两帧窗口验证 4K |
| NVIDIA RTX PRO 6000 Blackwell | 12.0 | 同样验收，再试标准四帧窗口 |
| NVIDIA RTX 6000 Ada Generation | 8.9 | 兼容测试。GPU 预检通过后单独记录 |

计算能力以 [NVIDIA CUDA GPU 表](https://developer.nvidia.com/cuda/gpus) 为准。测试包内置 CPython 3.12.12、PyTorch 2.15.0 cu132、torchvision 0.29.1 cu132、H+、焦距权重与 V2 Large。使用对应显卡支持 CUDA 13.2 的 NVIDIA 驱动，以 R595 或更新分支作为测试基线。无需另装 CUDA Toolkit。Windows 驱动从 [NVIDIA 驱动页](https://www.nvidia.com/drivers/) 获取。参考 [CUDA 13.2 发行说明](https://docs.nvidia.com/cuda/archive/13.2.0/cuda-toolkit-release-notes/index.html)。

## 解压与启动

迁移目录内有 `安装包`、`源码`、`测试素材` 和校验清单。在迁移目录打开 PowerShell。

```powershell
$Zip = ".\安装包\HANIS-Depth-0.1.3-windows-x64-cuda-research-test.zip"
Get-FileHash -Algorithm SHA256 -LiteralPath $Zip
New-Item -ItemType Directory .\runtime
tar.exe -xf $Zip -C .\runtime
if ($LASTEXITCODE -ne 0) { throw "HANIS ZIP extraction failed" }
& ".\runtime\payload\HANIS Depth.exe"
```

将 SHA-256 与目录中的 `SHA256SUMS.txt` 核对后再解压。也可运行 `runtime\Install-HANIS.cmd` 安装到当前用户。测试包未签名。保留同目录下的模型许可与第三方声明。Windows 自带 `tar.exe` 可解压 ZIP。见 [Microsoft Windows tar 文档](https://learn.microsoft.com/en-us/windows/tar/)。

在「设备」选 NVIDIA CUDA，也可使用自动。CUDA 预检会执行 BF16 矩阵乘法。失败时停止任务并显示驱动或运行时错误。CPU 档可用于排查。

## 真机验收

从同一个 PowerShell 运行。RTX PRO 6000 Blackwell 将卡名改为 `RTX PRO 6000`。Ada 将卡名改为 `RTX 6000 Ada`。每次使用新的输出目录。单次先测 1080p，确认后再执行 4K 的两段测试。

```powershell
$Gpu = "RTX 5080"
$Res = (Resolve-Path .\runtime\payload\resources).Path
$Python = Join-Path $Res "runtime\python.exe"
$Smoke = Join-Path $Res "windows\smoke.py"
& $Python $Smoke --expect-gpu $Gpu --photo ".\测试素材\photo.jpg" --video ".\测试素材\1080p24.mp4" --output ".\验收-1080p"
& $Python $Smoke --expect-gpu $Gpu --photo ".\测试素材\photo.jpg" --video ".\测试素材\4k25.mp4" --video ".\测试素材\4k50.mp4" --output ".\验收-4K"
```

脚本记录实际显卡、CUDA 版本、照片和视频规格、耗时及 PyTorch 峰值已分配显存。默认两帧窗口。通过后，可加 `--standard-window` 试跑四帧窗口，并核对 `report.json` 的实际窗口。4K 指 3840 × 2160。25／50 fps 是输入帧率和导出帧率。

1. 查看每个输出目录的 `report.json` 和日志。H+、V2 和视频任务均须记录 CUDA 设备。
2. 检查视频 PNG 数量、帧率和尺寸。引擎会逐帧比较 FFV1 与 16 位灰度 PNG。
3. 从界面打开视频输出目录，检查原版与去闪版的同步播放、步进和再次导出。使用另一段长视频补测连续处理、取消与续算。

## 继续开发

将公开仓库含子模块克隆到迁移目录的 `源码`。开发环境需 Node.js 和 uv。可先用便携包自带的 Python、CUDA 和模型运行源码。保持上面的 `$Res` 和 `$Python` 设置。

```powershell
$env:HANIS_PYTHON = $Python
$env:HANIS_MODEL_ROOT = Join-Path $Res "models"
Set-Location .\源码
$env:PYTHONPATH = (Resolve-Path .\vendor\depth-pro-2\src).Path
& $env:HANIS_PYTHON .\web\hanis.py --device cuda check-device
npm ci --prefix desktop
npm --prefix desktop test
npm --prefix desktop start
```

若要安装独立开发环境，运行 `uv venv --python 3.12 .venv-win`，再运行 `uv pip install --python .venv-win\Scripts\python.exe -r desktop/windows/requirements-cuda.txt`，并把 `HANIS_PYTHON` 更新为该解释器的绝对路径。

在源码目录运行 `uv run --no-project --python 3.12 desktop/package_offline.py windows --model-root "$env:HANIS_MODEL_ROOT" --output .\desktop\dist\cuda-next` 可重建便携 ZIP。原生分卷安装可加 `--inno` 并指定 ISCC.exe。正式分发需另行签名和验收。

## Adversarial Review

- 显卡名称可能相近。脚本核对实际卡名和计算能力。旧驱动或不匹配的 wheel 由 CUDA 运算预检拦住。
- 5080 不同素材的显存需求各异。先用两帧窗口验收。仅在试跑四帧报显存不足时降两帧。出图分辨率不变。
- SHA-256 用于迁移后校验。模型和附带许可保留在解压目录。测试报告使用新目录，防止覆盖旧证据。
- 当前构建机是 macOS。Windows 运行、安装、GPU 峰值和 4K 吞吐等待对应显卡真机验收。
