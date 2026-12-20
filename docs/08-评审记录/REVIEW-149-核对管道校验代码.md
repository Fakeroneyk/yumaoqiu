# REVIEW-149 · 核对管道校验代码

2026-12-20 · 独立代码评审 review149 · [d10a 技术约定](../03-技术设计/主视频时长与拍摄检查.md) · [执行用例](../06-测试与验收/TEST-109B3-主视频时长与拍摄检查.md)

**修订后通过 d10a 管道测试与构建输入代码复审。** BUG-221 与 BUG-225 在校验代码范围复核通过。评审人未参与实现。独立执行了离线反例、清单对照与已有合成档案的 JSON 复算，未启动构建、应用、媒体工具或整包测试，未读取录像。第 27 包的实际管道运行由开发方完成。整包回归、独立功能验收、桌面交互和实片另验。

## 缺陷复现与复核

### BUG-221 · 必需输入与隔离清单

- [生产清单](../../build-support/production_inputs.py)把 `src/core/rl_quality.py` 列为必需。开发记录 `.local/147/inputs-01.log` 中，隔离清单漏列新模块，三个测试里一个在生成初始快照时报 `Incomplete sample pipeline`。补齐后 `inputs-02.log` 三项通过。
- 我用独立列举的 24 个文件在 `.local/149-review/` 生成一字节样本。缺少新模块时，构建清单和测试清单都拒绝。补齐后两份结果一致。按文件逐个改写，24 次均只改变对应项。再逐个移出，24 次均被两份清单拒绝。还原后回到初始摘要。
- [统一测试](../../tools/test_m0.py)的 62 个生产输入与构建快照一致，另列 123 项检查脚本与依赖。只取检查声明展开，常规 56 组、桌面 70 组，名称各自唯一。两种模式都执行 `sample-inputs`、`quality-session` 与 `quality-wire --packaged`，档案测试由 `catalog-core` 发现。组数表示登记情况。记录 `inputs_final.json` 的 SHA-256 为 `91ae804b0420d2f791cef0f4049971f87dc5dc6c8775f744caf1149cc1809f38`。

### BUG-225 · 重复字段与异常编码

- 初审退回。旧版 [Pipe.call](../../tests/imports/roundtrip.py) 直接让 JSON 解析器接收字节串，后一个同名字段可盖掉前一个。[Client.exchange](../../tests/sample_pipe/wire.py) 已查重复字段，但两条路径都可能接受带 BOM 的 UTF-8 或其他编码。未发现生产核心发出这种回复的实例。
- 独立用内存字节流代替进程管道，保留原校验函数。逐项检查保存、查到、未查到、档案状态、历史和过期拒绝。6 个合法对照通过。94 个反例中旧版误收 30 个。前四条路径各误收重复 ok、id 和 result 内字段，共 12 个。六条路径各误收带 BOM 的 UTF-8、含完整换行的 UTF-16BE 和 UTF-32BE，共 18 个。另测错编号、真假值冒充整数、浮点修订、字段增减、错版、错误码与提示不符、重试标志、超长和缺行尾。
- 开发记录 `unique-01.log` 中五个子例未拒绝。最初的 UTF-16LE 末尾另接单字节换行，旧解析器也会因长度不符拒绝。最终 [回归用例](../../tests/sample_pipe/test_inputs.py) 对整行连同换行编码，覆盖 UTF-16BE、UTF-32BE、UTF-8 BOM、两处重名、浮点及 NaN。`unique-03.log` 四项通过，SHA-256 为 `e58ec8ee4bc68c41b4206d93aafc01c2f1c1f6c7a46bfc6510bc228e10c4eb43`。
- 修订后两条路径共用 `decode_reply`，先按严格 UTF-8 解码，再逐对象拒绝重名，拒绝浮点与特殊数值。相同离线探针复跑，**正常 6/6，异常 94/94 均按预期处理**。本地证据在 `.local/149-review/`，`encoding_before.json` 摘要 `18e9404a55fa870ea694ff48925861e538d7dbb7542ba86318b16915ab8a2dba`，`encoding_final.json` 摘要 `6e3f48d0cbce823f27d1b83f306ec5d83af0ef60cb438243e833dee7b1828ab6`。

## 开发运行与独立复算

第 27 包 `e245374c62d6`，清单 SHA-256 为 `d4aef06a78d194a68fef42facc8c9e953c3963047eb9547a499d8e1dfe1eb2eb`。核对包选择、核心文件摘要、清单内编译器和 Python 动态库摘要、62 项生产输入，及两份报告各 37 项输入。两份均使用 Python 3.12.14，解释器摘要相符。报告来自 `.local/147-wire/`。

|运行|result.json 的 SHA-256|耗时|
|---|---|---|
|源码 `wire-213ho0ip`|`cfe8ee7300ff071bcb0c15d7a6ebc618a1fd3023ae7a8d7fbab4c94e432b6167`|16.781 秒|
|包版 `wire-lgr0k9ad`|`d7a1f9c349e450b8f27c385983c1dfd12817509551300c7329b32fe6fc1572ba`|17.734 秒|

1. [管道驱动](../../tests/sample_pipe/quality_wire.py) 用隔离引用导入一段合成变帧率录像。[生成参数](../../tests/inspection/media_cases.py) 的主流是 1，首帧及后两帧原始刻度为 9000、30000、608399。扣除首帧再乘 2，得到样片刻度 0、42000、1198798。区间为 [0, 600000)，另用 599999 作为相邻终点。每份报告记录 8 次就绪，其中一次未读媒体。7 次读取的输出摘要一致，含一次只查后两帧。本次小样每次只需一块。
2. 两份各有 7 组检查。逐项对照 29 次拒绝，含归档不可用 2、忙 2、冲突 2、拒绝 11、无效 8、失联 1、过期 3。错误回复核对请求编号、错误码、提示、可重试标记与字段集合。11 次历史查询与 18 次查证或保存的结果顺序一致。重开后旧请求仍返回原修订，查无记录返回当前修订 4。
3. 各自独立复算清单、5 份提交的父摘要与状态摘要、5 份回执及 3 个核对对象的规范内容和请求摘要。修订 2 回执和补发前保留的副本相同。修订 3 明确撤回场地判断，脚部改为需调整，抖动沿用修订 2。失联后修订 4 由修订 2 恢复，前版仍指向 3，来源保留，未记作新观察。机位和球场版本均为空。
4. 早期 `wire-xf78bg3t`、`wire-3r681x9s` 和第 26 包 `wire-3p3gyxjd` 使用旧输入，单列对照。`.local/149-review/prior.json` 摘要 `0730d692bad9f72a195d71194fd31f78bc52b3ed8e716dae1ff1ff9b71ce993f`，最终两份复算 `final.json` 摘要 `3bbdc2f0ed133e1894cee3b47efa38234f5c3275ea79ff243d01d506009d9b7e`。

## 签署文件

|文件|SHA-256|
|---|---|
|`build-support/production_inputs.py`|`d50dfe6df26ff969f0ca183f4a8cf3c4a9c10a52d5c170106301d0761eab2568`|
|`tools/test_m0.py`|`31dc9c3feaff804bf4ac4d8c93d5f2ead993dca250b0c28141bef5092b3369ca`|
|`tests/sample_pipe/test_inputs.py`|`6ed8797acf7e5a6377a4f548fdc57527b46ecbe11d9486fab914987a77e2e74d`|
|`tests/imports/roundtrip.py`|`a026a0d28e84bb421b84de133c61dba9bfc0e26bb8f0b7a53dfa1c0aca861be7`|
|`tests/sample_pipe/wire.py`|`df91d2a464c4389f05af59c6ee3a5a7b46a67a5430c8ab42b17c454917dcd3eb`|
|`tests/sample_pipe/quality_wire.py`|`a1948fcd9548aeaac73b81e4ae48f0849e043b1c0d0c5fd3e574a6c1f891134c`|

本评审只覆盖校验逻辑和构建接入。开发报告记录的是断言后的摘要与预期版本，未保留原始逐行管道流。离线复算使用现存 JSON 和独立推导出的预期值。超时、并发写入时序、崩溃点、真实观察及用户操作需按各自用例另验。
