# REVIEW-264 · 简版读牌独立验收

2026-12-31 · qa264 · [TEST-263](../06-测试与验收/TEST-263-得分方建议.md) · [代码复审](REVIEW-263-简版读牌代码审查.md)

**M4.15、M4.16 通过本机简版固定横排比分与逐球人工核分辅助验收。BUG-410、411、412 按下列复现条件关闭。** 仅用合成图和合成录像。未验证真实比赛、自动定位、跨字体与遮挡准确率、整局自动判分、正式客户端及安装。

复算 13 项源码与测试输入 `a4b3a0ae1e3956544f1f5836bde7088983f2c276e15548c984747e67afbde1ca`、10 项实窗输入 `b98469086b4219f6a0e2d0837d05a7dba6489a906b01d53328668dfa42ebd2ca`，均与复审一致。单文件、Windows 程序及两份集成日志的 SHA-256 与 TEST-263 一致。检查程序 4361278b4dc59e5c 的二进制内容，页面、样式与五个脚本各自的四字节小端长度和完整源码均恰好匹配一次。

- BUG-410。沙箱内 Edge 未启动，改用本机离线环境运行 `node tests/lite/digits.cjs`。Windows 绘图 27/27、浏览器绘图 96/96、拒识 29/29。覆盖单数字及 B、S 和部分上环缺失的 8。
- BUG-412。将复审的 cross.cjs 原样复制到 .local/263-qa 并执行 `node .local/263-qa/cross.cjs state.json`。原页跳过第一球，在第二球退到 1.5 秒后开始框选。前进与我方得分禁用，画布和时间未变，两条仍待核。单文件另验取消后恢复操作。
- BUG-411。执行 `node tests/lite/score.cjs out/lite/7f09c82ae935/羽迹简版.html`，批次 run-TtOCFq。关闭读牌、退出核分及注入播放错误后三处实际文本均为空。核实左右映射、两球牌面、回看、跳过、撤销、改判、重开、窄屏及页面外部请求为零。跳分、短闪、无牌、切镜、下一球太近、尾段不足、前项未核及原判矛盾均未给出得分方建议。
- 另用 Python 复算该批次 saved.json 正文摘要与全部六次修订。两球先后待核、改判我方和对方、撤销第二球、将第一球改为对方，起止仍为 500–3000、5500–8000 毫秒。无额外修订。
- 执行 `python -I -B -X utf8 -W error tests/lite/window.py`，批次 tmp3fjk90lq。Windows 实窗使用正式源码及无焦点测试入口。建议我方时保持 0∶0、待核，点击对方后只记一球，比分 0∶1。损坏输入、读取中断、进度恢复与撤销通过。五份合成输入文件摘要未变。

|本机 .local 内证据|SHA-256|
|---|---|
|263-qa/qa01.log|`a74c028ebfa09402eda1402594f6fdd225c13c57cbbe90b17b0a90bded8c93b7`|
|263-qa/state.json|`8faa9b9aaeb10ba98adb53e2005940b6cf5f80aae1ef57bc395e287f03cbdb8c`|
|263-qa/confirm.log|`a5fa46809451b7a346d4413ab911ef54cdb1f9c88248b13c4d320d780614321f`|
|263-qa/pe.log|`277812aea29ae0fa3f91a26882d2a8bd4fae40bb293aab594de4f3e2ed58118c`|
|263-score/run-TtOCFq/saved.json|`1a8bd03bee23ec39c0e0ee73963190fb0e141dd6778109d9b5d9db546ad722f5`|
|257-windows/tmp3fjk90lq/window.log|`a4df05a091dc01518e66c5c1f50cbc0813ada7743630f5e801064a7f47fb4158`|
