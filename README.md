# 羽迹 RallyLens

面向固定机位录制比赛和练习的球友。目标是在 Windows 离线完成逐分复盘、选证据、开练和同条件复测。v1.1 设计基线已冻结。尚无通过验收的客户端或安装包。

**开发基线**　[产品](羽迹-v1.1-产品设计.html) · [技术](羽迹-v1.1-技术设计.html) · [交互演示](羽迹-v1.1-交互Demo.html) · [冻结记录](docs/08-评审记录/REVIEW-025-D3汇总.md)。首次从源码恢复请运行 `./verify-baseline.ps1 -Publish`，再从根目录打开任一 HTML，三个文件须位于同一目录。

- 先读 [项目状态](PROJECT_STATUS.md)、[恢复点](management/NEXT_ACTION.md) 和 [委托全文](docs/01-项目规划/项目委托原文.txt)。
- 只读基线 [产品](羽迹-v1.0-产品设计.html) · [技术](羽迹-v1.0-技术设计.html) · [Demo](羽迹-v1.0-交互Demo.html)。三份保持同目录，直接离线打开。Demo 的示例与真实工作台分开，不能据此判断软件或算法验收通过。
- [任务](management/TASKS.md) · [缺陷](management/BUGS.md) · [实施账本](docs/06-测试与验收/实施账本.md) · [验收](management/ACCEPTANCE.md) · [独立评审](docs/08-评审记录/)。
- 本机 Python、Node 和 FFmpeg 工具在项目根执行。用 `python tools/media_audit.py` 仅读取素材元数据。加 `--full --cuda` 计算全文摘要并硬解主视频与音频，去掉 `--cuda` 可软件解码。完整输出含路径信息，仅在 .local/media。本工具针对本批 MP4，不代表正式导入逻辑。
- 历史 rallylens、技术设计 及实验视频原位保留，不入库。禁止运行旧版发布脚本。生成页与媒体缓存不进 Git。未经明确授权不外发任何真实数据。

## 接续当前工作

上下文压缩后可以留在原对话继续。每次恢复都以[当前恢复点](management/NEXT_ACTION.md)、[项目状态](PROJECT_STATUS.md)、工作区和实际进程为准。恢复前核对账户额度，至少保留 30%。每轮核对磁盘，按[开发目录清理](docs/06-测试与验收/开发目录清理.md)处理已证实无用的副本。

确需换对话时，先在旧对话要求「请在安全的检查点收尾，暂停本项目续跑和旧对话执行，写好恢复点，确认可交接后告诉我」。等确认无在途写入、测试及旧续跑后，在同一个本地项目的新对话发送以下文字。新对话无法确认原任务已停时，先只读核对，避免两边同时改动。

> 接管羽迹 RallyLens。先按 AGENTS.md 读取委托、项目状态和全部管理文件，核对最近提交、未提交修改、在途进程、目标与续跑状态。确认只有当前对话执行后，从 management/NEXT_ACTION.md 最新恢复点继续。保留至少 30% 额度，每轮安全检查磁盘。只在本机处理，不重复已验任务或上次一次性实片复测，不重复建目标和续跑。先简报接续位置，再继续工作。

## 看球记分

打开 [羽迹-看球记分.html](out/playbook/f2e136b78338/羽迹-看球记分.html)，手动选择浏览器支持的本机 MP4 或 WebM，确认画面后可以边看边记一局，采集回合起止并回看。**离开页面前下载 JSON 工作稿。** 重开时需再选片核对。真实 HEVC 兼容和自动分析仍待验。见[手册](docs/09-用户手册/看球记分.md)及[独立验收](docs/08-评审记录/REVIEW-102-看球记分验收.md)。从源码生成请在 Windows 项目根运行 `python -I -B -X utf8 -W error tools/build_playbook.py`。

## 离线逐分本

单局手录可直接打开 `out/scorebook/d64d10ef7497/羽迹-逐分本.html`。可记局中起分、待核、改判、移动、撤销并下载逐分表。**离开前下载 JSON 工作稿，另开空页验证可重开。** 当前页面不会自动保存。可单独复制 HTML 离线使用，不读录像，不能自动判分。详见[手册](docs/09-用户手册/离线逐分本.md)和[单局验收范围](docs/08-评审记录/REVIEW-098-离线逐分本验收.md)。从源码恢复请在 Windows 项目根执行 `python -I -B -X utf8 -W error tools/build_scorebook.py`，产物目录对应首行版本号。

## 独立离线技术库

[使用说明](docs/09-用户手册/离线技术库.md) · [测试与已知边界](docs/06-测试与验收/TEST-115A-离线技术库.md)

在项目根运行 `python -I -B -X utf8 -W error tools/build_guide.py`，打开 `out/guide/<首行版本号>/羽迹-技术库.html`。该文件可单独复制和离线使用，不需要运行 Python 或本地服务。刷新或离开前请导出希望保留的收藏。七类 73 项的档位说明识别规划，尚未连到桌面训练计划和视频识别。

## Windows 本机工程预览

在装有 WebView2 的 Windows 本机使用 PowerShell 7。在项目根执行 `./build.ps1` 生成开发包，`./start.ps1` 打开客户端，`./test.ps1 -Desktop` 运行当前包的完整桌面测试。两种测试模式均需测试用 Python 3.12.14 x64 可在隔离选项 `-I` 下导入 NumPy，本机验证版本为 2.3.5，用于合成音轨与波形检查。运行客户端无需另装 NumPy。程序可打开和刷新本机档案、显示只读状态、调整本次会话的隐私保护，以及从原生窗口选择单段录像，托管副本或仅保留引用。第九包 91cc62e41e82 通过[31 组桌面回归](docs/06-测试与验收/M1-录像资料集成说明.md)和[109B1 独立验收](docs/08-评审记录/REVIEW-108-录像资料独立验收.md)。使用[录像资料与检索](docs/09-用户手册/本机启动.md#给录像加资料按练习目标查找)，可按场次、对手及练习目标联合筛选。新档案支持保存和恢复上一版，旧档案需等副本迁移验证后才能填写资料。第十二包 0dd59d622822 的[原片核对与重连](docs/09-用户手册/本机启动.md#原片改名或移动后重新关联录像)已通过 [38 组桌面回归](docs/06-测试与验收/M1-来源重连集成说明.md)和[独立验收](docs/08-评审记录/REVIEW-113-来源重连独立验收.md)。

第十四包 f963feef096f 可在「拍摄检查」中[查看主视频时长和方向](docs/09-用户手册/本机启动.md#查看主视频时长和方向)，也可检查编码、尺寸和帧数。[46 组整包回归](docs/06-测试与验收/M1-主视频时长集成说明.md)和[116 独立验收](docs/08-评审记录/REVIEW-116-主视频时长独立验收.md)已通过该分项。十秒动态样片的[核心组件](docs/06-测试与验收/M1-动态样片受控输出集成说明.md)已用合成片完成 138 项集成测试。第十六包 150984a9539a 已接入内部样片管道，[整包回归](docs/06-测试与验收/M1-样片管道集成说明.md) 54/54，[管道独立复验](docs/08-评审记录/REVIEW-123-样片管道独立验收.md)通过。开发版已在「拍摄检查」接入[动态样片播放](docs/09-用户手册/本机启动.md#在拍摄检查里看一段录像)，可定位和查看原帧时间戳。第十九包 c8651eabdca3 [整包回归](docs/06-测试与验收/M1-窗口样片集成说明.md) 58/58，[静音合成片独立验收](docs/08-评审记录/REVIEW-127-窗口样片独立验收.md)通过。声音和实片仍待验收，尚未提供质量判定和自动分析。仅用隔离测试档案和测试副本。

第七包 3899847a1add 在前版修复文件打开异常的基础上，修复了持有目录时仍可改名的问题。[代码复审](docs/08-评审记录/REVIEW-063-M1目录固定代码.md)、[桌面集成](docs/06-测试与验收/M1-导入集成说明.md)和[独立验收](docs/08-评审记录/REVIEW-064-M1目录固定验收.md)通过，[手动导入 a01 至 a12](docs/08-评审记录/REVIEW-044-M1手动导入汇总.md)均已签署，含六段 4K 实片新增、重复与重开。桌面播放另验。此前候选包均为历史对照，尚未正式发布。

- [本机启动说明](docs/09-用户手册/本机启动.md) · [依赖、构建和诊断](docs/03-技术设计/构建与启动.md) · [启动用例](docs/06-测试与验收/TEST-201-M0启动.md) · [隐私用例](docs/06-测试与验收/TEST-106-隐私模式.md)
- [发送控制验证](docs/06-测试与验收/TEST-106B-发送控制.md)使用合成请求和本机内存接收器。桌面测试附带[应用进程离线观测](docs/06-测试与验收/M0-离线观测.md)，仅检查本轮启动的应用进程。当前客户端没有外部发送入口。M0 已通过[独立功能验收](docs/08-评审记录/REVIEW-039-M0发送汇总.md)，完整隐私验收仍含系统级出站与实际服务。
- 构建需要本地 SDK、七份固定版本的轮包及摘要与 [EXP-011](docs/07-算法实验/EXP-011.md) 相同的本机 FFmpeg 和 FFprobe。开发者在可联网且缺少缓存时才需要单独执行 `./build-support/restore.ps1`，客户端不会下载组件。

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

不直接编辑生成页。规则源位于 design/，检查工具位于 tools/。开发自测采用隔离的合成片，真实场景抽查材料另见 [EXP-002](docs/07-算法实验/EXP-002.md)。Windows 客户端独立构建，见开头的 M0 说明。

## D2 风险实验

[架构提案](docs/05-架构决策/ADR-002.md) 和 [实验记录](docs/07-算法实验/) 说明实测依据。每个实验独立于业务代码。已有三份 v1.0 保留原样，D2 更新只落入独立的 v1.1 生成目录及追踪文档。

```powershell
python -B tools/check_experiments.py
python -B tools/check_experiments.py --local-evidence --package
```

在 Windows x64 开发机执行。默认使用虚构输入、本机环回、临时文件，检查两份归档的二进制实验摘要，再执行强杀恢复、隐私协议、撤销、视觉边界、时间映射、合成双屏和评测器。需要 Python、Node、FFmpeg、FFprobe 和 psutil。第二条增加 EXP-007 本机观测回放、EXP-008 报告哈希核验与 PyInstaller 独立进程构建，不重复原片推理。实验脚本摘要、运行范围、退出码和日志保存在 .local/experiment-runs 的新目录中。

可选 `--desktop` 会额外运行隐藏 Windows 窗口，播放合成片，另由无窗口测试读取 6 个真实文件各 53 字节比对大文件偏移。需先具备 EXP-004 的本地 SDK 缓存。真实媒体实验按各自报告另验。没有真实样本或独立真值时不能据这些命令判断算法达标。

## 离线生成 v1.1 设计基线候选

在 PowerShell 7 中执行 `./verify-baseline.ps1`。使用上述开发机依赖。先核对 D2 输入并独立生成两次，比较三份页面摘要，检查所有指定文字以外没有改动。输出位于 out/freeze/v1.1。浏览器以离线配置核对链接、标题、图表、移动宽度、打印和关键交互。失败时退出，逐次记录保存于 .local/freeze-runs。

使用 -Publish 时，用归档的 D3 清单核对每个文件才能发布。根目录任一同名文件与目标摘要不同即停止，不覆盖本机差异。三件套逐项发布，意外退出后再次运行可继续补缺。较早的复审稿保留原摘要供历史回归。

## M1 单项复测

在 Windows 开发机使用 Python 3.12.14 x64、已有开发包和本机生成的 [EXP-011](docs/07-算法实验/EXP-011.md) 合成件。以下命令在项目根执行，结果保存在 .local。独立媒体组件尚未接入工作台。

- [源帧定位](docs/06-测试与验收/TEST-017B-源帧定位.md)使用 `python -I -B -X utf8 -W error tests/timeline/check.py`，缺少已验证的合成长片时可按固定参数生成。
- [预览逐帧回源](docs/06-测试与验收/TEST-017D-预览回源.md)使用 `python -I -B -X utf8 -W error tests/preview/run.py`，只检查视频轨。
- [导入续拷交叉验证](docs/06-测试与验收/TEST-109A-手动导入.md)使用 `python -I -B -X utf8 -W error tests/space/check.py`，还需 Node。

- [受控短窗](docs/06-测试与验收/TEST-017H-受控预览.md)分进程、音轨和整体三项。在项目根分别用 `python -I -B -X utf8 -W error` 运行 `tests/clip/test_writer.py`、`tests/clip/test_sound.py`、`tests/clip/test_clip.py`。由本机合成素材生成并解码 MP4。结果只供核验，临时视频退出后回收。

- [双路源帧对齐](docs/06-测试与验收/TEST-017I-双路源帧对齐.md)依次运行 `tests/compare/test_alignment.py`、`tests/compare/test_oracle.py`、`tests/compare/test_media.py`，每条使用 `python -I -B -X utf8 -W error`。最后一项生成不同帧率的两段合成视频，核对源帧和预览画面。

- [4K 预览性能实验](docs/07-算法实验/EXP-015.md)在第七包和指定运行时上执行。按文档先运行三个 test 脚本，再运行 `python -I -B -X utf8 -W error experiments/exp015/run.py`。一次只测一个进程树。只用本轮生成的 4K 合成片。正常退出表示测试完成，是否达标见四次生成和两组定位结果。

- [单源预览会话](docs/06-测试与验收/TEST-017K-预览会话.md)在同一受控会话中生成、读取和回查预览。先运行 tests/session 下的三个 test 脚本，再执行 `python -I -B -X utf8 -W error tests/session/measure.py`。用输出的临时目录名作为 profile_open.py 的唯一参数可再次测量三个独立会话的准备开销。每个窗口的定位请求只能用于该窗口。此组件尚未接入 Windows 客户端。
