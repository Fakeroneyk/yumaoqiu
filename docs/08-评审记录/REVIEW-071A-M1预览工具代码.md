# REVIEW-071A · M1 预览会话工具与进程

2026-12-19，非作者审查人 review_071a。依据[预览会话](../03-技术设计/预览会话.md)和 [TEST-017K](../06-测试与验收/TEST-017K-预览会话.md) k01、k02、k03、k07，审查工具持有、受信调用关系、异常回收和对应测试。使用本地 Windows、Python 3.12.14 及第七包的已校验媒体程序，只运行两帧 64×48 合成片。未接触用户原片，未启动桌面或长片、4K 测量。审查范围不含整体验收与性能签署。

## 首审驳回 · BUG-106 · P2

**本版工具路径暂不准入正式集成。** 两个成功退出的真实探测进程在收尾期间超过缩短后的无进展时限，调用方仍收到结果。需修正时限判定，增加回归并独立复审。

|首轮输入|SHA-256|
|---|---|
|[tools.py](../../components/rl_session/tools.py)|ccdbe2993514e5dca4fa124d53758ac5c24898af53e007e885f7605acfe50b94|
|[test_tools.py](../../tests/session/test_tools.py)|5e1f1517423f5d5d7b9a99cf0cbce67d57a416a6bf6da85d2972e1a6043a9008|
|第七包 3899847a1add 的 bundle.json|247cd7de11a5004fb7043009f14df342c8d1515cbf9704e36ed3d50595d4fde7|
|合成片|d547f34070eeb3591afbf019be536d69d1f31952e645943ac90f11c64e5b05d6|
|独立驱动 .local/071a/verify.py|20409ef71b76c366ace0520058a58c35e2a273a57de31bd6bb36335d9b235fa3|

### 复现与判据

项目根运行 `python -I -B -X utf8 -W error .local/071a/verify.py`。结果 .local/071a/tmpn312bfx6/review.json 的 SHA-256 为 e5db87f024ba72f7e62b2712f3982e8746501ddac1690b94cf24957489cf5509。按记录的 failures 判定，9 项中 7 项符合预期。每次运行先后确认包及输入稳定。

仅在两个负例内把 media._TIMEOUT 从 120 秒缩至 0.4 秒。分别延迟实际 wait(timeout=0.04) 正常返回后的交还和实际解析完成后的返回，各 0.65 秒。使用真实计时、工具输出和退出码。表中用时计整个 job.run。每次延迟本身都已超过测试阈值。

|场景|秒|进程退出码|预期|实测|
|---|---:|---:|---|---|
|正常探测|0.047|0|两帧|两帧|
|等待方迟返|0.688|0|UNAVAILABLE/timeout|两帧|
|解析线程迟返|0.687|0|UNAVAILABLE/timeout|两帧|
|恢复原设置重试|0.031|0|两帧|两帧|

首版 tools._read 第 63–76 行只在等待前比较 output.updated 和 start。若 wait 报正常退出，循环结束。随后即使回收线程或关闭管道耗时过长，交付前也只复核来源、取消和输出有效性。120 秒无进展与 21600 秒总时限共用这个分支。上述实测只注入短时限，未运行六小时任务，亦未观察到真实录像自然超时。

建议复用同一时限检查，在退出轮询、进程及两根管道线程回收完毕、来源和取消复核后，交付前重新核对两个期限。已有失败不得被收尾时的超时覆盖。补充等待方与解析方迟返、零退出、重试和无残留断言。

### 通过项与边界

- 独立重跑 `python -I -B -X utf8 -W error tests/session/test_tools.py`。8/8 通过，记录的 19 个子进程全部退出，无跳过或残留。独立结果 .local/017k/tmposlbcfk5/result.json 和开发结果 .local/017k/tmp1h63x0sj/result.json 的 SHA-256 同为 6496cafd126597477bbf40c547cc3ff708ef97e445f4d9dbbe374ab74c46d055。现有超时例采用零时限，首轮轮询已拒绝，无法覆盖成功退出后的分支。
- locked 对两份程序分别使用 rl_media._tool，ExitStack 持有目录、程序和祖先锁。核对固定摘要和目录、线程归属及重入状态。独立重跑覆盖副本拒绝写删改名、父目录改名失败、第二程序损坏、准备中取消、退出后独占重开及失效对象拒绝。未改动实际程序。
- 读取路径使用固定程序名、输入句柄、受控管道、仅 SystemRoot 环境和无窗口启动。reader、preview、sound 生成参数，writer._encode 借用 tools.tool。参数检查依赖包内受信调用者，禁止把内部运行器开放给外部参数。工具锁与调用方异常清理独立，原用例验证 OSError 和 RuntimeError 对象身份保持不变。
- 独立驱动另在第一、第二根读取线程真正启动后立即抛 RuntimeError，两次均返回 UNAVAILABLE/tool，随后可正常重试。两根管道关闭后触发的取消返回 DENIED/cancelled。9 项全部未遗留活动读取线程或开启的管道，子进程均已回收，源摘要保持一致。未测强制终止宿主、系统断电或底层永久阻塞。

## BUG-106 修订复审通过

复审人 review_071a。核对 .local/017k/tmpfi_nzdm3/result.json，SHA-256 为 409d42b63a9adab3ee8c8e996f5e93aca61ac4ec5c0b164c182fd4e18007a9b8。该记录使用首轮 tools.py，新增的 test_late_wait 与 test_late_parse 均失败，两个进程均正常退出。修订后，_read 保留起始时刻与最新进展时刻，_Tools.run 在回收进程、线程和管道并完成 tool 上下文的最后一次回调后，交付前复用轮询期间的 _check_deadlines。发生错误时不会再执行成功路径上的期限判定。两个原阈值不变。

|复审输入或本机证据|SHA-256|
|---|---|
|components/rl_session/tools.py|40b878f02b9ac29a2f54c7661169afaa48d2b1d8837fc151a77fa8c0c23d73c8|
|tests/session/test_tools.py|d32493b3d68eab947f0776eb704fafc7bbf1dbc218aa9887f8434fea95e07fd0|
|.local/071a/tmpifk4le7a/result.json|fd3003cf1b282f2363ee6a003c9708b19187a964a31c126d98f708fe3e8ab1e4|
|.local/071a/tmpsxmtcgzc/review.json|036be7af1f749cbd9ba89903965e744f1aadd86a6597c453a725f49ac907216e|
|.local/071a/edges.py|ba3ba61e9d4357353b954127b3eab8af274ffe387f992bd5e9cee8f8441c790c|
|.local/071a/tmprbi07p0b/edges.json|2f72c0b1f2182c25a3e7621652a86b90a852952164c08f94048af89d4672c500|

沿用原环境、程序和合成片。使用 `python -I -B -X utf8 -W error` 运行下列三组测试。

1. 从 tests/session 导入 test_tools，仅把 AREA 重定向至 .local/071a，调用 main()。11/11 通过，29 个受测进程全部回收，目录无残留。结果与开发记录 .local/017k/tmpb0zm2460/result.json 逐字节摘要一致。
2. 原样运行 .local/071a/verify.py，摘要与初审一致，9/9 通过。等待方和解析方迟返分别耗时 0.688 秒和 0.687 秒，进程退出码均为 0，两次均返回 UNAVAILABLE/timeout。随后重试正常。
3. 运行 .local/071a/edges.py，7/7 通过。真实探测并解析视频时间表，两根管道关闭后在第二次回调中延迟 0.65 秒，0.4 秒无进展阈值下实测 0.687 秒，返回 UNAVAILABLE/timeout。另六项只替换本测试进程中两个组件的时钟输入，保留真实程序与输出。令最近的逐行进展发生在第 20 秒，至第 139.999 秒成功、第 140 秒拒绝。将测试无进展时限设为 30000 秒以隔离总时限，第 21599.999 秒成功、第 21600 秒拒绝。最后回调同时跨过两种期限并分别抛来源冲突、返回取消时，冲突异常对象原样传回，取消仍为 DENIED/cancelled。各例均立即在同一工具上下文成功重试。含基准和重试的 15 个受测子进程均正常退出，未留活动读取线程或管道，源摘要不变。

**同意上述冻结版本的工具与进程专项进入正式集成。** 定向复审未测六小时实际运行、真实录像或完整会话性能。BUG-106 的最终关闭仍需正式集成和独立 QA。

## BUG-110 · 072 初验驳回后的工具专项复审通过

[072](REVIEW-072-M1预览会话验收.md) 初验发现，在首轮集成版本上，后到的数据行和空 EOF 都可能掩盖已过期的无进展时限。此前 BUG-106 复审只验证了进程退出、解析结束和最后回调时的期限。核对 .local/017k/tmp0y6bokf2/result.json，SHA-256 为 dffe86ec0baa75e038572261ce3478462ba2417075a776b87a4d6fd36114f048。旧版工具运行 13 项，test_late_eof 与 test_late_final_row 失败，和 072 的问题一致。

当前会话专用 _Output 将绝对起始时刻、最近实际进展与基类的 updated 分开记录。标准输出读线程在每次读行返回后先与上一次实际进展比较。间隔大于或等于无进展限时时置 progress 为 None，后续任何行都不能重新赋值。未过期时仅非空行记进展。轮询和交付前均检查该标志、120 秒无进展和 21600 秒总时限。清理顺序及取消、读取失败和消费方异常的处理分支未变。最终期限检查只在成功路径执行，已有错误不会被收尾时的超时替换。

|修订输入或证据|SHA-256|
|---|---|
|components/rl_session/tools.py|6fa4a42b17576e8dd58bdc0dae2abacf7b86fb8e9b9ea2440df0cd89979f1f14|
|tests/session/test_tools.py|c2075d3db1221d772d74e23e7a797a59aae4aa687374e74b2bde6747a4f518ad|
|开发 .local/017k/tmpbh9nus7f/result.json|0d303c031f4495478749028e5841acb44146cb01fbdd0e6c454be5a4c1dd41fd|
|.local/071a/recheck110.py|da56e440d364272b1993e801b0c470842b3fe535d5edd1e537fb23be0a6b957f|
|.local/071a/tmpyqntydux/review.json|21ccff5cab3d5ba1da115f71b8cbd3f7dc99810430aca63c4d0f01d149bb0584|
|.local/071a/tmphea1qg2x/review.json|5e60c7c5795e27783a1d56fa41e70969de27e0e65515f9ef97252e992337109c|
|.local/071a/bounds110.py|704f0976e9bc7a83259d13c0edde33bae9a1bef024146e713a54ef155b6b29b1|
|.local/071a/tmpihfsflmc/clock.json|c77dc8ebde3eacbcbf42c5e56712c789256d9993b05775271cdc847dabc252d0|

开发记录 15/15，47 个受测子进程退出。核对首行、中间行、末行、EOF 和拆分到 EOF 前后的停顿对照、最终回调中取消与超时并发时保留取消、每次失败后重试等用例。独立复审沿用上述 Python 参数，执行以下三组。

1. recheck110.py 只将 .local/072/late.py 的工作目录改至 .local/071a，原 QA 驱动与证据均保留。复建同摘要的 96×64、50 帧无声合成片并实际锁定、运行 FFprobe。6/6 通过。在 400 毫秒限时下，空 EOF、末行、重复空 EOF 的实际间隔分别为 657、657、641 毫秒，均报 UNAVAILABLE/timeout。1400 毫秒对照中空 EOF 等待 656 毫秒，正常返回 50 帧。无延迟基准及同会话重试均成功。六个受测进程均退出 0，管道已关闭，无读取线程或临时媒体残留。
2. 原 verify.py 不改，64×48 两帧合成片 9/9。两次启动后抛错均保留 UNAVAILABLE/tool，管道关闭后取消仍为 DENIED/cancelled，等待及解析收尾迟返仍报超时。重试及回收通过。
3. bounds110.py 用内存流及注入的时钟单独验证新版 _Output，11/11。首行间隔 119.999 秒通过，120 秒拒绝。中间行达到 120 秒并再读 100 行有效数据，过期标志保持。空 EOF 不能延后期限。持续有效进展下 21599.999 秒通过，21600 秒拒绝。此组仅验证判定逻辑，未实际等待六小时。

**同意本轮修订工具与进程代码重新进入正式集成。** 签署范围限表内版本和工具专项。仍需重新集成与独立 QA，不代签 BUG-110 关闭或预览性能达标。
