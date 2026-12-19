# REVIEW-114 · 主视频时长核心代码独立审查

2026-12-20 · review114 · [109B3a 方案](../03-技术设计/主视频时长与拍摄检查.md) · [d01–07](../06-测试与验收/TEST-109B3-主视频时长与拍摄检查.md)

**初审因 BUG-165（P1）退回，修复后核心代码复审通过，可进入正式集成。** 基于 6f51051 后的在制代码。只审 Python 档案、会话、媒体、时间表依赖、构建输入与对应测试。桌面、页面、整包运行和独立功能验收另签。本次独立执行只用隔离 NTFS 档案、虚构字节与内存探测输出，未调用媒体工具、浏览器、GUI 或构建，未访问用户原片。

## 初审发现

1. **BUG-165（P1）**。写窗口的检查命令会补写末次回执。先在独立档案提交一条虚构引用，修订为 1。分别在发送检查命令前、读取期间把第 1 份提交对应回执移出。两次都返回 inspected 并重新生成该文件。第三次移走后用过期修订 0 请求，返回 STALE，仍写回了回执。三次回执内容均与移走的文件相同，未见原片或提交内容改写。这违反任何终态不得改变档案的要求。正常档案下仅对照起止快照的用例未覆盖该路径。
2. 初版 [rl_imports.py](../../src/core/rl_imports.py) 第 353 行先同步调用 status，至第 371–374 行才启动检查。初版 [rl_archive.py](../../src/core/rl_archive.py) 第 277、282 行的两次 _current 也经过第 181–196 行的回放及写者修复分支。若缺失回执对应托管片，[rl_library.py](../../src/core/rl_library.py) 第 321–326 行可在首个 waiting 前全量重读，取消无法送达。需在工作线程中进行只读回放，包括起始与结束复核，禁止因检查创建档案或修复回执，并保留常规刷新恢复能力。

## 其他核查

- d01–03。检查 [rl_inspection.py](../../src/core/rl_inspection.py) 第 16–21、81–120 行及 [reader.py](../../components/rl_timeline/reader.py) 第 15–45 行。两次探测均限定 V 和继承的同一只读句柄，核对唯一视频流、帧号所属流、尺寸、首 PTS、声明总帧数。[index.py](../../components/rl_timeline/index.py) 第 65–93 行按严格递增 PTS 与正末帧时长计算 Fraction。独立测试把声明流时长设为不同值，末帧 600 与 601 得 9999 和 10000 毫秒。负起点及不足 1 毫秒有效。乱序、哨兵、超界、重复、缺尾时长、首帧与帧数错误均拒绝。
- d05。第 25–78 行比较矩阵系数和角度，逐帧检查侧数据。0、90、−90、−180 的结果分别为 0、90、270、180。缺失单帧矩阵、冲突、重复、仅帧含矩阵及旧 rotate 标签均保守返回 unknown。独立执行范围止于解析。四角方向、HEVC 10 位、封面顺序和坏尾另核开发自测，仍需随包实跑。
- d04、d06。初版 [rl_library.py](../../src/core/rl_library.py) 第 333–344 行按最新提交取条目。[rl_sources.py](../../src/core/rl_sources.py) 第 95–148 行令托管仅走固定文件，引用沿用已提交映射，保持目录与文件锁至修订复查结束。新建双会话实测两种来源均可在读者窗口取消、释放、重试，同长末字节变化在调用探测前拒绝。托管片扫描期间另窗写入新提交，检查返回 STALE。检查成功仅返回本次展示字段，无选片或播放授权。
- d07。[assemble.py](../../build-support/assemble.py) 第 17–21、50–68 行与 [test_m0.py](../../tools/test_m0.py) 第 26–41、128–139 行纳入时间表源码、搜索目录及检查测试。初审两个生产清单均为 40 个文件，核对 21 份相关源码与测试摘要并静态编译。源模式实际导入的三个时间表模块均来自项目组件目录。[wire.py](../../tests/inspection/wire.py) 第 138–160 行在随包模式校验输入和包。仍须在本次修复后的新包核实 PyInstaller 解析路径、实际核心管道和双窗。

## 初审证据

从根目录用 `python -I -B -X utf8 -W error .local/114-inspect/check.py` 复现三种回执时序。同参数执行该目录的 `audit.py`，只替换媒体进程的输出以运行真实散列、解析、档案和会话代码。下表为本机记录，独立复现与开发自测分列。开发记录逐件核对输入摘要，八组回归另核对日志摘要、用例名与退出码。

|本机记录|初审所见|SHA-256|
|---|---|---|
|114-inspect/tmp96_gbbej/report.json|独立复现三次写入|c0597e2e10eeb7519ea6563d28720b0e94f47d877f2abd5d03a935931856cc40|
|114-inspect/tmphxzv8nzs/report.json|独立检查 27 个解析项、7 个双会话结果及 21 项输入|833b1de0d549e4e05dd74c381b9407b5f56352443ad3082f2fcfc4bd007e3bde|
|109b3/tmpd09u4p1p/result.json|开发回归 8 组 97 项，未含 BUG-165|8e1258137c4006d4f9a9ff307cca9dfc6bb4fb90330ffff37598d0f7c2340f83|
|109b3-media/tmppw_77gl8/result.json|合成媒体开发自测 11 项，零跳过|2e974032c1ee6188412dda85ae63b76b75a823e9b6e64de74214e46d4e8ea440|
|109b3/wire-_686bgx2/result.json|源码管道开发自测 11 次检查，档案未变|852bde5446eb4d1bd4f21f18c84a24556ad448c4c2666d071194e6cb62d194e1|

## BUG-165 修订复审

修后 [rl_imports.py](../../src/core/rl_imports.py) 第 351–356 行在调用 status 前进入后台检查，保留互斥和首个 waiting。[rl_archive.py](../../src/core/rl_archive.py) 第 154–161、180–193、287、292 行要求已有打开的档案、提交与回执齐全，读取前后均按修订检查取消。缺少末次回执时先拒绝，检查不触发写者修复或托管内容补验。原有刷新恢复分支保留。

- 原脚本三种时序均先 running，再 UNAVAILABLE。三次都没有重建回执。额外在托管件移走末回执，写者、读者均拒绝，未进全文补验和媒体调用，档案快照不变。常规写者刷新后原回执逐字节恢复，未初始化的目录保持空。
- 分别在第一次回放及读完媒体后的第二次回放处理修订 0 时取消。工作线程分别停在修订序列 [0] 和 [0,1,2,0]，均返回 cancelled，文件句柄释放，重试成功。独立复跑 [test_session.py](../../tests/inspection/test_session.py) 14/14，复核包含第 193–266 行新增用例。解析与双会话项复跑通过。
- [wire.py](../../tests/inspection/wire.py) 第 124–132 行加入移动末次回执及常规刷新对照。开发管道 12 次结果对应快照调整前的脚本 f8fb18e40e33。最终第 21 行只跳过 archive/writer.lock，另以四个同名文件验证，其余三处全部进入快照。最终脚本的真实随包进程检查留给新包集成。

从根目录重跑前述两个脚本，另运行 `python -I -B -X utf8 -W error .local/114-inspect/recheck.py`。复核开发回归 19 个输入及八组日志。初审和复审两份独立检查报告均包含所审 21 项完整输入摘要。下表记录四份变动文件的 SHA-256 前 12 位。

|文件|初审|复审|
|---|---|---|
|src/core/rl_archive.py|5568c8654488|32ad1096bdc0|
|src/core/rl_imports.py|1b764b270f95|072ffbc4a843|
|tests/inspection/test_session.py|fe53e9a0dcef|b87dfa673f77|
|tests/inspection/wire.py|bfbc94e7296e|afe6586924a2|

|本机记录|复审所见|SHA-256|
|---|---|---|
|114-inspect/tmpp7gx2j1r/report.json|原三组时序均不写入|77244187f072df9c56ab08f0834452ba70e467562557a37ca3c0efff9164eb47|
|114-inspect/tmpffzf_et7/report.json|独立复跑解析、双会话及输入核对|2419c752838d3f6b4f6bc68d609dc422e94d4d20837f6e2eaf7b32f8db6fa3d5|
|114-inspect/tmppdn4c8eh/report.json|独立补测托管、取消、重试、未打开档案及会话 14 项|197b764cf0d2028e53b1b62562a1e25c57555f9bae8b88408e409257b037840a|
|109b3/tmplmk1v9an/result.json|开发回归 8 组 100 项|3f201b570ebbffb4700b320f2cde271eef24805f1cd45256ae13f8359ae2f298|
|109b3/wire-69k7g5zi/result.json|源码管道 12 次，修后核心及快照调整前脚本|453a2e18e831845262804fea736a91d42448f49b164d20048746802f2cf490d6|
