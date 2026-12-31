# HANIS Depth

非商业科研用的离线深度工作台。桌面界面和命令行共享处理引擎。

## 安装与使用

公开仓库提供源码。首次使用请阅读[项目说明](../README.md)。下方安装步骤适用于已构建的离线包。

Mac Apple Silicon 使用 DMG。打开磁盘映像，将 HANIS Depth 拖到应用程序目录。可直接启动本机验收过的应用副本。

Windows 11 x64 解压完整 NVIDIA 测试包。可直接启动 `payload/HANIS Depth.exe`，或运行 `Install-HANIS.cmd` 安装到当前用户。用原生 Inno Setup 构建时运行生成的 `HANIS-Depth-Setup.exe`，并把分卷留在同一目录。参见 [Windows CUDA 迁移指南](windows/README.md)。

1. 拖入图片或恒定 24／25／50 fps 的本地 MP4、MOV。视频支持 H.264 与 HEVC。最大尺寸为 4096 × 2160，支持转向。
2. 选择输出目录。照片默认 V2，可用 H+ 或按区域融合。旧缓存可选单图目录或整个批次目录。
3. 开始分析。照片可同步缩放拖动。区域模式可在原图划保护区或天空框，再用缓存重算。
4. 视频任务输出原尺寸灰度 16 位 PNG、帧清单和 Cividis MP4。勾选无损视频还会生成 FFV1 MKV。可打开现有任务并续算，也可用已完成的 PNG 序列重新拼合。
5. 打开现有视频任务，勾选「轻量去闪」，点击「从 PNG 重新导出」。预设沿用 2.5 帧平滑尺度，单帧修正上限为深度标尺的 1 点。新版输出到独立导出目录，包含 16 位 PNG、FFV1 MKV 和同步对照用的两段 MP4。关闭开关再导出可切回原版。

## 开发与打包

仓库根目录运行。开发环境共用一个 Python 和模型目录。安装包使用内置 Python 和模型。

```shell
export PYTHONPATH="$PWD/vendor/depth-pro-2/src"
npm --prefix desktop ci
npm --prefix desktop start
.venv/bin/python -m unittest discover -s web -p 'test_*.py'
npm --prefix desktop test
.venv/bin/python desktop/package_offline.py mac
.venv/bin/python desktop/package_offline.py windows
```

默认输出目录为 `desktop/dist/bundles`。构建可用 `--output` 指定新目录。Mac 正式签名使用 `--sign-identity`，公证使用已配置的 `--notary-profile`。Windows 原生构建传入 `--inno`。发布签名另传 `--signtool` 与证书库中的 `--certificate-thumbprint`。未提供发布证书时，文件名标记为科研测试包。

## 命令行

```shell
.venv/bin/python web/hanis.py check-models
.venv/bin/python web/hanis.py --device cuda check-device
.venv/bin/python web/hanis.py run --mode regional --input /path/photo.jpg --project /path/photo-project
.venv/bin/python web/hanis.py run --input /path/clip.mov --project /path/clip-project --lossless
.venv/bin/python web/hanis.py resume --project /path/clip-project
.venv/bin/python web/hanis.py assemble --project /path/clip-project --lossless
.venv/bin/python web/hanis.py assemble --project /path/clip-project --deflicker
```

`--reuse-cache /path/cached-photo` 复用指纹一致的双模型输出。`refine --project ... --regions ...` 使用归一化矩形重算。矩形按左、上、右、下排列。区域类型为 `preserve` 或 `sky`。视频的 `--low-memory` 使用两帧窗口。记录中的 RSS 为进程内存。

## Adversarial Review

- 修改源文件、模型或任务参数会触发指纹检查。分段目录完整提交，续算逐帧复核已提交 PNG。
- 区域融合按剖面筛选 H+。合成后发现新增多次穿越或过冲时，减弱该处修正。保护区的浮点值逐像素复核。
- 视频固定色标与窗口。分段上下文限制在同一镜头内。运行中保留磁盘余量并校验成品帧数。
- 去闪仅修正可匹配的前景波动。各镜头独立估计。分段接缝两帧共用修正量。像素仅按本帧深度查表。FFV1 发布前与新 PNG 逐帧比对。
- 渲染进程通过沙箱和媒体令牌读取授权文件。输入路径由文件选择器和项目记录约束。
- 正式发布依赖真实系统的安装、签名和断网闭环。先验收本机与交付包，再扩展支持平台。
