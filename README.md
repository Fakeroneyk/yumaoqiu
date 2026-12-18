# 羽迹 RallyLens

面向固定机位录制比赛和练习的球友。目标是在 Windows 离线完成逐分复盘、选证据、开练和同条件复测。当前为接管与设计评审期，尚无通过验收的客户端或安装包。

- 先读 [项目状态](PROJECT_STATUS.md)、[恢复点](management/NEXT_ACTION.md) 和 [委托全文](docs/01-项目规划/项目委托原文.txt)。
- 只读基线 [产品](羽迹-v1.0-产品设计.html) · [技术](羽迹-v1.0-技术设计.html) · [Demo](羽迹-v1.0-交互Demo.html)。三份保持同目录，直接离线打开。Demo 的示例与真实工作台分开，不能据此判断软件或算法验收通过。
- [任务](management/TASKS.md) · [缺陷](management/BUGS.md) · [验收](management/ACCEPTANCE.md) · [独立评审](docs/08-评审记录/)。
- 本机 Python、Node 和 FFmpeg 工具在项目根执行。用 `python tools/media_audit.py` 仅读取素材元数据。加 `--full --cuda` 计算全文摘要并硬解主视频与音频，去掉 `--cuda` 可软件解码。完整输出含路径信息，仅在 .local/media。本工具针对本批 MP4，不代表正式导入逻辑。
- 历史 rallylens、技术设计 及实验视频原位保留，不入库。禁止运行旧版发布脚本。生成页与媒体缓存不进 Git。未经明确授权不外发任何真实数据。

## 生成和验证设计草案

Windows PowerShell 在项目根执行。仅构建需要 Python 3.11 以上。浏览器开发自测使用本机 Chrome、Node.js 24、Playwright 1.62.1、FFmpeg。脚本优先使用已配置的模块路径，也会查找本机 Codex 运行时。离线构建不下载依赖。

```powershell
./check-design.ps1 -BuildOnly
./check-design.ps1
./check-design.ps1 -ReplayLocalEvidence
./check-design.ps1 -ReplayLocalEvidence -WithQA
```

首条生成 [产品复审稿](out/v1.1/羽迹-v1.1-产品设计.html)、[交互演示](out/v1.1/羽迹-v1.1-交互Demo.html)、[技术对照稿](out/v1.1/羽迹-v1.1-技术设计.html) 和 [追踪矩阵](docs/06-测试与验收/追踪矩阵.md)。第二条重复构建比对哈希并执行开发自测。第三条额外使用 EXP-002 的本机证据。另有独立 QA 脚本 `node tests/qa_draft.cjs`。历史 `tests/qa_baseline.cjs` 用于重现 v1.0 的已知失败，预期非零退出。单独运行 Node 测试时请确保能解析 Playwright。

第四条还会复跑独立 QA 编写的用例。每轮测试的脚本摘要、页面摘要和退出码保存在 .local/design-runs/独立编号/result.json，另存逐项输出。复跑不会自动写入评审签署。

不直接编辑生成页。规则源位于 design/，检查工具位于 tools/。开发自测采用隔离的合成片，真实场景抽查材料另见 [EXP-002](docs/07-算法实验/EXP-002.md)。本目录尚无正式应用的启动或安装脚本。
