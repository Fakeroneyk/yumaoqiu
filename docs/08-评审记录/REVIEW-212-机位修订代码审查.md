# REVIEW-212 · 机位修订代码审查

2026-12-20 · 非作者独立评审 storage_review · [TEST-212](../06-测试与验收/TEST-212-机位与场地修订.md) · [c01–09](../06-测试与验收/TEST-109B3e-机位变化与校准区间.md#d11c-版本与恢复的首批用例) · [设计](../03-技术设计/机位变化与校准区间.md)

**初审退回三项，修订后通过确定性组件和隔离集成入口的代码复审。** 相对 `998d3bc2` 审查下列 13 份源码，独立运行纯内存正反例，未访问媒体或用户档案，未运行档案集成。可进入独立 QA。本结论不涵盖实际写入新档案格式、命令、跨进程并发、断电恢复、迁移或界面。

## 三项退回与复测

1. **BUG-341**　在六帧轴补入事件 main，范围 [1,3)，切点 2。撤销后以同名在 [3,5) 提交切点 4，原实现允许人工补点或扫描复用该号，错误版本还能重放。修订后按首次成功记录保留事件范围，撤销只改生效意见。复核直接操作与重开两条路径，人工、普通、精扫三种来源共六次错域全部拒绝。各分支改回原范围均可继续提交。
2. **BUG-342**　扫描仅覆盖 [0,2) 和 [4,6)，各有遮挡和运动。原实现能把首项整体移入后段，随后可确认原遮挡区、标定并取得投影。修订要求与原始风险有正长交集且新域完全已扫。跨孔直接移动、先标误报再换域均被拒，缩至 [1,2) 后可重放。遍历六帧全部 64 种扫描覆盖及 21 个非空区间，用逐帧包含关系校验未扫描区间二分查询，1,344 次一致。
3. **BUG-343**　帧 3 切镜时，先确认并标定前段，再确认后段。原实现清空前段标定。修订将确认稳定记录为同机位下的新修订，逐项检查原标定。独立枚举五个切点、先左后右和先右后左，10 种追加均更新历史头且保留未变段，60 次投影只在原段允许。另给相邻两段补入跨缝稳定凭据，两段合并后原两份标定都失效。

## 其余独立核查

- 双侧各选场后分别查全部 21 种区间和 6 个帧，合计 42 次区间、12 次投影，只在各自连续有效域内允许。新扫描待确认时两份标定均拒用，预览未改变已采用视图。复核程序比较重放后的请求字节、视图与原值。
- 模拟提交中第二次授权检查变为只读、断源、错误旋转、过期档案修订或错误历史头，均未写入操作或更改视图。前五个取消位置分别中断。另在第二次授权回调时发出取消，查无回执，之后同名事件可首次绑定其他范围。已有有效来源的只读查询可投影，写入拒绝。
- 用 d10 内存 History 补查真实字段。旧记录答案改变或缺少读取器时重放失败。跨切点的完整样片即使不指定场地也不能关联。切点之后起始的同一旧记录可分别关联到不同历史状态，各留原场地号。撤销不复活旧场地。检查分页、恢复和尾帧用例，读出时核对原回答来源，不写回空关联。
- 规范请求绑定档案、源轴、解码锚点、显示方向、操作号、前序历史及基准修订。重放需要外部可信历史头。调用方仍须固定全程同一 d10 快照、验证 Access 的实时性及来源、分配全局操作与修订并持有写锁。内存中的查证和预览不授予媒体访问或重算权限。

## 开发证据及适用范围

开发 dev03.log 31 项通过后仍有上述问题。新增 red-review01.log 六项中五项复现失败，修订后 dev04.log 37/37 通过。三份复核日志均位于 `.local/212-work`。

- red-review01.log　`ef8c9beee8e8a98d47d9db2673bbcb46507b39766a05f152489e5c52abb8b826`
- dev04.log　`13c83c1516ac57d81b8886febf2d55f629e7d1abb679f5161e6c76611ca1e21c`
- archive-dev02.log　`82d5314e3daccc2389eaca8f440e467f74958c403e1a73765d76c70c8b3a65db`

静态走查 archive_check.py。入口仅引用固定合成样本，在 .local 独立临时工作目录创建 d10 测试档案，检查并发只读拒写、已有回执及重开。机位记录另写在测试档案外并逐件读回，比较档案文件摘要时排除了 writer.lock。开发日志 tmpjse9qfjq 记录 41 帧、档案修订 4、档案对象 15、旧核对 3、关联 3、机位事件 11，重开成功，旧映射未恢复。此处采信范围限于入口实现与开发记录，等待独立执行核实。

## 复审源码摘要

|文件|SHA-256|
|---|---|
|[__init__.py](../../components/rl_camera_history/__init__.py)|`e48dce8ab0844083cc31fd45d0d815c6878b5ec10dd41db1f022f33872662fb3`|
|[changes.py](../../components/rl_camera_history/changes.py)|`172cdf96b2a394086dabc2a3a99093622ae6172b9deaceea32cc50b3f2cca333`|
|[codec.py](../../components/rl_camera_history/codec.py)|`a68684f0b5a2873bd89cb976e9a35ab38d59d34370e2ce4c5b0b2ecbf92f1e4f`|
|[journal.py](../../components/rl_camera_history/journal.py)|`81bc720ca35edee5c0b97f2515a4b89a4dea43c2f3a4d280d289d6c4002b1f03`|
|[legacy.py](../../components/rl_camera_history/legacy.py)|`3cd851895d6cecc6ff7d04712fa15550724a09ddeff6527471b93a9a03b1fc30`|
|[review.py](../../components/rl_camera_history/review.py)|`759dfa7b2089ee5afc83c59372cfbc9bc9d68ac46c6af5cee208fea338189293`|
|[archive_check.py](../../tests/camera_history/archive_check.py)|`e635f78d0e063b653f1655ed9769702df347ea311d735a5d5eee5a2fa9936893`|
|[test_codec.py](../../tests/camera_history/test_codec.py)|`b59452d56de0d749fbe8a864318b2b531750eb047ed8b99c8b8174d6f9566489`|
|[test_journal.py](../../tests/camera_history/test_journal.py)|`bcaeb08d48faf1a17330140ff8b0cd26ae20b3fe8b48aff78dc5c26cff86c142`|
|[test_legacy.py](../../tests/camera_history/test_legacy.py)|`2a544e77f7922fa676380ccd1f432084486633546743fb052abb2fb760925f6e`|
|[test_links.py](../../tests/camera_history/test_links.py)|`d834ed1656ceba87b71ddc7f00d314c5683c272adf612766708a8461d8bb6120`|
|[test_replay.py](../../tests/camera_history/test_replay.py)|`f1021c4f260056ff1cb56321b2143fc5b30e24a7e15070a1ead922afb9013890`|
|[test_review.py](../../tests/camera_history/test_review.py)|`4ac570f95e5f64f901acfc3544fa6677d54bb56583c7bd6e861586a2212c87fd`|
