# REVIEW-065 · M1 受控预览代码复审

## 首轮结论 · 驳回

2026-12-19，独立审查人 review_065。按[技术方案](../03-技术设计/受控预览.md)、[h01–h07](../06-测试与验收/TEST-017H-受控预览.md) 与 [EXP-014](../07-算法实验/EXP-014.md) 审查。受控窗口内部的探测线程启动失败会向调用方暴露未转换异常，建议 P2，暂不进入正式集成。进程写入与释放另有 065A 专审。

### 需修订的异常边界

1. [媒体运行器](../../src/core/rl_media.py) 第 161 行在启动已锁定的程序后调用 worker.start()。操作系统无法新建线程时，Python 可抛出 RuntimeError。运行器的 finally 负责终止和等待进程，但没有把这一异常映射到媒体错误。首轮 [open_preview](../../components/rl_clip/preview.py) 第 185–189 行也未处理此异常。现有 test_h06_tool_failure_and_worker_start 测了 writer 单独编码，未从公用入口覆盖探测阶段。
2. 在项目根执行 `python -I -B -X utf8 -W error .local/065/workers.py`。脚本摘要 3b17186ee8cee02db3dc115308bff0560507c7ed667825404a41b34f7fc3aa3d。真实合成 60 fps H.264 与 44.1 kHz AAC，固定音频为流 0、视频为流 1。对源首两帧请求分别在第 1、2、8 个 Thread.start 注入 RuntimeError，实际子进程分别为 1、1、4 个。3/3 次原异常穿透，均没有 code 和 hint。应返回 IngestError 的 UNAVAILABLE/tool，不能交付部分结果或泄露内部错误。
3. 三次均未交付，源指纹一致，已启动进程和工作线程全部退出。随即在同一源句柄上重试成功，声音有效 1470 个样本。首轮结果 .local/065/tmpebzxeccz/result.json 摘要 701a8ae4896b694950b82f16f74b36dfc4c460f55a04f15e120cd6f8a787cbfe。此处仅注入线程创建失败，未制造机器资源耗尽。
4. 建议限制修订在交付前的内部调用，并从组件公用入口增加探测、复核线程失败时的固定错误码与回收测试。进入上下文之后，调用方自行抛出的 RuntimeError 必须原样保留。另需重复声画对照，核实故障后仍能立即重开。

## 选帧和音轨复核

- 首轮 _interval 通过实际时间表取得第一帧、最后一帧及右端点。_arguments 固定源流、编码前时间记录和末帧长度。_profile、PreviewMap、sound.verify 与最终两次内容复核使用同一受保护的输入、输出。音频选择按实测流号，要求 AAC-LC 有可解释的首包跳过标记和逐包、逐帧起点、长度、声道一致。声音与画面有效区间分开核实，短音轨不会截短画面。相同长度的内容替换无法单靠时间表识别，当前边界依赖同一转码事务。
- 独立运行 `python -I -B -X utf8 -W error .local/065/windows.py`。脚本摘要 6e488af74353e5d40508fa629f2518c81204d9089f77c59d3bb430ac6565ccab。自行生成 96×64、允许 B 帧的 H.264 与音频在前的 AAC。按已知帧率和采样率独立计算预期，不从组件的裁切结果反推。
- 60 fps 和 44.1 kHz 测首帧、第二帧、中段 19 帧及末帧。有效声音分别为 735、735、13965、735 个样本。24 fps 和 48 kHz 配 2001 个有效样本，复核三个恰好 8 秒的窗口和一个单帧。首窗 2001 个样本，第二帧单独成窗只剩 1 个，两个后移窗口均为 0 个。八个正例共 599 帧，双向定位、时间点反查和时长全部相符。193 帧超过 8 秒及显式 BT.2020 与 PQ 两个反例均收到 INVALID/format。总计 10/10，零临时件残留。结果 .local/065/tmpvqjj_iq0/result.json 摘要 dc1456d42bfeeac4733c1863ea3c0f3b4cb065ddae48c381afa3875c8afe96ee。

## 首轮输入和证据

第七包 3899847a1add，清单 247cd7de11a5004fb7043009f14df342c8d1515cbf9704e36ed3d50595d4fde7。两项定向复核均在运行前后核对包与 4 份组件、3 份测试，完整摘要见结果文件 inputs。入口首版 SHA-256 为 24f1ccfd446231fcf8829183b5312271ca2a7d4f526bd9a288c030850968c647，sound.py 为 10657b08f0ee40d2c41b970ad1948a2597cd14f4671effbde1634bedb54b117b。

已复算下列开发报告及所列输入的摘要，三组均零跳过。表内结果只用于代码审查。

|本机 .local 下目录|输入文件数|开发测试|result.json SHA-256|
|---|---:|---:|---|
|017h-writer/tmp_5vi58dd|19|12/12|eef4b3e67596ebf3abdccf6ed1f017292b8d0050673f58177ae10503f9f56ecc|
|017h-sound/tmp_dasil8m|20|6/6|01ff23ac8bd041220243db7fee5f1408fe3153e10b9055db768e9e339fc80c87|
|clip-tests/tmp334jzuce|29|7/7|ad744e14955ca83c8fc63d8b1959b8ac5ac70fa63e5ba41ef7a35c3ae0fd11d8|

范围限本机合成数据和固定媒体工具。未运行整包、客户端、原片、跨环境性能或正式独立验收。

## BUG-099 修订复审 · 通过

2026-12-19，独立审查人 review_065。保留以上驳回与首轮原始证据。比对 [BUG-099 开发证据](../06-测试与验收/BUG-099-修复复测.json)、.local/017h/bug099-before 的七份原样输入与当前文件，七份中仅以下两项变动。

- [preview.py](../../components/rl_clip/preview.py) SHA-256 为 57188cecd952af03909b0e67a8eb8d4446dbfc36688c7abdd23001fece6adf60。仅包围交付前的 _make 调用，RuntimeError 转换成 UNAVAILABLE/tool，不改变媒体异常和消费方 with 块抛出的原始错误。此前的实际进程回收顺序保留。错误码表示交付前的内部运行失败，不能靠它进一步区分所有 RuntimeError 的具体来源。
- [test_clip.py](../../tests/clip/test_clip.py) SHA-256 为 eacad2a43170cf48ea3a943a3eafb468bec2a431208a425999979fe647e935b0。新增真实源探测与转码后复查各两次启动失败，同时检查资源回收、重开、消费方原异常对象。核对六份开发驱动和日志，四处旧版错误在修复后通过。开发三份新报告与 19、20、29 项输入的摘要相符，12+6+8 项无跳过。十二个窗口的结果与首轮逐项相同。

原脚本不改，按上文两条命令独立复跑。第七包与清单不变，使用新的隔离目录。

|原脚本|结果目录，相对 .local/065|result.json SHA-256|
|---|---|---|
|workers.py|tmpcskj_9ni|c1c7876beec07ddf5b9cb08857cb8cbb242296e66fb0d5bc25e18aa68dd30080|
|windows.py|tmpw8llyiip|14439a879b8eb84fd6c4afba7046c40461388f30f10501e5fadc39cf2000d663|

三个注入点均改为 IngestError 的 UNAVAILABLE/tool。六次子进程启动均有退出，未留工作线程。源文件未变，重试输出的内容指纹和 1470 个有效样本与首轮一致。十组声画对照逐项与首轮一致，八个正例共 599 帧，两项按预期拒绝。两组均无临时媒体残留。

**同意当前版本进入正式集成。** 结合 [065A 的进程复审](REVIEW-065A-M1受控预览进程代码.md)，本次 P2 的代码修订已通过复核。BUG-099 关闭及组件验收仍待正式集成和独立 QA。范围不延伸至其它模块直接调用公共运行器、桌面客户端或实片。
