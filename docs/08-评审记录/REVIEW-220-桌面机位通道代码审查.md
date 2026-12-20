# REVIEW-220 · 桌面机位通道代码审查

2026-12-21 · 非作者独立评审 storage_review · [TEST-220](../06-测试与验收/TEST-220-桌面机位只读通道.md) · [TEST-220A](../06-测试与验收/TEST-220A-机位通道与重复翻页.md)

**初审退回 BUG-355、356。修订后同意桌面只读通道和小历史复用进入集成与独立 QA。** 基线 `4fd84a542e27a25b955e7a3b351f9c3f9e1e04bb`。本次仅签下列 20 份代码，未验窗口呈现、写授权、旧档迁移、新包或发布。未接触用户媒体、历史档案、保存的长轴或旧程序。

## 独立反例及复验

在 `.local/220-review` 中另写 C# 5 读者，和实际协议、页模型、管道代码共同编译。向 `DesktopProtocol.ReadCamera` 输入独立生成的 ASCII 行，连续页调用 `CheckRelated`。未运行媒体或服务。每批保留 ReadWire.cs、input.txt 与 out.log。

1. **BUG-355。** 初版 `tmpuw_9qx1r` 接受了父范围 [1,5) 内重复的 2、2 两个锚点，同页及分两页均误收。2、7 同页拒绝，拆页时误收。父扫描 NORMAL，先 NORMAL 后 FINE 也被接纳。开发 `vectors-before.log` 第 307 项复现同页重复。复审确认明细必须从所属事件首子页开始，后页继承范围、等级并核对归属、总数及位置。单页及相邻页锚点按 PTS 去重，非相邻页的全历史唯一性仍由 Python 的 [完整重放](../../components/rl_camera_history/review.py) 保证。合法锚点允许按原次序降时呈现。开发 `pipe-dev04` 合成子页漏填可用状态，补齐后复测。
2. **BUG-356。** `tmpc7plvzsx` 确认前项修复，同时复现两处边界误收。12 帧起点为 0，序号 1 的帧已达有符号上限，仍宣称后面有 10 帧。另一例最后一段只有一帧，时长却是 2 的 63 次方。开发 `bounds-before.log` 第 286、288 项留红。终版在每段起点和非空终点按序号核对剩余可用帧位置，边界落在最后一帧时限制终帧时长。
3. **终版独立复验。** `tmpc482wx5o` 的 30 次解码和关系核对中，21 次预期通过，9 次预期拒绝。另保留锚点 4、1、同内容不同位置的两条风险、末端为两倍有符号上限且末帧时长恰为上限的正例。out.log SHA-256 为 `9b5ffb78e525d71f7656d4091d83f8e4ba0083bff1ca6647f7f4a5d5685ce851`。
4. **缓存与重入。** 以内存模型、193 字节假轴、每块 9 字节及替代文件读取器复验。末提交、持有者、来源范围、轴引用、分支头任改一项均走重新加载。同长异内容拒绝。取消探测第 1、2、22、23 次分别中止，读取器均关闭。路径对象、字节载荷及超限文本不进入缓存。用真实 `Archive.camera_page` 替代磁盘重放及末端探测，回调中嵌套新查询，内层可返回空历史，外层拒绝，关闭后持有者和缓存均清空。对应 BUG-353。此项未模拟文件锁。

## 所有权、协议与范围

- 机位请求仅允许查阅、按操作轮询和取消。首答、等待、历史、错误及取消分别验证。查询固定档案、全局修订、指纹、视图、父事件及页界。解码继续使用有界 ASCII 行、字段去重、整数与枚举白名单，拒绝额外字段。七个视图和九类事件各有固定结构。历史不可用分为空历史与不支持两类。
- 核心连接从发起到退出共用忙标记，读写移至工作线程。切换时旧页立即失效，后继等待旧操作退出。非取消异常使不确定的连接退场，超时保护关闭作业。调用窗口仍须在显示前复核 `IsCurrent`。审查涵盖取消与超时路径代码，未独立制造 130 秒无响应或验收窗口。
- 复用前仍固定并重放目录、清单、提交与回执，逐块核对目标轴全长、末尾和完整摘要。每档一个展示模型，类型白名单只保留冻结结构。1 MiB 是按对象计费的准入上限，不代表进程内存峰值。旧档不会因此得到新能力。测试桥转发后刷新，BUG-354 修订限测试启动器。

## 复算开发证据

读 `.local/220-work` 下的日志。开发 `service-dev03` 43/43，Python 输入未再改动。`compile-dev05` 编译 35 份 C#，`vectors-dev05` 实际读者 328/328，其中 292 例拒绝。独立核对两份 `passed.json` 与日志所列摘要，并逐件复算每批 45 项输入、分别 7 和 3 份日志。

|开发批次|核读内容|passed.json SHA-256|
|---|---|---|
|pipe-dev05 · tmp7ri60ylr|双角色断源查询 11、2 件及 10、3 段，坏轴、16 到 17 版本变化、旧档及空历史|`55c819ef67bc1b6f9c1220f2e2cec56a20c745dd2b0eada7e03011506f3a6e06`|
|maximum-dev05 · tmpaxw5dbld|合成轴取消、首次事件、首个明细及后续页依次 59、15861、135、152 ms，关闭后重获写锁|`955cc2b471f460da987bfea3d631f774923d5c8cb0f9aa616bff2bf19154319a`|

计时是开发单机观测。测试桥对接当前源码。实片性能、窗口交互及打包程序另验。

## 复审输入

按相对路径到文件 SHA-256 的映射排序，紧凑 JSON 编码再算 SHA-256。独立复算生产 88 项为 `969dc23493275270d64d949ae2dc67670fa4a58e6d67392fd1cb4fd23c687f20`，其中必需清单 50 项。下列 20 项为 `82c80c2fddd2551cf151382c9a0a3dda608ed1bb27a1167aad1a5d40459bf3e4`。

|相对路径|SHA-256|
|---|---|
|[build-support/production_inputs.py](../../build-support/production_inputs.py)|`5ada176e53c5cfcf595e2dc6c38d3b32ceb6407457841935a2c3ab99506251cc`|
|[src/core/rl_archive.py](../../src/core/rl_archive.py)|`294f1aa34cca85cd6607d8d3354859dca9f59b0bb189887daf0f3d4a4bd7effc`|
|[src/core/rl_camera_archive.py](../../src/core/rl_camera_archive.py)|`70f7f60b29856eee8936cfdedbcbaa400be9321ceef69504a508d098f3249166`|
|[src/core/rl_camera_page.py](../../src/core/rl_camera_page.py)|`1be4494dd98a90cd695d437298aacec917607fc2a4900afc150f28941e9bc693`|
|[src/desktop/CameraClient.cs](../../src/desktop/CameraClient.cs)|`b2153680fd09c8f1c9253ccbf6cb01d250ca2156f810e8fc5770c73d5846dcfc`|
|[src/desktop/CameraPage.cs](../../src/desktop/CameraPage.cs)|`6dc623175048fdadbcbc74632620a23c3a7815f9b90617e06c06b754a13427b6`|
|[src/desktop/CameraProtocol.cs](../../src/desktop/CameraProtocol.cs)|`e3c24fd4ce33ae328b8216d43b4e8f2eef4469adc37c84dc34895cc7b42bb712`|
|[src/desktop/CoreClient.cs](../../src/desktop/CoreClient.cs)|`a4579f889db49e60b458eff1f413c0a515ee581aa519c8ecb51b8f0bbe00817e`|
|[tests/camera_desktop/ClientTests.cs](../../tests/camera_desktop/ClientTests.cs)|`6eb634e854ccde07f9b78b5374be22042fd0ac42f27726f5e2ca5b34161ca76f`|
|[tests/camera_desktop/compile_host.py](../../tests/camera_desktop/compile_host.py)|`77ffeccd32f92381734f4ec0c1799e3729b76e79994bea1a9c45167caeadec43`|
|[tests/camera_desktop/host.py](../../tests/camera_desktop/host.py)|`a6ae5d6de64429e973df8f70b09cfcd93fbb760f77df9471496a785015059378`|
|[tests/camera_desktop/pipe.py](../../tests/camera_desktop/pipe.py)|`7e008115f7aa8637191ce9421bbe9e28bbe7eef286eaa4d66b294dd685ce9416`|
|[tests/camera_desktop/Probe.cs](../../tests/camera_desktop/Probe.cs)|`5fc7553c67ca5d360afa9b104d646d1c54d9dc2448ba5f8086a95a086e0b2ae8`|
|[tests/camera_desktop/SourceLauncher.cs](../../tests/camera_desktop/SourceLauncher.cs)|`67dc5015617d792a72d179e7190637b44652149f238f19ebd5e1917f22bf97a5`|
|[tests/camera_desktop/vectors.py](../../tests/camera_desktop/vectors.py)|`4d7b7528400cf1f9f131e34122762572a1da2ba5e9e20eb2456f569b80d8b914`|
|[tests/camera_host/long_pipe.py](../../tests/camera_host/long_pipe.py)|`1ca53d925183e04d192e40d11dbf78d80ff1c6f2da0568be96d7e175059479ef`|
|[tests/camera_host/test_projection.py](../../tests/camera_host/test_projection.py)|`52626b03fd4f1ca251d11551c9c258e9ff68af0497d36336ac815920da79cd46`|
|[tests/camera_host/test_reuse.py](../../tests/camera_host/test_reuse.py)|`0308ccbbece0ad9b6f8dc943579872593422ec54f4e5babf8908806c3a1eea29`|
|[tests/desktop/check.py](../../tests/desktop/check.py)|`b196699b09cf7e39ba38dfe8cc73e3f152566710d6bd0be18d0d86da293793a8`|
|[tests/sample_pipe/test_inputs.py](../../tests/sample_pipe/test_inputs.py)|`9b66e45a16de8e8eda3bfe2a234a8246edb3e5d3cd4569e84e13bf0820f8d351`|
