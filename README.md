# 羽迹 RallyLens

面向固定机位录制比赛和练习的球友。目标是在 Windows 离线完成逐分复盘、选证据、开练和同条件复测。当前为接管与设计评审期，尚无通过验收的客户端或安装包。

- 先读 [项目状态](PROJECT_STATUS.md)、[恢复点](management/NEXT_ACTION.md) 和 [委托全文](docs/01-项目规划/项目委托原文.txt)。
- 只读基线 [产品](羽迹-v1.0-产品设计.html) · [技术](羽迹-v1.0-技术设计.html) · [Demo](羽迹-v1.0-交互Demo.html)。三份保持同目录，直接离线打开。Demo 的示例与真实工作台分开，不能据此判断软件或算法验收通过。
- [任务](management/TASKS.md) · [缺陷](management/BUGS.md) · [验收](management/ACCEPTANCE.md) · [独立评审](docs/08-评审记录/)。
- 本机 Python、Node 和 FFmpeg 工具在项目根执行。用 `python tools/media_audit.py` 仅读取素材元数据。加 `--full --cuda` 计算全文摘要并硬解主视频与音频，去掉 `--cuda` 可软件解码。完整输出含路径信息，仅在 .local/media。本工具针对本批 MP4，不代表正式导入逻辑。
- 历史 rallylens、技术设计 及实验视频原位保留，不入库。禁止运行旧版发布脚本。生成页与媒体缓存不进 Git。未经明确授权不外发任何真实数据。
