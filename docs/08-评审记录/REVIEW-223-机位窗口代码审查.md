# REVIEW-223 · 机位窗口代码审查

2026-12-21 · 独立非作者 storage_review · 基线 `338e137b2247d5a13026e33843841222c344bc06` · [TEST-222](../06-测试与验收/TEST-222-录像库机位历史窗口.md) · [TEST-222A](../06-测试与验收/TEST-222A-录像卡片只读机位查阅.md) · [交互准入](REVIEW-222-机位历史交互走查.md)

**初审退回 BUG-365、366，复审追加 BUG-367。修订后同意下列 17 份窗口、主机及配套测试代码进入集成。** 本次为独立代码走查、反例推演与开发日志复算，未启动程序、打开媒体或读取用户档案。最终源码实窗、长轴、原流程回归和独立验收另验。写入、回放、迁移、新包及发布不在签署范围内。

## 退回与复审

1. **BUG-365，页内越界误伤授权。** 两片列表已绑定序号 1，先以本页凭据、高序号 2000000000 打开行号 19，再以序号 2 打开行号 1。首条通过语法检查却无对应卡片，原实现撤销整页授权，第二条合法请求无法得到回复。独立静态推演后交由作者补负例，`tmpz_h6gqba` 留下 `unexpected open`。忙态组合又在 `tmpr7m8srmw` 复现 `blocked invalid open`。复审确认越界请求不会打开页面或撤销合法凭据，核对历史占用管道时，询问原有效行能收到忙提示，原请求排空后仍可用低序号进入。
2. **BUG-366，视图来源不受限制。** 初版允许在修订页重复切入修订，明细中也能绕过“返回修订”直接切换。开发反例 `tmpru5pocvy` 报 `unexpected events`。修订后仅允许在有摘要的两个顶层视图之间切换。相同视图、空历史、不支持、明细中直接切换均拒绝。测试还核对无效动作后的 4+1 个锚点翻页、第 3 页扫描返回及原父页整行内容。
3. **BUG-367，过期与越界需要区分。** 在另一窗推进版本后，本窗关闭仍在读取的核对历史。过期回复晚到时，[核对历史控制器](../../src/desktop/HistoryController.cs) 清空绑定页，而已关闭的页面忽略该回复，仍持有原授予。此时打开原合法卡片会和越界一样被静默丢弃，用户等到失联超时。作者在真实核对请求返回后替换为受控的过期回复，`tmp6tf0zv6j` 报 `late stale hint`。终版绑定时记录本页实际行数并检查共享序号。原行越界仍忽略，原合法行已无绑定则立即返回 stale，提示刷新，重查后可正常打开。此反例使用注入，仅验证控制器处理。
4. **终版复核。** `tmp2jr5bdmc` 的 passed.json SHA-256 为 `3990e251e3b4baf5fe01c0bb50ca1e5a8ff84849081d8796cf36375a7435e7e4`，12 项输入逐一对照当前源码相符。核对测试中的跨窗、旧凭据、旧序列、错误父页、重复动作、延迟投递前取消、刷新、退场，以及上述三项修复后的继续查阅。

## 逐层核对

- **A01、A02。** 主机按受信来源、窗口独有凭据、列表序号和相对行取回原绑定对象。页面不提交文件、录像指纹、任意版本、偏移或原始命令。页容量 4。子页从当前修订行进入，按父扫描集合或标定锚点校验。返回时按可见子页、同一浏览器所有者、父修订、来源及摘要重查父页，按有类型的字段还原整页，与原父页逐项对照，页面再核对行及焦点来源。返回不沿用旧结果。
- **A03。** 主机沿用[桌面读者](REVIEW-220-桌面机位通道代码审查.md)的严格限制，九种事件、七种视图重新编码。时间、刻度是十进制字符串。页面用 BigInt 先作差再换算，区分区间两端、末端和零起帧号。卡片只显示指纹首尾，机位回复不带完整指纹、档案标识、路径、矩阵、请求正文或写权限。单帧末尾时长、分段边界的剩余帧空间及待采用和关联的页内计数约束由 C# 验证，隔离页面用例只证明显示与交互。
- **A04、A05。** 待读期间独占管道，关闭先撤销可见页和授权，再取消工作任务，排空后才释放等待。投递先检查窗体存活、本次请求、档案、列表、指纹及 IsCurrent。机位沿用核心 120 秒、管道 130 秒保护，页面 135 秒失联时不将故障通道交给下一项。原 15 秒请求和 8 秒刷新边界保留。本片无记录、旧档不支持、权限、过期、忙和无法核验分别提示。断源查阅不代表可播放、可投影或可沿用标定。
- **A06。** 独立按钮复用列表检索。原核对和资料草稿由原对象持有，机位窗口不发保存、采用、导入或播放命令。原始扫描与调界、人工判定与撤销、历史关联分开显示。键盘可到达关闭、取消和返回，焦点回到原按钮。两项新增 C# 源文件均进入生产必需项、桌面测试及独立样片清单。

## 开发证据复核及边界

- **BUG-363。** `run-ToT5AP` 旧同毫秒夹具实际为 .297 和 .298。独立按整数复算，修订后起始 PTS 为 −9007199254740997，时基 3/10000 秒，PTS 0 与 1 相对起点均显示 2702159776422299 毫秒。两条仍展示各自原始值。`run-FWZCie`、`run-juxy0o` 均过六组，后者 result.json 摘要 `e39b0de8c56fab4eff65b328436fd874f09eec2360a91b878cd0629dc32a7cb3`，复核输入为当前页面三件及 ui.cjs。此路径使用隔离的消息桥。
- **BUG-364。** `tmpwzyi_thg` 到第 16 次回复时停在 third-child。修订用带回车字符的 keyDown 和 keyUp，检查目标上的受信回车与点击各一次、真实回复、返回焦点及可见区域。实窗基于非激活、屏幕外的 WebView2 和生产资源。按键由浏览器调试接口派发，未验证系统前台输入或实体键盘。
- `tmpznhale1m` 的 result.json 摘要 `a52f5a8a9081c842d344ed9cd3131b3422c6790fb8828b7c73d78011558acb49`。核对 8 份日志的摘要、退出码和末行。81 项输入与本签署时点相比仅 CameraController 和 ImportController 两份不同。首次、重开、跨版本、坏对象、旧档、空历史、关窗、断通道分别成功。后两项只在各自新建现场扣住真实查询的 running 回复并等待标准输入 EOF。核对两份 held 与两份 eof 标志，记录正常关窗 77 毫秒、处置本窗客户端后 CHANNEL 59 毫秒，随后新客户端能重开两片。此项只证明主动断开通道后的退场流程。测试脚本对照档案前后逐件摘要，允许首次隐私初始化，推进版本的场景只允许 B 片独立标注。评审未另读档案。
- 大轴脚本限定既有唯一合成轴，以文件固定、回执和前后摘要作检查。早期 `tmpgkywp4ze` 记录取消、冷读、子页和返回分别 93、15496、186、190 毫秒，使用初版控制器。修订前的实窗和大轴数据仅作开发记录，最终版集成及独立验收另列。

## 签署时点的源码

|相对路径|SHA-256|
|---|---|
|[build-support/production_inputs.py](../../build-support/production_inputs.py)|`50483c420462e24458a817da69c526a4a21f7387f483524da00e2a204443c612`|
|[src/desktop/CameraClient.cs](../../src/desktop/CameraClient.cs)|`a3786ca5489035dc7cff37947cb68832aca4baf747f7544db8b26818ff98ba3b`|
|[src/desktop/CameraController.cs](../../src/desktop/CameraController.cs)|`23c5c636016f3b2142432e09271db462465a2798c6fef23f096ff959ed3abe23`|
|[src/desktop/CameraNotice.cs](../../src/desktop/CameraNotice.cs)|`6820dc1bc703d59e27c822bf73868304ad42093968f7667513ae5cffb0ac0db8`|
|[src/desktop/ImportController.cs](../../src/desktop/ImportController.cs)|`1af8e4b26bdee9dcebd761514d7958b760573ff6b5ae5e04aafdef3a591ec277`|
|[src/desktop/StudioWindow.cs](../../src/desktop/StudioWindow.cs)|`0674397a2d4578fb7997e181e4d102d1fe8b6275d9e085024e5f395045cd9993`|
|[src/ui/app.css](../../src/ui/app.css)|`57ceb733c035de5ecc8723f7952fabe49c62478e8cf515beb0f3c0c68df8976c`|
|[src/ui/app.js](../../src/ui/app.js)|`d2aea53e98b60e5d4396fe8979029cf1ac5ca5626bb26ac28e06f348df15725a`|
|[src/ui/index.html](../../src/ui/index.html)|`fbb715a60e2b27e6229df6ca2c7d31084e8d618ea6211ec8117957986ef665ed`|
|[tests/camera_controller/check.py](../../tests/camera_controller/check.py)|`b591a7aafdef6800c9f6c5e2954e1a08ce86743b4470015573092688ad1411db`|
|[tests/camera_controller/ControllerTests.cs](../../tests/camera_controller/ControllerTests.cs)|`8f88d9bc3ca39c7c6bb869e6d008786cb77ad7410be32953287f9473af1571b6`|
|[tests/camera_controller/maximum.py](../../tests/camera_controller/maximum.py)|`eef9ca0ad0310cdee28a8bc3a993f830e7e756bf8996a7500466025862807893`|
|[tests/camera_window/ui.cjs](../../tests/camera_window/ui.cjs)|`9493da21fd0c4ec59f2bf586256b31a8dc7b9d35892cabbc2fa844dd2462f81c`|
|[tests/camera_window/window.py](../../tests/camera_window/window.py)|`314d64886bf94ce79e6f337887b01e01f6f7c8914d71af9fda69e0f696c30d09`|
|[tests/camera_window/WindowTests.cs](../../tests/camera_window/WindowTests.cs)|`4ed8aa828afe243cc1c78e8691ad794025bf57a75e7147a514f4cdf2168b07b0`|
|[tests/desktop/check.py](../../tests/desktop/check.py)|`a9806f79539115cf4a9809e0cf57efb85d6a2237f0cdd275091ccf1e03b88583`|
|[tests/sample_pipe/test_inputs.py](../../tests/sample_pipe/test_inputs.py)|`1c7998a0cac4a78a80da4b9ea3e99c66a949414d9a695a491c68b5ccc2181af4`|

独立代码评审签署 · storage_review · 2026-12-21
