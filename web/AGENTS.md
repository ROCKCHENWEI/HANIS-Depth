# web/
> L2 | 上层：../AGENTS.md

- server.py — 在回环地址调度深度任务。提供双模型对照、相对标尺和下载。
- batch_depth.py — HANIS 在 macOS 清点 JPEG、运行推理并验收输出。复用 DepthPipeline。
- test_batch_depth.py — 验证输出规划与续跑指纹。
- HANIS.md — 记录批处理流程、模型分工、命令和验收条件。
- mps_head.py — 分条执行超出 MPS 索引容量的逆深度输出层。保留原分辨率与邻域。
- depth_anything.py — 使用 CUDA、MPS 或 CPU 运行 V2 Large。
- image_depth.py — 调用 V2，导出相对逆深度，融合 V2 全局层次和 H+ 前景细节。
- 融合方案.md — 记录融合单位、保留范围、验证与失败处置。
- depth_scale.py — 从双模型浮点深度生成共同标尺、Cividis 预览和区域统计。
- test_depth_scale.py — 验证分位数、对齐准入、查色和融合权重。
- regional_fusion.py — 用三条原图法线剖面验证 H+ 的边线。沿 V2 两侧深度平台转移过渡形状。
- recompute_regional.py — 读取 HANIS 缓存和指定区域。校验源图并独立发布区域融合、审查数据和 16 位 PNG。
- test_regional_fusion.py — 验证远景边线接管、错位拒绝、保护区与天空伪影限制。
- hanis.py — 解析桌面与命令行请求，发布任务状态与进度。
- hanis_task.py — 保存输入指纹、项目记录、取消信号和单写者锁。
- hanis_models.py — 核对离线权重。实测 CUDA BF16。提供 CUDA、MPS 和 CPU 推理。
- hanis_photo.py — 复用旧缓存并输出原尺寸融合、共同色标和局部审查。
- hanis_video.py — 验证源帧、提交 PNG 分段、续算并从序列拼合两种视频。
- hanis_deflicker.py — 从 PNG 估计各镜头的前景波动。输出逐帧单调修正表。
- test_hanis.py — 验证任务指纹、分镜、取消恢复、帧率与 16 位往返。
- fusion_preset.py — 插值融合强度。编码共用色表与实时预览数据。
- fusion-preview.js — 按共用色表显示当前强度。更新融合下载链接。
- index.html — 上传、联动预览、共同色标、区域统计和默认导出。
- app.js — 重开任务。同一坐标驱动原图、深度图和强度对照。
- style.css — 联动布局、色表、取样框和区域统计表。

[PROTOCOL]: Update this header on change, then check AGENTS.md

## 本机运行

批处理入口与复用方法见 [HANIS.md](HANIS.md)。

按[项目说明](../README.md)配置环境。在仓库根目录执行 `python web/server.py`。
访问 `http://127.0.0.1:8787`。单次接收一个不超过 1 GiB 的文件。
图片默认使用 Depth Anything V2 Large，可切换 H+。
双模型模式依次推理同一张图片，并导出融合结果。
「联动对照」给三个深度结果和 100% / 140% 套用 Cividis。
共同标尺取 V2 的 P02 与 P98。H+ 对齐未通过时显示诊断状态。
融合强度默认 100%。对照区固定下载默认 100% 的原尺寸 16 位 PNG。页面底部的融合下载使用滑杆当前值。
SDQH0149 提供海面、窗框、杯口、桌沿和椅背定位。
原图框标出取样区。统计表使用截断前的 P10 / P50 / P90。
V2 和融合导出彩色 PNG、16 位相对逆深度 PNG 和相对逆深度 NPZ。H+ 保留米制 NPZ。
网页与批处理使用项目根目录的 `models`。
V2 通常按原像素推理。超出 MPS 索引容量的输入先等比缩小，导出时恢复原图尺寸，网页提示实际推理尺寸。
视频保持输入尺寸推理，使用 4 帧窗口与 1 帧重叠。
视频导出彩色 MP4，可选逐帧 16 位逆深度 ZIP。
服务正常退出时删除暂存的对照原图与深度结果。下载的文件保留在浏览器指定的位置。
