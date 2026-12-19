# REVIEW-052 · M1 源帧定位复现工具独立验收

2026-12-19，独立 QA qa_017c。依据 [TEST-017B 的 c01–03](../06-测试与验收/TEST-017B-源帧定位.md)、[REVIEW-050](REVIEW-050-M1复现工具.md) 和 [BUG-092](../../management/BUGS.md) 核验。

**TASK-017C 的 c01、c02、c03 通过。BUG-092 复验通过，可关闭。** 本次限本机合成件的生成、核验与定位回归工具。仍需备齐 EXP-011 合成件和含指定媒体工具的构建。尚未换机实测。未接触原片，未运行客户端，未验收实片、4K 性能、整套 TEST-900、M1 或发布。

## 同版复跑

项目根使用固定 Python 3.12.14 x64，依次以 `python -I -B -X utf8 -W error` 执行下列脚本，均退出 0，零跳过。标准入口日志保存在本机 `.local/052/official-jgutlyr1`。

|脚本|通过数|unittest 秒数|
|---|---|---|
|tests/timeline/test_fixture.py|5/5|4.556|
|tests/timeline/test_config.py|4/4|0.266|
|tests/timeline/check.py|17/17|19.630|

标准复跑前后复核当前包 `d9aa2e767c4c` 的 34 份构建输入和 27 份文件。包清单 SHA-256 为 `945c2c23366151f2404f468910c51b6b793d4336aeeea080ec5f70ebd77e5392`。两项媒体工具与固定摘要相同。13 份测试及组件输入与集成记录逐项相符，其中五份复审文件与 050 相符。既有合成长片及集成新件 `fixture-tests-4tnumbxv/test_generate_and_reuse/TEST-900-p1t0srxk` 的媒体和清单摘要保持一致。

## c01 · 生成与复用

从空目录生成 `.local/media-tests/fixture-tests-gp639wjn/test_generate_and_reuse/TEST-900-2zd7r7b5`。视频 40,891,049 字节，SHA-256 为 `a658155bb8667ee4f4ffec20e0d86c882e692adfea4cf4613751e80bf44f9496`。清单 645 字节，SHA-256 为 `692c8b598376ac034ab27454927c734973a3c690076e95f0d975f2c837c85237`。复用时禁止再次编码，文件修改时间不变。

独立通过锁定句柄调用固定 FFprobe，读取全部流和逐帧 PTS、时长。唯一流为 H.264、192×108、yuv420p、时基 1/60000，48,600 帧从 0 到 48,647,599，每帧时长及相邻 PTS 之差均为 1001，总长 48,648,600 个时基单位。按顺序查找第一帧不早于边界的帧及其前帧，200、472、480、800、808 秒共 10 个 PTS 全部符合[合成长片记录](../06-测试与验收/TEST-900-长片夹具.md)与新清单。

## c02 · 错误拒绝与 BUG-092

标准用例覆盖非法包名、工具不匹配、异常清单、同长损坏视频、路径拒绝、缺帧、多帧、重复或倒序时间、错误字段类型等。另独立执行以下反例。

- 从签署基准复制五组记录。37 个序号逐一替换成浮点、字符串及布尔值或错位整数，共 111 例。每组另做 4 类字段替换、4 类字段删除和整组删除，共 45 例。再增加一组未知记录，合计 157/157 拒绝。含 `48600.0` 代替总帧数与 `False` 代替零序号。已核对 050 引用的修复前失败日志摘要。
- 在 `.local/052/damage-3qyezzc9` 两个隔离目录中，各放置排序靠前的损坏件及靠后的合格件。视频只翻转最后一字节的最低位，清单单独改帧数字符串。逐次调用 ensure 均拒绝，文件摘要及修改时间未变。分别仅在进程内将 long_fixture.BASE 切至故障目录，调用 check.run 均返回 1。各运行 8 个索引测试后，读图测试在类初始化处按预期失败。新报告均为 passed=false、reference_match=false、synthetic 为空，先前两份成功报告摘要不变。

两份故障注入记录位于 `.local/timeline`，保留为预期失败。视频的 `tmp7wk75fip/result.json` 摘要为 `3149991b700afafb978c983b8e129155fd15709fa219dc77b8f1bcc5d4f4b8a1`。清单的 `tmp_igddh2d/result.json` 摘要为 `7c0aeab9df1dbd6078b5a7546814feee62936fd858a6ebb55ceafadea2c303cc`。

## c03 · 定位回归

标准入口完成后，另起进程，仅将 long_fixture.BASE 指向本次 test_generate_and_reuse 目录，禁止生成并断言实际打开的是新件。第二轮 t01–08 同样为 17/17、零跳过，unittest 用时 19.778 秒。四轮成功报告均位于 `.local/timeline/<目录>/result.json`。表内秒数取报告 elapsed，包含收尾核验。

|轮次|目录|秒数|SHA-256|
|---|---|---|---|
|修复后开发|tmp96t5vpxq|19.815|`398ffd5873d2b0175f19b72c8a3fb9320cd7b6e3c33012e05dacd5c2b094404b`|
|集成|tmpjksi1s4d|19.786|`0c66c7ba9f02d8fb34cc6dc769a9161afa04cc9af5aec54f2629b67d561b1776`|
|独立标准入口|tmpdhy4j5j1|19.897|`e8b7fd83c0fc78ac4053a0ae06895074df4da723fe5ec7e751ad1b5b1e0bfa46`|
|独立指定本轮新件|tmpinsy8enm|20.045|`775d6ffc3b9e810e3a9fa6250dee2b33365014153ec41d122427c3be1cbdccbf`|

独立将各组来源、帧数、取图序号和 RGB 摘要按键排序序列化，逐轮与[签署基准](../06-测试与验收/M1-源帧定位集成.json)比对。普通、变帧率、HEVC 各 3 点，长片 12 点，开放 GOP 16 点，共 37 点、5 组完全一致。基准 SHA-256 为 `0c845b14abd6d93477a0be68267df828bb086b6f127e03a39b7a2739d5bf9590`。耗时数据单独记录。复验后未观察到遗留 FFmpeg、FFprobe 进程。
