# REVIEW-284 · 单局报告计数验收

2026-12-31 · qa264 · [TEST-283](../06-测试与验收/TEST-283-单局报告计数.md) · [代码复审](REVIEW-283-单局报告计数审查.md)

**M4.31 通过，BUG-432 按本局与本次计数混淆的复现范围关闭。** 仅验证本机合成片人工核分及报告。原页短片和 Windows 实窗复核集成证据，独立重跑打包单页的 266 秒整局。未验证真实比赛识别准确率或正式发布包。

工程三项 `259aff09c9deb311e074e3ffa87c16c74555b6a883368b7b2bcc91c413107f6b`、实窗十项 `15477ecec12b5e5661a75a15abc6e193cd03570f92158008538ef915e00500db` 独立复算一致。单文件 22ee2f28ae4e、程序 ca7f5943eaa11680 的完整摘要与 REVIEW-283 相符，内嵌资源逐项一致。before、fixed、integration 日志摘要均与 TEST-283 相符。

## 独立重跑

复算 TEST-281 的两个合成脚本。为隔离证据，game.cjs 副本仅替换输出目录，game_fixture.cjs 字节不变。执行 `node .local/284-qa/game.cjs out/lite/22ee2f28ae4e/羽迹简版.html`，批次 test-BzvsPi，离线 Edge 于 06:37:45 至 06:38:18（UTC+8）运行，退出码 0。

1. 查到 44 条，首两段合并。先核 20 条，在 10∶10 保存重开。余下 23 条包含 20∶20 时的重发 1 条。终局 22∶20，报告列出「本局共 43 条记录，计分 42 条，重发 1 条。」和「本次已核对 23 条 · 跳过 0 条」。重开重扫无重复，撤销到 21∶20，重做回到 22∶20。
2. 对照旧版 test-Dk4FEL 与新版集成 test-VXRrf0，三份输入逐字节相同。独立复算中途和终局的进度正文摘要，同一时点的正文仅随机编号不同。终局共 44 次修订，合并写入待核后修改同一条，再追加 42 条。逐条复算起止、备注、决定和累计比分，43 行明细与旧版逐字节相同。新版两份完整报告摘要均为 `97cc9e2a8d9a83b308b0cdf6e6d93d813b37eebecf5418eb63a6f8f2d88a301d`。

## 短片及实窗

原页 test-cSbHBt 和单文件 test-BHSMTj 的 first、resumed、mixed 三份报告分别逐字节相同。首次核对两条跳过一条，本局 2 条，1∶1。重开补一条，本局 3 条，本次 1 条，2∶1。混合记录共 4 条，计分、重发、不计分和待确认各一条，无上次核分摘要。

实窗集成 tmpn8dyq9b1 使用当前十项输入通过 verify_inputs。窗口日志与集成日志对应，12 份合成输入未变化。saved8.txt 与短片 first.txt 逐字节相同。核对 WindowChecks.cs 与运行结果，拆分首判重开后续核一条，界面显示本局两条、本次一条。

|本机 .local/284-qa 内证据|SHA-256|
|---|---|
|game.cjs|`b3495d313d7569a7a41645d3a7cfe8e81d3dfa7b79816eb41e7c781066cb86bb`|
|game_fixture.cjs|`7f9ace417b2f0faef71c1a3e3d82d3dbd02f6da184337233927c5b6b387faa2f`|
|qa01.log|`6d24a178b79fa2a40021f8031d0caa4ca796342df62a591e1f88b97eb4a41106`|
|verify.py|`262e0cd1eb2cdd4316e17ace23290f74cedab6da62fc73c0c7cb8a39a2f69c6d`|
|audit01.log|`6d4da3572948bdd419940764ff22e0d6198162765bf3a63dfcd2d13b66a1cd50`|
