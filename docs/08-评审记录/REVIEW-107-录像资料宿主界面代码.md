# REVIEW-107 · 录像资料宿主、界面和测试代码独立复审

2026-12-20 · catalog_107 · [录像检索契约](../03-技术设计/录像检索.md) · [TEST-109B1](../06-测试与验收/TEST-109B1-录像检索.md) · [核心复审](REVIEW-106-录像资料核心代码.md)

**初审退回 BUG-152。修订复审通过，第九包 91cc62e41e82 可进入正式集成。** 本次独立执行隔离的宿主和字段测试，核对界面、桌面开发测试及受测文件摘要。未运行浏览器、产品构建或真实媒体。桌面正式集成和独立 QA 须另行记录。

## BUG-152 · 超时后立即导入卡住

首版 ImportController.cs 的 SHA-256 为 `a5fb7d08a1a02c6f90f17764ad7239386db350923fff8195c68d990bfcb4418d`。开发单测的 244 项检查未在超时与管道恢复之间尝试导入。查找超时后页面恢复操作，保存超时后用户也可退回列表保留草稿。这时若点击导入，界面进入 picking，禁用刷新，等待 Windows 选片结果。宿主仍在等待原请求结束，直接忽略选片命令，排空后也不再回执。用户只能重开窗口。按委托标准评为 P2。

独立单元在真实 ImportController 和 DesktopProtocol 中使用虚构的 21 条记录，另行计数选择器、通知和异常。分别阻塞查询和保存回包，收到超时后、放行前发送 `library.pick`，检查是否收到一条导入失败且原因为 busy 的消息。放行后要求无迟到通知，再执行一次正常选片并返回取消。

|独立执行|查找、保存超时毫秒|两次选片的忙碌消息数|误调选择器、迟到通知、异常|恢复后对照|退出码|
|---|---|---|---|---|---|
|修前|14528、14510|0、0|均 0|两次通过|1|
|修后|14528、14515|1、1|均 0|两次通过|0|

修订将普通翻页和资料请求分别标记。资料命令占用通道时，导入及原四列翻页会获得带序号的 busy 提示，页面据此解除等待。查询或保存仍使用原操作号读取回复，不显示迟到的成功，不发起第二次写入。原翻页期间及导入中的重复消息处理保持原规则。修订宿主开发测试增加超时窗口中的前页、后页、选片、查找、旧命令、无权保存和排空后的恢复，271 项检查通过。

## 关联检查

- b01–b06。宿主校验来源、序号、UTF-8 和规范 Base64，绑定最近成功查询的页序号、行、版本和指纹。新请求按修订核验数量、偏移及保存目标，旧四列分支保持独立。只读窗口不开放编辑。旧档案拒绝写入时，界面明确说明限制并保留草稿。页面仅按验证后的纯文字渲染。重复消息、过期页面和冲突不能触发另一次保存。
- b04。独立提取 app.js 的 trim 和 validText，使用 Node 计算，再对照同组输入在 C# 查询和写入入口、Python from_wire 中的结果。627 组包含 80 与 81 个补充平面字符、前后及中间空白、双向控制、孤立代理、标记文字和边界码点。三端均接受 384 组、拒绝 243 组，规范值和接受状态无差异。此项验证字段编解码，不替代键盘和剪贴板交互测试。
- b08、b09 与 BUG-151。核验两次离线浏览器记录的 40 张截图摘要，查看 320 × 400 同一超长文件名的修前、修后核对页、修后编辑页和列表。修前文件名占满首屏，修后收起时可见指纹及首项修改，展开可读全名。当前脚本覆盖 14 类交互和 20 种布局，含键盘、空命中、末页清空、草稿重载和迟到消息。切换读写模式使用模拟协议，真实双窗另由桌面脚本检查。
- b08、b09 与 BUG-153。检查测试修订将 43 条虚构引用来源移到隔离工作区旁的 private 目录，未放宽正式来源规则。这些仅用于多页数据，不参与媒体解码。桌面用例以固定合成片代入选片结果，调用真实宿主、核心和档案。延迟用例拦在两次真正的 exchange 返回之后，检查选片与翻页可恢复、保存后草稿与已存值核对、修订 66 只提交一次。第九包开发记录为 4 场通过，重开核对修订 2、4、65、66。
- b10。核验第九包清单中的源文件摘要，核对宿主和界面测试记录与当前输入。新增一键回归入口晚于桌面开发测试。该记录使用修改前的 test_m0.py，已核对其摘要。新版静态编译通过，原 26 组桌面回归未删改，新增语法、核心、宿主、界面及桌面 5 组，纳入 7 份检索测试源码。正式运行须复核新脚本摘要与 31 组实际结果。档案回放及损坏对象的 b07 见核心复审。

## 本机复现索引

`.local/107-catalog/old` 和 `after` 各自保留三件宿主源码与相同的 Drain.cs（`1d434b6e84ee20e58923f03eafecc1a1e145883e01fc0fbb638ae57fc4fc7e9a`）。可按项目宿主测试方式用 .NET Framework 64 位 C# 5 编译器在单独副本编译四件源码并运行。字段对照为 `.local/107-catalog/unicode/probe.py`，以项目 Python 的隔离模式运行，仅读取当前工程对应源码及虚构向量。正式回归使用项目内 [宿主测试](../../tests/catalog/host/check.py)、[界面测试](../../tests/catalog/ui/browser.cjs)及[整包桌面测试](../../tests/catalog/window.py)。

|受测文件或本机证据|SHA-256|
|---|---|
|src/desktop/DesktopProtocol.cs|4cced083854693ba70240b602b3e48583b4811a152af180a483c24f9a53302b1|
|src/desktop/ImportProtocol.cs|bf0bba5c7aa671b5b4381cb6795998111beacf7e8b3afceddc4a1fdb02099ef8|
|src/desktop/ImportController.cs|2c80e7586e50e8d261bc4d0f9796c8ea22341771cbfef07589049ae527240b15|
|src/ui/app.js|d017c5f89ec18a9186286fac4a74c0cba2c3939835f24ae7ddd1f32a750c595c|
|src/ui/app.css|f085409aa8f691767a61f49970f6102f47e2e5e484f2536ad97d7a8c557f84bf|
|src/ui/index.html|8670a1ca84bc810fd0848e7c9cd1f560547f514cfa01acc6c5db5c7e827192e6|
|tests/catalog/host/check.py|6ed845a5fa6d7aa27d3db22ceb9a6e6176445fda0ab2bb038fbe5eab6b5ba8eb|
|tests/catalog/host/CatalogTests.cs|97645d4bee3b61004bd2b44346e70b6b899fb912aff629e0fc08cbcc6f2d8376|
|tests/catalog/ui/browser.cjs|9c205e3fdfee507ac41602e2a1cd80b000fa3a4c1d9b771c8f0a916b1e395da7|
|tests/catalog/CatalogWindow.cs|119b9ca97c502ac41d8e8a1c0c4613a3d85bcfb52f9c72fcfadc132ea14ce97c|
|tests/catalog/window.py|ba8543ba9387b1d4f9f74df93c80b2c4a9aedd2a426c3df5228f5b668a2a839b|
|tools/test_m0.py|df39b66d8b36c8f43187f500fd4a9d83e9690afe4e89fa2927775777c0565c24|
|out/app/91cc62e41e82/bundle.json|690ccfbeb3a7a79a3c443f7d2139754c81eae8f3fd39c94dd2bdb91639862676|
|.local/107-catalog/old/report.json|66331011b469c26179cc3ebe5f80062a329d9346e0775315d1b49ba6b0d36167|
|.local/107-catalog/after/report.json|5d8bc7a022c0cc26b15b7892118cfc599a524476d4c8b20cb52bbfd75e3c3e4b|
|.local/107-catalog/unicode/report.json|8093dd34cdbf631284bf24d86ee3ae095f1440dfd761e11ff1ebc8243f4fdcfc|
|.local/109b1-host/tmpy66677gk/report.json|0a92ae17f89717dfe789c02857cbfb401d1d0990f99e9d8f3f16244bbd1ba930|
|.local/109b1-ui/run-qd9IZ0/result.json|5c493eebe298fb739dc2777fe2c2bf8073f679aa3cf4d0f762cd1a02686227ed|
|.local/109b1/desktop-4iczpz8d/result.json|69cd48f5a7265e84a3117e7e3951f9ee8070c54c5eef955694543a525f3b0bbb|
