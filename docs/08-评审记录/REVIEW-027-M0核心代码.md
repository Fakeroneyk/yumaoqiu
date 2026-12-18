# REVIEW-027 · M0 数据核心与构建独立代码审查

2026-12-19　TASK-012　[TEST-201](../06-测试与验收/TEST-201-M0启动.md) a、c、d 及 b、e、f、h 的核心与工具部分。

**复审通过。最新签署为末节的 ea51b78e3a10。** 前两轮先审 bcef5fe08119 并复验 927f12375505。初审因 BUG-038 驳回测试入口，修复后原反例与扩展负例均通过。建议关闭 BUG-034、035、038。允许进入整合测试与独立 QA。本次未启动图形宿主、重建程序、恢复依赖或接触正式档案。

## BUG-038 · 清单失败仍准备执行打包程序

初审在 bcef5fe08119 的隔离副本中增加无害的 core/unlisted.txt，拦截 subprocess.run，只记录是否准备执行。预期两个入口都在调用前拒绝。实测旧 tools/test_m0.py 仅复核清单已列项，仍进入 core-packaged。旧 tests/launch/test_bundle.py 的第一项报告文件集合不符，但 unittest 继续第二项，准备启动 RallyCore.exe。拦截后没有真正启动任何子进程。P1，涉及测试与构建预检的执行顺序。初审脚本分别为 ff9c57972ec5、781d56f46f00。本机证据 `.local/arch/m0-5b97b7b9/extra-fac27e82/trace.json`，摘要 52302ba95595。

复读新增的 [bundle_check.py](../../tools/bundle_check.py)。按实际目录枚举，拒绝重解析点和多链接普通文件，校验运行组件、清单构建号、文件集合、摘要与重复键。工具在总入口、分组执行前与结束时核验。整包测试在 setUpClass、setUp 与 tearDownClass 核验。独立向 927f12375505 的另一副本分别加入未登记文件、移出核心、改动已列文件、换错构建号、制造重复键。两个入口各 5/5 在启动前拒绝，子进程调用均为零。恢复原字节后核验通过。原用例已加入 test_01_reject_extra_before_start。

## 核心实现与复验

- [rl_archive.py](../../src/core/rl_archive.py) 只在档案不存在时排他创建暂存档案。文件逐个刷盘和回读，同卷改名后才对读者可见。已存在的空目录、缺提交、断链、超前回执、校验错误与不支持格式均拒绝正常状态。最后一张回执缺失时，仅写者校验完整链后补记。会话内以已见代次及摘要防止同代改写或降版。
- [rl_files.py](../../src/core/rl_files.py) 检查固定卷与 NTFS，固定目录句柄，按已打开的句柄核对属性。首字节锁仅允许一位写者，旧读者在写者退出后仍只读。独立实验首次对占用中的锁字节取摘要触发 Windows 拒读，随后改查锁文件长度，档案其余文件仍按字节摘要对照。
- [main.py](../../src/core/main.py) 与 [rl_wire.py](../../src/core/rl_wire.py) 在访问磁盘前校验信封和上限。无缓冲输出处理部分写入。BUG-034 在已成功查询一次后再断开输出，退出 3，标准错误为空。BUG-035 先发送精确 65536 字节与 CRLF，成功后发送 65537 个非换行内容字节且不关输入，4 秒内收到 INVALID 并退出 4，标准错误为空。
- 独立增加 7 项交叉检查，两轮均通过。除前两项，还验证读者不补回执而写者补记、两个会话均拒绝摘要已重算的同代改写、原字节还原后可刷新、强杀后新写者与原读者角色正确、最高代清单缺失但保留回执时新旧会话都拒读。扩展代次使用隔离合成记录，未宣称已有录像写入。

## 构建、入口与受测证据

核对 [assemble.py](../../build-support/assemble.py)、[toolchain.py](../../build-support/toolchain.py)、requirements.lock、restore.ps1 与 build.ps1、test.ps1、start.ps1。四份 PowerShell 语法解析无误。依赖下载为单独的显式步骤。离线构建先核对 7 个轮包与 SDK，隔离安装并编译，预检成功后切换 current。启动脚本核对构建号和入口摘要，宿主再核嵌入资源与运行文件。独立核对 16 个源码及构建文件、25 个包文件、运行清单 23 行、编译器与 Python DLL 摘要。两包的 base_library.zip 顺序不同，155 个成员按名逐项比较内容一致。

|受测对象|SHA-256|
|---|---|
|927f12375505/bundle.json|088069f6468fc93e7ffcd2b13a37767555df1049422c2b2d6581bed6482ee9b6|
|core/RallyCore.exe|f297ef2bba7d17fed96d4f2e4953e57f711751538d6506ac930d6e03d1143804|
|main.py|3d2141f1de6735aa97b256977653845c47a3c1789f72c03707dbd9e8c8262bc8|
|rl_archive.py|f9cb0dbac41274518f2487c2a8f267e34fe0523609a1ec3ae304b4b57d699928|
|rl_files.py|2d8f887b8c4426ea32ad71b2fc03979d916fe07bac4f87f9f49f1ac3cc1a4580|
|rl_wire.py|ce3912920b099f0ecc63efa3e75672bcc34c24173a73deb9589ab0124f20f149|
|tools/test_m0.py|5d9af00c8df80dc5f9eff28bd211193d82855ddf68f3a2636fe4092f61a82c15|
|tools/bundle_check.py|2f37968fa123925aaea584c083a7dc7e0209abe1997d56b830773db6a0980889|
|tests/launch/test_bundle.py|eab162e9a3c92f4ade20b6ee10c93787605bd252f4730263612b1aadca3ba503|

所有实测使用 Windows 本机稳定 Python 3.12.14，在 `.local/arch/` 下复制相同字节的代码和开发包。以 `python -I -B -X utf8 -W error -m unittest discover -s tests/core -p 'test_*.py' -v` 验源码。设置 RL_TEST_CORE 为副本中已核验的 RallyCore.exe 并只选 test_core.py 验打包进程。整包入口执行 `python -I -B -X utf8 -W error tests/launch/test_bundle.py`，另加 `--build 927f12375505` 核对构建预检。每轮使用独立工作目录。

|本机证据|实测结果|摘要前缀|
|---|---|---|
|m0-5b97b7b9/results.json|源码 22/22，初包 16/16，初包非桌面 2/2。核心源码与后续两包一致|576e7a5dee6d|
|m0-5b97b7b9/checks-fc525d9b 和 checks-dd777279 的 proof.json|927f12375505 扩展验证各 7/7，extra_core.py 摘要 253f54b944f7|a287cbfa9ca9|
|m0-recheck-5e9f71da/results.json|927f12375505 打包 16/16，整包与预检各 3/3，各明确跳过 4 个桌面测试。含脚本和日志摘要|5b72d14e50f4|
|m0-recheck-5e9f71da/batch-8cae61b3/report.json|BUG-038 两入口五类负例均拒绝，独立脚本 independent.py 摘要 e2b7e254c363|cd43029e9684|

**保留边界。** 目录摘要依赖可信构建清单。对分发来源签名、新机启动、操作系统完整出站另验。最后清单和对应回执在进程退出后同时丢失时，仅凭余下文件无法证明曾存在新代。M2 需继续验证 TEST-204 的超前索引、真实写入故障与恢复。进程中断实验不覆盖物理断电。

## 2026-12-19 · BUG-039 增量复验与同版签署

**ea51b78e3a10 数据核心、构建和测试入口代码审查通过。** 相比上轮，仅 assemble.py 和 Program.cs 两份打包输入变化。核心代码及 RallyCore.exe 摘要未变，base_library.zip 的 155 个成员逐名摘要相同。构建清单中的 25 个包文件与 16 份构建输入复核一致。另按字节搜索，runtime.sha256 的完整内容在 RallyLens.exe 中恰好一份。逐项复核 27 行，其中包括 4 个许可证文件和 3 个内嵌页面资源。

|变更或重建对象|SHA-256|
|---|---|
|bundle.json|ceaa29d5dcb090756348f0a3bfecdc33bf309d4c519e4155f0ef6159cd6a2ac7|
|RallyLens.exe|d4ec2ecd3f7fd605057eb0e27ebafdae40e43e7720f0baf4ce6ca01e63f57a4b|
|runtime.sha256|3f943548a76469f121b1a3f87f87a2e5aa24a29a454dd5057dbcebe81ed529be|
|build-support/assemble.py|72dbcd6386378670c4760105a34e313b4d2ee128021c85a3424e624f2d5f081c|
|src/launcher/Program.cs|d403e31c44039762e24d2b51ffb588b1796e1bd28caedf8aeef61b0f0219d31d|
|tools/bundle_check.py|fea33c1e5b14ab2bcbdaaa9761258e49189d2c0fafbeb94dab5a7fb2cca380a5|
|tests/launch/test_bundle.py|6b32f60f342f12c25d8a6fa811a0a1fecfdedc7941b5a89b1f2cb964c5ab2e1d|

独立证据目录 `.local/arch/m0-recheck-b5c9b598`。复跑打包核心 16/16，整包非图形与带构建号预检分别 3/3，每次单列跳过的 5 个图形测试，results.json 摘要 0daa66976751。七项核心交叉验证再次全过，checks-79ee41f7/proof.json 摘要 8c11a52a3a9e。新增许可证目录额外文件、磁盘 @app.js、空目录和缺许可证四种情况，加上原五例，两个测试入口各 9/9 在启动前拒绝，batch-1e1c30ff/report.json 摘要 2523b7fd7dc7。

Program.cs 现按固定本机 NTFS 盘根逐层检查目录，许可文件走运行清单摘要验证，磁盘额外路径与内嵌名分开检查。BUG-039 构建与工具部分通过，实际宿主的诊断码、图形流程和 TEST-201 整体验收由客户端审查与 QA 另签。
