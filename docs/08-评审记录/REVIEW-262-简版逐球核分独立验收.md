# REVIEW-262 · 简版逐球核分独立验收

2026-12-31 · qa260 · [TEST-261](../06-测试与验收/TEST-261-简版逐球核分.md) · [代码复审](REVIEW-261-简版逐球核分代码审查.md)

**M4.13 通过本机简版合成录像的人工逐球核分验收。** 复算源码与测试五项、实窗输入八项，均与复审签署一致。单文件、Windows 程序和负责人两份集成证据的摘要与 TEST-261 一致。

- 独立执行 node tests/lite/browser.cjs out/lite/7aa712c0fbb2/羽迹简版.html。Edge 单文件 test-V8fv9N 通过退出、跳过、不计分、连击保护、撤销重做、暂记报告与进度重开，页面外部请求为零。
- 另用 Python 复算 inserted.json、reviewed.json 正文摘要及修订顺序。原操作完整保留。首位补录球编号 15，末球编号 7。退出和跳过均无新写入。新增操作依次为第 7 号不计分、撤销、第 15 号我方得分、第 7 号对方得分、撤销、重做。六条起止均未改变，得分从 2∶2 到 3∶3。
- 独立执行 python -I -B -X utf8 -W error tests/lite/window.py。实窗 tmpqul4bu36 回看首位补录球，连续两次判对方得分后仍为两球、1∶1。撤销后 1∶0、一球待核。四份合成源文件摘要未变。

实窗为正式源码加无焦点测试入口，连击为连续触发两次按钮。未测试实片、自动判分、完整比赛对平或跨机安装。

|本机 .local/261-qa|SHA-256|
|---|---|
|exits.log|`aaab0b77ffbb50a119618757a66a9928def58f7b2753d48e67c236131bb868d9`|
|portable.log|`48ba8f67c986b0121f9a1b25c674ee5022a07ec0d428d5d2f4f76e108a10022a`|
|window.log|`9d8dbe4cc3b7f24e871136bfc54578b160abbeb52a8cd5ea6ea22e788a46f12e`|
