# REVIEW-104 · 无声跳转独立代码审查

2026-12-20，独立评审人 review104。范围为 [017L 技术方案](../03-技术设计/预览准备开销.md) l06f 的 320×180 无声对照和 [TEST-017L](../06-测试与验收/TEST-017L-预览准备开销.md) f1 至 f4。仅核对源代码、开发日志、合成件的计划与摘要，执行纯内存测试。未访问原片、读取合成媒体、启动编解码器或浏览器。未签署正式集成、独立 QA、4K 性能或客户端。

## 首次审查

**退回 BUG-149，等待复审。** [seek.anchored](../../experiments/exp022/seek.py) 进入后立即建立 120 秒总时限，所有编码尝试共用该期限，输出复核后还会再检查。实际运行已有守卫。[comparison._attempts](../../experiments/exp022/comparison.py) 仅检查单次顺序和是否位于行的就绪时间内。即使首个尝试开始至最后一个尝试结束已用满 120 秒，回读仍会通过，无法发现超时或各次分别重置时限的异常记录。初稿 comparison.py 为 fe31e38c9e1978df90e64f5a99a8a8f1351b53551b7feaea08568f0cbd0a7e1a，test_comparison.py 为 ec0c5997a45e749b20914bc52518e2654fdc54b6c75482cec08a6a57353e473c。

### 反例复现

Python 3.12.14，参数 `-I -B -X utf8 -W error`。在工程根将工作目录加入 sys.path。只对内存深拷贝调用 [series._verify](../../experiments/exp022/series.py)，输入为 .local/exp015/tmp37sc3jhh/closed.json 的 rows、tmpkj3pbyxf/plan.json 以及 run.EXPECTED 的 closed 条目。

1. 取 rows[3]，窗口从第 1291 帧起，原锚点 1290。设总时长 d 为 119999999900、120000000000、120000000100 或 121000000000 纳秒。算出 d 减去原尝试耗时的差值，将本次 end_ns、行的 ready、checked、closed 及后面所有行和尝试的时刻都增加此差值。保留本次 start_ns、started 和所有先前时刻。
2. 分别测试仅一次尝试和合法重试一次。重试时将首尝试结束设为开始后 60 秒，记录 INVALID、缺失 2 帧和源序号 1293 至 1410 完整后缀的 SHA-256。逐行编号和相对时钟从零开始。第二次在前次结束 100 纳秒后开始，改用锚点 1260、21021000 微秒及相应的 -ss 参数，保留步骤 1 的最终结束时间。
3. 8 份均获通过，报告 6 对 601 帧，重试分别为 0 和 1。两份低于上限的对照应通过，等于或超限的 6 份均误收。要求核对 `最后一次 end_ns − 第一次 start_ns < writer._TIMEOUT × 10⁹`，计入重试之间的间隔。此条件为必要条件。额外 RGB 验图和清理发生在交付后，不应计入编码时限。

## 开发记录独立复算

- 首次发现 tmpj3f892sp/identities.json 为 9b42e6f2eb6ea0b9ae3a7a9e81da33fa0645430426fda751b57632b17a537e99。重新制源对照 tmp37sc3jhh/result.json 为 47e16bbb1b3baf63763654040f1236cb1d4dbbea8583fb8475ad9551f0554678。两次启动分别 129 和 130 份输入与审查时现场一致，差异仅为后者加入 run.py。四类发现和重建目录分别独立，八份计划剔除编码、探测耗时后均与运行入口逐项绑定的摘要相符。
- 独立按 60000 时间基每帧 1001 刻、offset 起点 75000、variable 每四帧第二帧另延迟 250 刻计算 1440 帧时钟与末端，按 30、90、240 和 30 帧重算四种关键帧序列。逐窗核实源身份、首末位置、trim 参数、封装长度、显示帧时间、统计原文、编码文件大小与摘要、RGB 摘要、尝试和释放。48 行共 4808 条编码时刻，顺读和实验每对 2 份输出完全一致，共 24 对 2404 帧。20 对使用非零跳转，4 对首窗为顺读对照，无实际重试。最长单次实验尝试 100406600 纳秒。按 closed、open、offset、variable 顺序复核，所有时刻先后关系符合要求。
- 首稿内存测试 10、11、6、2 项全过，零跳过。145 的不明 INVALID、非零退出、空输出、诊断杂字和尾部截断均不重试。只允许明确的非空完整后缀在确认清理后重试。146 的整对跨源替换、改写一侧画面和错位均拒绝。147 最终配置变化时没有成功记录。另核对有效重试与错误后缀摘要，前者准入、后者拒绝。
- 回读只能比较记录内的两臂及其与固定输入的一致性，不能从摘要单独恢复实际画面。两臂同时改写同一组 RGB 列表或增加无效的行级 error 字段，内层 verify 不独立识别。原始记录的完整性依赖发布时锁定、整份回读、固定摘要及独立复跑。后续复核应同时检查总清单和各组原文摘要，错误状态以尝试和系列终态为准。

## BUG-149 修订复审 · 2026-12-20

**通过下列 11 份文件的 f1 至 f4 代码复审，可进入正式集成和独立 QA。** 仅限 320×180 无声合成片的正确性实验。BUG-145 至 147 和 149 仍须在对应范围独立验收。f5 及 BUG-101 的 4K 首开性能另测。

- 已核 .local/exp022/before149 中的两个原稿摘要与首审相符。开发首次重试构造用了 1230 锚点，合法对照亦失败，未用该结果作判据。改为 1260 后，reproduced.log 为 38e92a04813d6a78379ce904ba4910298c1fc58efb3928ac1a6ed350ccdf0a5f，记录六个应拒未拒的样本。修订仅涉及 comparison.py 和 test_comparison.py。前者在有序、非空且每次完整核对后，直接按首尝试开始至末尝试结束，与写入器的同一总时限严格比较，包含重试间隔。
- 以 Python 3.12.14 和首审相同参数独立执行 10 项制源规格、11 项锚点和回退、7 项回读、2 项发布内存测试，30/30，零跳过。另将首审实际记录的八份内存变体原样送入修订校验器。两份低于时限 100 纳秒的记录均通过，恰到期、超出 100 纳秒、超出 1 秒的单次和重试记录均以 attempt deadline 拒绝。分别仅延后验图或清理的结束记录并顺延后续时刻，原批和新批共四份对照均未触发该编码期限。这只验证时限的计算范围。
- 再核 .local/exp015/tmp_wy7ft_5，start.json 为 21c8070cdfec189733c88fd69a09c0844c6daeca6cd0dea25b6786c520725432，result.json 为 54e743a49aab9e66f7fa3f7c568de5a0b92e1173835a7639a6ddb1e04e1599cd。130 份输入摘要均与现场一致。用标准库独立复算四组新计划、关键帧、绝对时间和统计行，核对各组记录及输出摘要。24 对窗口共 2404 帧，48 份输出合计 4808 行编码时刻。20 次非零跳转、4 次首窗顺读，最长一次实验尝试 98,257,000 纳秒，零重试。对照首审批次，四份来源在新目录重建，同窗两臂的内容摘要、时间、字节、RGB 逐帧摘要与尝试参数均未改变。此次未调用媒体工具或重新解码。

|复审文件|SHA-256|
|---|---|
|[comparison.py](../../experiments/exp022/comparison.py)|e6ce3a9c786f49d86b8ef3018b43633fae3d2f88fb44c83b9ae0d4d164e90e64|
|[discover.py](../../experiments/exp022/discover.py)|ef3fdd49583d3a99c6d8e80717c7289817740518fb045e7604d9f2011c7c87dc|
|[encode.py](../../experiments/exp022/encode.py)|f5f117e5ee095ba2dec3d60cc6ea3450fb8bd3f359e6bf14b76337a978a84a54|
|[run.py](../../experiments/exp022/run.py)|4497ae7f9d2ed5c89dbad5bbc3cf7100eb18b94e8e6d6f180f5827f6428ce6d3|
|[seek.py](../../experiments/exp022/seek.py)|f3c1a967b93ad15847633fc6543b8be19f50f9a4fc9e43d8a73d4b33552c7c10|
|[series.py](../../experiments/exp022/series.py)|e51a403420b03e24c2af239e72a5d11ff6861f614e9e5057d676d89282d6fa6c|
|[source.py](../../experiments/exp022/source.py)|4893a725858b2fe03e820f01eed67a0b1d6b73e0f3e5f1430b1da778ea8a7a17|
|[test_comparison.py](../../experiments/exp022/test_comparison.py)|09c4c0379981e69b37ec52789b9db438ecc400dc065e06399ac278d3ed40af4d|
|[test_publication.py](../../experiments/exp022/test_publication.py)|347b461b4c0b23328da5d17bd06b4bfb46c80a636ed7cd5a1a86c90c944eadeb|
|[test_seek.py](../../experiments/exp022/test_seek.py)|9e6a0e268c0b966595a7f65fa59da875cbde65de404e1a743b0f52d684793434|
|[test_source.py](../../experiments/exp022/test_source.py)|0cee015b385daace4490dc34ff8f2b3ed5c4866d141e100ec96e5be8c2deb53a|
