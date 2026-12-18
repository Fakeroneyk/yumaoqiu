# REVIEW-026 · M0 客户端代码独立评审

2026-12-19 · dev_review · TASK-012 · [TEST-201](../06-测试与验收/TEST-201-M0启动.md)

**客户端代码复核通过，签署构建 ea51b78e3a10 与下列测试版本。** BUG-033、036、037、039、040 在本次范围内复验通过。可进入集成与独立 QA。数据核心、构建工具的独立签署另见 REVIEW-027。此结论不代签功能验收、系统级零出站、跨机安装或软件发布。

## 受审版本

|文件|SHA-256|
|---|---|
|RallyLens.exe|d4ec2ecd3f7fd605057eb0e27ebafdae40e43e7720f0baf4ce6ca01e63f57a4b|
|bundle.json|ceaa29d5dcb090756348f0a3bfecdc33bf309d4c519e4155f0ef6159cd6a2ac7|
|src/launcher/Program.cs|d403e31c44039762e24d2b51ffb588b1796e1bd28caedf8aeef61b0f0219d31d|
|src/launcher/app.manifest|b9f90d589370b0dab0234d3518030419ea619f54e999827c26cb464e2612bdb8|
|src/desktop/CoreClient.cs|b8612d79fdef6700a521e9f5783fef8b5f10cd25eb26039866e03788300b63d6|
|src/desktop/DesktopProtocol.cs|a9d6dfd919f22feda3fff64e0ef407a2f47032e155829de75956364a9f45a379|
|src/desktop/StudioWindow.cs|7a287eb2b3a06865cd42ff93dc2105c06ea2e473fbac923f1b70ac51d9da29ea|
|src/ui/index.html|f53bdff56feb3808bb840f313e4dede4939f0bc99d09e97800b5e05a8183edaa|
|src/ui/app.css|f43137c834178dd1b4a30f199ce1e87c38fc42fd326aa558ceeffc502ca60953|
|src/ui/app.js|362a6aa4f2b5b0901b605749835e3b46710a2cb8ea695771cc0b66d01bf98458|
|tests/ui/workspace.cjs|e33ecc539d4555d0a7db28eab5cd782f37b3e7903e7a9958c08731af637cd02d|
|tests/desktop/check.py|f7898154cd4ac2c0bb22485180979f45e49c03bfced3bcda478308045530d784|
|tests/desktop/Unit.cs|0f2f90632d8ae53d361a09adeb51369b0698c7b25faa7556bffda66969c16030|
|tests/desktop/WindowFixture.cs|ca19fedbbab26920bc584431e976698ec748c5234ab8d6b6772527d4aa625fad|
|tests/desktop/WorkerFixture.cs|45cf05ee8ff3427ae5a6e0d435ae691c0eaa35cca840dabdca5ef3045c1296d7|

## 入口与包完整性 · BUG-039

初审 [Program.cs](../../src/launcher/Program.cs) 版本 f5d49085 跳过整个 licenses 子树，磁盘成员集合也包含以 @ 开头的内嵌资源名。增量检查还发现，若从最深的父目录检查到上层，查询下级属性可能早于发现上级重解析点。修订版从固定 NTFS 盘根到应用目录、档案与浏览器目录逐级检查，再从应用目录向下检查每个运行文件的父目录。许可文本加入摘要，允许目录从清单推导，磁盘同名 @ 项一律拒绝。

- 复核入口只接受无参数或唯一诊断参数，使用调用者权限，限制 DLL 查找和环境继承。安装文件通过校验后持有只读共享句柄，才进入宿主。诊断成功必须取得页面确认，写出的状态只含固定码、匿名摘要、权限和计数。正常入口错误使用固定中文文案。此处核对了文案与分支，未人工打开正式档案。
- 逐件计算 25 个包成员及 16 个构建输入的摘要，核对磁盘集合与 bundle.json。直接读取主程序嵌入的 runtime.sha256，27 项等于 24 个外部文件和 3 个内嵌页面资源，后者逐字节对应源码。连同清单共 26 个文件，扫描本机项目及用户目录 UTF-8 和 UTF-16LE 明文未命中。此扫描不涵盖压缩数据。构建清单及主程序仍需可信来源，启动器不提供发布者身份认证。
- 用中文空格路径副本运行真实隐藏诊断，13/13。新增许可证文本、3 个 @ 同名文件、额外核心目录文件、空子目录、缺失或损坏通知、缺清单、指向评审副本的 core 目录联接均返回 RESOURCE。缺核心返回 CORE，缺加载器返回 RUNTIME。12 个负例全部退出 3，未创建 work 或 browser。恢复完整后退出 0，状态 OK、录像数 0、可写，身份只以摘要出现。13 次标准输出和错误流均为空。此处只验证本机诊断分支，未卸载系统运行时。

## 消息、进程与会话

[StudioWindow](../../src/desktop/StudioWindow.cs) 只允许一次指定顶层导航，GET 只提供三个嵌入资源，设置 CSP 并拦截框架、弹窗、下载、外部协议及权限。页面消息和当前来源同时受限，固定命令仅有 archive.status 与 ui.ready。首次状态成功后才能确认就绪。请求最多一条在途，初始握手 25 秒、单次查询 8 秒，回调再次检查期限、核心存活及来源。换档或版本倒退拒绝。仅可恢复的业务错误提供重试。

[CoreClient](../../src/desktop/CoreClient.cs) 固定核心路径与工作目录，仅传三份标准句柄及五项环境。创建时绑定退出回收作业，标准错误独立排空，释放时先送 EOF，最多等 600 毫秒。开发测试使用专用替身。独立复制最新 Unit.exe 运行 **96/96**，含 79 项协议检查及释放、并发槽、环境、错号、挂起与退出检查。未重复构建。

|问题|独立负例与复验|
|---|---|
|BUG-036 浏览器目录累积|隐藏 WebView2 测试夹具 5/5。相同工作区连续两次得到新就绪记录，均只留一个 WV2Profile_rallylens-0。畸形回复、错号、拒绝访问分别返回 CHANNEL、CHANNEL、ARCHIVE，均无就绪。另直接调用最终程序的 BrowserSlot，同一进程交替使用大小写不同的同一路径取得 256 个不同槽，第 257 个拒绝，释放 4 号后再次取得 4 号。该检查验证槽位上限和复用，不承诺缓存字节数恒定。|
|BUG-037 无换行超长回复|对 bcef5fe08119 的 [DesktopProtocol.Read](../../src/desktop/DesktopProtocol.cs) 送入 1,048,577 个非 CR 字节，末尾不送 LF，以哨兵流记录多余读取。原版多读一次。修订包 927f12375505 和最终包均立即抛 InvalidDataException，额外读取为零。仅边界末字节恰为 CR 时保留一次读取，日志中该项 RuntimeException 由哨兵主动抛出。最大合法载荷加 LF 或 CRLF 均通过。|
|BUG-040 跨块用例|直接比较两个已编译的 Unit+BoundaryStream。旧版 bdae215b 每次最多 117 字节，CR、LF 同在第 8,963 次读取，末块 24 字节。修订版 0f2f9063 将 LF 单独放在第 8,964 次读取。另以独立流强制在 CR 后断块，正确 LF 通过，非 LF 和双 CR 拒绝。|

另对最终主程序执行 23/23 项协议复验，含上表分块、最大安全修订号与 Int32 件数及各自越界、尾随数据、重复字段、错号、四类合法业务错误和错配的提示及重试标志。当前引导协议限固定 ASCII 字段。未来引入业务文本需另行扩展并测试。

## 页面 · BUG-033

审核 [app.js](../../src/ui/app.js) 和 [离线用例](../../tests/ui/workspace.cjs)。旧记录 run-wbXO68 止于前 8 组。修复后独立运行两份脚本的 node --check，使用字节相同的副本在 Chrome 159.0.8154.107 离线合成桥运行，**12/12**。2147483647 可显示，2147483648 不发就绪，缺编号的 BUSY 不提供重试。无宿主和未授权路径均不宣告隐私或离线状态。刷新中和失败后清除旧数量与权限。核对键盘刷新、空库、只读、重试、异常及窄窗记录，抽看 320、800 像素和忙碌提示截图。未记录外部页面请求或页面异常。合成桥与测试夹具不承担真实业务验收。

## 本机复现索引

脚本与输出均在 `.local/dev_review/m0/`。从项目根调用对应脚本。Python 使用 `python -B -X utf8`，PowerShell 使用独立的 pwsh 会话。临时目录、截图、匿名诊断及二进制均保留本机。

|脚本与参数|输出|SHA-256 前 16 位|
|---|---|---|
|inventory.ps1|inventory-ea51b78e3a10-0f2f9063.json|e5179a07c8b3ebe4|
|literals.py|literals-ea51b78e3a10.json|9d126cc6a940ce17|
|boot.py 与 junction.ps1|b-geuyatjr/checks.json|cc2b11041be6962f|
|check_copy.py ui|review-9nk2b6nv/.local/m0ui/run-XhSmGo/result.json|7e7f11c5361cbd14|
|window.py tmpnbxwb2xk|w-gib6p0b3/checks.json|ac2c12ad07dfaca5|
|limits.ps1 初审|limits-bcef5fe08119.json|f42fbb2b491c6bbc|
|limits.ps1 终审|limits-ea51b78e3a10.json|c595044c714d5534|
|extra.ps1|extra-ea51b78e3a10.json|5a25c7f33eda7f52|
|split.ps1|split.json|c10e9f9626df210f|
|check_copy.py unit tmpyel5o6ll|review-fv9e3amt/checks.json|e5b9888bb8b48d35|

关联检查涉及 assemble.py 72dbcd63、bundle_check.py fea33c1e 与 test_bundle.py 6b32f60f。独立诊断使用本次构建的副本，所有启动均与正式档案隔离。未使用原片或历史脚本。
