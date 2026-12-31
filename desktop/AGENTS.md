# desktop/

> L2 | 上层 ../AGENTS.md

- package.json 与 package-lock.json — 固定 Electron 版本、MIT 许可和开发启动入口。
- main.cjs — 单写任务队列。用系统选择器授予文件访问。
- runtime.cjs — 在开发环境定位上游子模块。安装后定位内置引擎。
- preload.cjs — 向沙箱渲染进程公开任务与文件选择接口。
- media.cjs — 限制项目媒体路径。支持视频字节范围。
- index.html — 分析选项、图片与视频对照、区域工具和导出。
- renderer.js — 维护联动坐标、视频导出开关与原版对照。
- style.css — 工作台布局和联动视口样式。
- fetch_models.py — 从官方源下载模型并验证清单。
- model-hashes.json — 固定五个文件的 SHA-256。
- package_offline.py — 生成内置模型、运行时和许可的离线包。
- requirements-engine.txt — 固定打包用的模型与媒体依赖。
- windows/ — Windows CUDA 依赖、离线安装、真机验收与迁移指南。
- test/ — 桌面协议测试与 Electron 实窗验收。
- README.md — 安装、操作、构建和验收步骤。

[PROTOCOL]: Update this header on change, then check AGENTS.md
