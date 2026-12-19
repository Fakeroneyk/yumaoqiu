# REVIEW-057 · M1 输入、暂存与发布文件句柄独立代码审查

2026-12-19 · review_057 · BUG-095 · [手动导入设计](../03-技术设计/手动导入.md) · [TEST-109A](../06-测试与验收/TEST-109A-手动导入.md)

**首轮驳回第五包，复审准予第六包 813532829e89 进入正式集成。** 本签署只适用于清单 SHA-256 `552001ed764446027686a01afc74382619cf7081bc6c74f8e99ca13a307b3e06` 和下列输入。未发现剩余代码阻断项。整包 26 组、独立 QA、六段实片及发布验收仍须单独通过。

## 首轮问题与复测

第五包 `ef955eaed061` 的清单 SHA-256 为 `230efef3533ff006de209f895cdde56defa32b49dd20e5cb1168c9a7a7138dae`。在真实的无缓冲 FileIO 实例上临时替换 flush，使标准 close 调用它时抛出 OSError。若此前业务层抛出 ValueError，或者中断抛出 KeyboardInterrupt，第五包将先发生的异常替换成 flush 错误。六种模式下各有三组失败，分别为业务加 flush、业务加 flush 加描述符关闭错误、中断加 flush 加描述符关闭错误。72 组中 54 组通过、18 组失败。每组退出后都能立即独占重开，文件身份和字节符合预期。另 6 组发布边界全部通过。上述问题由进程内注入复现，未推定在正常实片中发生。

第六包 [rl_files.py](../../src/core/rl_files.py) 以两层 `_cleanup` 分开管理无缓冲流和 CRT 描述符。接管前失败由 CloseHandle 清理。接管后流以 `closefd=False` 包装，流创建失败也会走外层关闭。业务失败时，内外两层的清理 OSError 均不会遮盖原异常。业务成功时，内层关闭失败仍先于外层失败上报。逐次比较异常对象身份与实际关闭次数，原 18 组全部转绿，72/72 通过。故障模型仅覆盖实际文件操作的清理 OSError。描述符关闭错误在执行真正的 os.close 后注入，未模拟内核拒绝释放。

## 代码走查与独立边界

- [rl_ingest.py](../../src/core/rl_ingest.py) 保留独占、原件身份校验、按需新建和禁止截断的边界。稳定输入的每次尝试都进入单独的 ExitStack，成功后才用 pop_all 移交到外层。复查 [rl_library.py](../../src/core/rl_library.py) 及所有调用点，包含媒体工具读取、租约、暂存记录和内容复核，都在 with 或 enter_context 下使用。发布核验和重命名共用原句柄。
- 文件组合为普通读、普通可写、暂存读、暂存写、暂存新建和待发布。每种覆盖正常、接管前失败、审计钩子拒绝整数描述符 open 及其伴随关闭错误、业务错误及其伴随关闭错误、两层清理单独和同时失败，以及上述三种复合异常。每组核实关闭归属、立即独占重开、原有文件身份与字节或新建空文件。成功进入时另查描述符不可继承与持有期独占冲突。
- 两轮发布均为 6/6。覆盖正常提交、预存同名目标、主动取消、内容不符、核验后有其他写方先建目标、释放后再次重命名。以真实 Win32 打开验证保留栈转交后仍允许兼容读、拒绝写和删除访问，退出后可独占重开。发布前后文件身份一致。失败未改待发布件或覆盖同名目标。
- 第六包另测稳定输入 4/4。只替换等待函数和媒体探测回调，使用真实文件及目录句柄。前三次忙、第四次成功及四次均忙时，每次重试前已能独占重开，退避请求为 3、6、12 秒。取消不重试。发布后外层同时持有输入和目标，退出时注入输入清理错误仍保留业务异常，两文件均已释放。此项不验证真实解码或等待耗时。
- [test_handles.py](../../tests/core/test_handles.py) 单独复跑 7/7，无跳过。仅将测试临时根指向本轮新目录，验证权限、共享、关闭调用计数及保留栈等。未运行历史构建或发布脚本，未开窗、联网或访问用户素材。

## 固定输入和证据

前后均校验各包 27 个文件与 34 份源码。以第四包归档 `.local/m0-runs/tmpylikw3yr/result.json`（SHA-256 `bcefd0bbeb31d066b88c884c81a278cf3306ac73f0a921577a473f06e898010f`）和 `.local/109a-control/bug095-210d2ac` 的 34 份源码、56 份脚本为对照。第五包取 `.local/109a-control/bug095-ef955eaed061` 对应快照，第六包核对 current、工作树源码与 57 份脚本。相对第四包仅改三份源码并新增一份测试。第五至第六包只变更 rl_files.py 和 test_handles.py。

|第六包对应文件|SHA-256|
|---|---|
|src/core/rl_files.py|`329abedb0fb5a675a7cf6f08c8af0eac37765256de19c97774e882ed7072b645`|
|src/core/rl_ingest.py|`c004c49b14b227cc03eb24109e975f2dcefe1008763ad74184a199213346c848`|
|src/core/rl_library.py|`c2a182c558c3a5c1d64c6ac16b4b5d3b5bc56c623f92c69a8fedf98933433521`|
|tests/core/test_handles.py|`d78de80d212986e3e92f976861849c8ca2f0cb2e9c29d096ec2b8c6f2f0bc004`|

本机 Windows、Python 3.12.14，在根目录运行 `python -I -B -X utf8 -W error .local/057/probe2.py 包号 清单SHA256`，依次使用上列第五、第六包参数。其他两份驱动按同样选项运行，无需参数。每次在 `.local/057/` 新建隔离目录，仅使用空白或几个字节的合成文件。结果包含对应驱动摘要。首个驱动 probe.py 在 tmpubdtgab6 将内容不符误断为 LibraryError，实际内部 require 抛 ValueError。已纠正驱动并用同一 probe2.py 重跑两包，未将该次试跑计入产品结果。

|驱动与轮次|相对 .local/057 的结果文件|结果 SHA-256|
|---|---|---|
|probe2.py 第五包|`tmp8ipqtc8c/audit.json`|`7e3cb974704f46d7f0c946b2bc2d67cdcbe970f6c568bbe4cce2b336cef7fee3`|
|probe2.py 第六包|`tmp6wndqht3/audit.json`|`e55e95039fe1fe76039db31d9ef110823ee36da464bc19c59b81d4031e3bd302`|
|unit.py 第六包源码|`tmp82u7tcxp/run.json`|`83574fbf1ac4f27a496314d0b3912978f36115c602dff39d809f930e8c962eb2`|
|stable.py 第六包源码|`tmp673hc0i_/result.json`|`34d91f67f65a4f38dd85475626f6dce6ac98508abcb3c351ad6074d9bbd316c0`|
