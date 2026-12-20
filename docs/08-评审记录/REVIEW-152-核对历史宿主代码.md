# REVIEW-152 · 核对历史宿主独立代码审查

2026-12-20 · review152 非作者复核 · TASK-109B3d · 基于 `ee5d4f5c3529` 的工作树 · [d10b1 方案](../03-技术设计/主视频时长与拍摄检查.md#d10b1-从录像列表查核对历史) · [h01–05](../06-测试与验收/TEST-109B3-主视频时长与拍摄检查.md#d10b1-历史浏览用例)

**初审退回，修订后通过 d10b1 只读历史宿主代码复审，准入集成。** 最终版 10 个正常对照、10 个异常输入均符合预期，79 组合法历史的 3,087 次请求全部通过。初版 HistoryProtocol `41b30926054c`、HistoryController `aa604bcc792a` 允许下表四种互相矛盾的历史。均为内存构造的异常回复，未发现真实档案产生这些矛盾。

## 版本关系与回归

原始数据由 [History.append 和 page](../../src/core/rl_quality.py) 生成。每组保留正常对照。第一、二、三组分别只改一个 previous，第四组把来自另一份历史的单段回复接到原有全片页。使用正式 C# 阅读器，跨视图另调用正式 CheckTransition。

|问题|回执中的矛盾|初版|
|---|---|---|
|BUG-234，首版之前还有同段恢复来源|全片 21 条，修订 22 从 2 恢复，前版 21 却自称首版|接受|
|BUG-234，遗漏同段前版|全片 22 条，修订 23 从 3 恢复，前版 22 直接指向 2，跳过同段的 3|接受|
|BUG-237，跨视图接缝|全片 42 条，均为同段偶数修订 86 到 4。从全片第二页进入筛选，筛选首 20 条末项 48 的前版写为 45，跳过已知的 46|接受|
|BUG-237，修订归属|全片首 20 条中甲段 5 指向 3，乙段 4 指向 2。甲段筛选却含 5、3、2，修订 2 同时属于两段|接受|

独立核对 BUG-231 的四项全沿用和恢复自空白修订 2，均被拒绝。四项全沿用不产生改变，修订 2 是最早可能的核对，不能撤回更早的判断。BUG-232 另查全片 23 条中末页 3 条无法纳入声称总数 21 的同段结果，以及全片中页前仅有 20 个位置却出现 40 个较新版本。两组异常均被拒绝，合法 23 条与 63 条均可进入。该组共 8 个正常对照和 8 个异常。

第一轮修订的 HistoryProtocol `b90867ee79a6`、HistoryController `86b57b64a95b` 将本页及引用的修订按序合并，核对同段最近前版、恢复答案、来源和归属，并为全片页中已知的其他片段保留位置。原 16 例均符合预期，1,253 次合法路线通过。检查 [控制器用例](../../tests/catalog/host/HistoryControllerTests.cs) 时核实过量版本场景的筛选首页末条 71 现指向 50，使第一页本身可以成立，第二页仍须拒绝。

复审另构造一组只改 total 的对照。修订 2 首次判断，3 全部撤回，4 给出新判断，5 恢复 3，其后还有 19 条其他片段。首 20 条自 24 至 5，共 23 条合法。把总数改到 22，页外仅有的两个位置必须留给 4 和 3，此时 3 是首版，不能全部待核。第一轮修订误收了 22 条的回复。

第二轮修订 `b94c1e292356` 对某段最早已知的四项待核记录另留一个更早位置，23 条通过，22 条拒绝。原四个误收反例及 BUG-231、232 的四个反例均拒绝。开发方同步增加了 [HiddenReferences 与 SelectionReferences](../../tests/catalog/host/HistoryProtocolTests.cs)，快速回归 `.local/152-host/tmpvxuiv3f9` 报告 266 个协议检查和 7 组控制器检查通过，未启用超时选项。

针对 153 提出的跨页约束，另用 Python 生成 60 条全片历史。全片第三页首条为甲段首版 21，甲段筛选前 20 项为修订 100 至 81，且 81 直接指向 21。两页无重合版本，但该直接关系确定了 21 的位置，不能再插入其他同段修订。最终版双向校验前版与序位，真实总数 21 通过，单改总数为 22 时拒绝。开发记录 `.local/152-host/tmpn5_nc7ol` 报告 267 个协议检查和 7 组控制器检查通过。

## 命令与时序

- [StudioWindow](../../src/desktop/StudioWindow.cs) 和 [DesktopProtocol](../../src/desktop/DesktopProtocol.cs) 同时核对消息来源与当前页面。历史消息仅接受五种操作、规范整数序号和受限行号。[ImportController](../../src/desktop/ImportController.cs) 只从成功查到的当前列表取指纹，筛选只取历史行给出的五个片段字段。翻页由宿主算偏移，时刻保持十进制字符串。请求编号由 [CoreClient](../../src/desktop/CoreClient.cs) 生成，正文仅为 quality.history。核对这条调用链未见保存、恢复、取媒体、启动重连或修改录像资料的分支。
- 校验成功回执的操作号、预期修订、指纹、偏移、行数、字段、版本次序、观察和来源。档案号在请求中，成功回复不回传档案号。与 [核心分派](../../src/core/rl_imports.py) 和 [档案查询](../../src/core/rl_archive.py) 对照，核心另验档案号和修订。历史读取沿用档案状态检查与既有回执恢复规则。宿主未增加写请求。
- 活样片退出后才分派暂存操作，忙时没有第二次 Exchange。14.5 秒超时只发失败并等原请求排空。刷新时撤销在途历史和可翻页状态，回传前另核活动窗口、请求身份、修订、档案与序号。关闭对话框由页面丢弃迟到答复。协议损坏走现有通道故障退出流程，无法凭此保证故障后找回本窗草稿。开发记录 `.local/152-host/tmp5kka7rql` 显示初审版 258 个协议检查、含超时的 8 组控制器检查通过，未重复运行该套件。

## 独立探针与证据

项目根使用 `python -I -B -X utf8 -W error`，分别执行 `.local/152-review/check.py` 和 `.local/152-review/routes.py`。两者均本机调用 C# 5 编译器，x64 开启溢出检查。后者用只读状态、内存录像列表和串行同步上下文驱动正式 Handle，管道以 Python 生成的回复代替。39 组覆盖 1、2、4 个片段及 1 到 149 个版本，1,962 次追加含 759 次恢复。列表入口 39 次，同段和返回各 249 次，向前和向后各 358 次，合计 1,253 次历史操作。另有 78 次列表查询，未触发其他录像库命令。

再用相同选项运行 `.local/152-review/richer.py`。加入 40 组连续修订，混合四项判断、沿用与撤回，2,368 次追加包含 364 次主动全部撤回，1,230 次恢复中含 269 次恢复全待核。历史操作 1,834 次，含同段和返回各 368 次，两个方向翻页各 529 次。

BUG-238 属本次评审脚本。首轮 `tmptypzd24e` 把 1,962 次追加与 249 次筛选合计为 2,211，C# 退出码 0，Python 总数断言失败。原脚本保留为该目录的 `routes-initial.py`，报告 SHA-256 为 `c74a7c6bf967a7057e2112ad7c3ecd1d87cdfece5e122c5e64deffe4cdb66e84`。分开统计后 `tmp8m8_r9r7` 通过，前后输入流摘要同为 `186e35fce4444376b593cb0b9ed70424c224fad9e2d04e2a2de938e537a16672`，C# 输出也相同。无业务改动。评审脚本的计数修订另由负责人核对。

以下各目录位于本机 `.local/152-review/`，摘要属于 result.json。最终 20 例的输入和运行日志保留在本机，前 18 例的输入与第二轮逐字节相同。两套合法路线分别以固定种子 852、853 生成，保存输入流摘要和运行日志。最终两套与各自上一轮的输入流摘要相同。

|目录|结果|SHA-256|
|---|---|---|
|`tmpbqrhnz8b`|初审，8 个对照通过，8 个异常中误收 4 个|`defa420071f0319163fb4ffd509c16f1cba03a114f8e142afd582edcf7af22fe`|
|`tmp8m8_r9r7`|初审合法路线，1,253 次通过|`6196c18a5287400feb430ffbefdf301129308e2468d8e63bb3b1c0ff88e64db9`|
|`tmpcymqy2xb`|第一轮复审，16 例通过|`bd351161dd548b13e3823dcf41d64ab10e87773d71b57fea13c080ab69b7fd4e`|
|`tmpd51tm90w`|第一轮合法路线，1,253 次通过|`9d458f2d75ad7ff6e1b59a6412446d0e7cae22ea3447884243135ee101436132`|
|`tmpicqzg8n6`|增补至 18 例，误收空白首版 1 例|`74f6faaec71b283ef6786edc4cd9004c8f8b302577b84d4620c2e11a3e94ab2a`|
|`tmpi32bo83r`|第一轮连续修订，1,834 次通过|`23f76e79a8b4fc81f739fb982f14d044360e4547f93ac0b11e9e855cfa6ade09`|
|`tmp0txuxxq7`|第二轮 9 个正常对照和 9 个异常均符合预期|`d8ff8d3600b92dd956c0c8804233e2eae02d6ff6109ee2ecb6c0bfae80e8da72`|
|`tmpu8473y5y`|第二轮合法路线，1,253 次通过|`f1b1fa05085686331954bc0085c89bff40366b215c73e57cfa13532bcd9335a4`|
|`tmp_or0pw6t`|第二轮连续修订，1,834 次通过|`948c30ff24d3ecb427aeb3f858d02f403bccdc06fc464c2fe0cb8a14f5e2ca0d`|
|`tmply0e8ujq`|最终 10 个正常对照和 10 个异常均符合预期|`84c6ad6a02929e6cf59830c2c37993b47f38dace94b01426674a527dff7f7424`|
|`tmpa0_5dpxv`|最终合法路线，1,253 次通过|`df3f7dffa22fecdcdd3db94f09fc217e7359cd1bef2c69340d41f210a4be6541`|
|`tmpessmn5_n`|最终连续修订，1,834 次通过|`5164c1afd0c8504e05c57ad5239adae97cde36c2096baa0e8b0aa43191baeb18`|

## 签署文件与边界

|受审宿主文件|最终 SHA-256|
|---|---|
|[CoreClient.cs](../../src/desktop/CoreClient.cs)|`1be22896f309f9e7702e96a4e9f16dc0a3e7100e4e241439487367fec27cbe10`|
|[DesktopProtocol.cs](../../src/desktop/DesktopProtocol.cs)|`102cc3b73ebcb65ee4199cbe64bb63981f0d518099c5d781b16d5347df2a088a`|
|[HistoryController.cs](../../src/desktop/HistoryController.cs)|`86b57b64a95b03a000359fb15bb12c8694da91d4ded6fc71fc045b8c30ba80b9`|
|[HistoryProtocol.cs](../../src/desktop/HistoryProtocol.cs)|`f8a151b71ae903688ae573c12eac257809adb30f8b78dd6be4f369e8b425671f`|
|[ImportController.cs](../../src/desktop/ImportController.cs)|`4158e8a91dcedb8fac49c073b6f63adb01b48a1bb19927f10050cfdec62ab6ff`|
|[ImportProtocol.cs](../../src/desktop/ImportProtocol.cs)|`9cae7ddbc46d3e5e806c7d197bfb9e9d9bc84e9c5637ac768e93be37d2a33af9`|
|[StudioWindow.cs](../../src/desktop/StudioWindow.cs)|`6f21af0c349ff1ae3e4e87d9ae8d1b43814f1179717392de1e27e5a8a8916ef7`|

本次独立执行范围为 h01–04 中的协议、选行和版本关系，使用 Python 的真实内存历史与 C# 阅读器、控制器。StudioWindow、CoreClient、超时排空和迟到答复以代码及开发记录复核。版本约束只核对当前页、相邻页、筛选关联页及其已知引用，不能据此证明未读取的完整历史。未启动 GUI、核心进程、媒体或联网，未跑整包。实际管道、真实窗口、h05、档案及录像前后摘要、故障退出、旧档迁移、桌面保存与恢复操作仍须另验。
