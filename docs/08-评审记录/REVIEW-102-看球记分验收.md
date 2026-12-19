# REVIEW-102 · 看球记分独立验收

2026-12-20 · 独立 QA qa_102 · [方案](../03-技术设计/看球记分.md) · [TEST-112B](../06-测试与验收/TEST-112B-看球记分.md) · [使用说明](../09-用户手册/看球记分.md)

**通过 f2e136b78338 的 v01 至 v08，限离线单局手录与浏览器时间回看。** 本人未参与开发和集成。核对 [101B 构建复审](REVIEW-101B-看球记分构建复审.md)、[101C 交互复审](REVIEW-101C-看球记分交互复审.md) 和 [正式集成](../06-测试与验收/M4-看球记分集成.json) 后，重新构建、制源、运行断网浏览器，再独立复算结果。仅用本轮新制色块片和虚构工作稿。未打开用户档案或原片。建议在下述范围关闭 139、140、142、143、144 和 148。

## 复现

Windows，Python 3.12.14、Node v24.14.0、Playwright 1.62.1、无界面 Chrome 159.0.8154.108。项目根执行以下命令。浏览器末参数为本次最后一次制源目录，另行复验时需替换为自己的新目录。测试目录位于 .local/112b，原始截图和工作稿均只留在本机。

```powershell
python -I -B -X utf8 -W error tools/build_playbook.py
python -I -B -X utf8 -W error tests/playbook/test_build.py
node --check components/rl_playbook/player.js
node --check components/rl_scorebook/ledger.js
node --check components/rl_scorebook/page.js
node --check tests/playbook/browser.cjs
node --check tests/playbook/faults.cjs
node --check tests/scorebook/ledger.cjs
node --test-reporter=tap tests/scorebook/ledger.cjs
python -I -B -X utf8 -W error tests/playbook/test_fixtures.py
python -I -B -X utf8 -W error tests/playbook/fixtures.py
node tests/playbook/browser.cjs f2e136b78338 tmpqm32xpfw
python -I -B -X utf8 -W error .local/102/audit.py
```

全部执行成功。构建 10/10、语法 6/6、规则 18/18、制源 6/6，浏览器完成 56 项检查，8 页、6 个下载、9 个画面采样和 25 组布局。00:09:16 核查时，本轮浏览器和媒体进程均已退出。独立回读脚本只检查本次固定记录和当前受测文件。核对 25 份去重输入、三次新制的各 3 份媒体、两份构建输出、25 张截图和 6 份下载的摘要，另按操作次序构造预期记分记录逐项比对。

## 实测与反例

|用例|结果|
|---|---|
|v01、v02|新局和重开均须主动选片。新制横屏 H.264 含 AAC，320×180、4 秒、100 帧，竖屏 VP9 无声，180×320、2 秒、50 帧。长文件名中的标签按文本显示。确认前不能取值，确认后实际播放推进到 0.155717 秒，暂停保持。读取 0.5008 秒红色和 2.7508 秒蓝色，记录为 500 和 2750 毫秒。取点本身不记分。|
|v03|回看回合 1 的 0.5 秒画面为 RGB 254/0/0，重复回看、改判及重做后均保持暂停。先甲得分，再录待核、重发和训练，改判给乙，撤销再重做后仍为四条、修订 7、暂记 0 比 1。未选片、未确认或换成 2 秒竖片时拒绝对应跳转，绿画面与比分不变。|
|v04|已填的两端分别在播放中再次取值，均暂停且原值和备注保留。半空、时序颠倒、区间重叠、起分未知、256 条及 1024 步上限、局末和局设置、改判弹窗分别覆盖。关片仍保留未提交区间和备注。清空、手改、提交、空表放弃、回看后续播与另跳不再显示过期时间提示。对应 140、143。|
|v05|真实字节覆盖空文件、扩展名或类型不符、坏容器和仅含 AAC 的 MP4。失败后纯手录及重新选片仍可用。载入取消与超时、异常时长、迟到事件、定位抛错、错位、超时、确认后错误、隐藏和离页包含故障注入。清理对象 URL 与计时器的检查通过。|
|v06|8 次文档请求，无记录到的异常请求、脚本错误或弹出窗口。逐字节比较修订 7 的两份 JSON 和两份 TXT、修订 8 的两份 JSON。四份工作稿均独立核对内层摘要和全部修订。原逐分本 d64d10ef7497 新增甲得分后，回到本工具重开为 1 比 1。截断、重复键、改值及非法编码均拒绝。六个下载件均未混入测试片名、路径或媒体 URL。|
|v07|五类状态各测宽 1280、1440、830、390、320。空片、横片、竖片、展开、改判弹窗每宽分别检查 13、31、32、22、5 个对象，无横向溢出或命中异常。空白状态区及折叠内容按实际显示检查，展开必查三个输入，弹窗必查五个对象。1280 和 320 宽的 Tab 均依次到达两端采点、两时间框、备注、回看，按 Enter 后保留编辑内容。对应 139、148。|
|v08|隔离复建与候选 HTML、清单逐字节一致。独立核算两个内联脚本和样式的 CSP 摘要，连接及表单提交禁用，媒体限 blob。模板测试含 17 项控件的 79 个错误变体及正常片段，输入框按 HTML 空元素处理。锚点、输出冲突、联接和错误恢复测试均通过，零跳过。对应 142、144。|

人工复看 empty-390、landscape-830、portrait-320、expanded-1280 和 dialog-320。空库选片、横片长文件名换行、短片越界提示、起止与备注、改判前后内容可读。窄窗逐分记录区需内部滚动，确认框有滚动提示且取消与确认按钮均可见。

## SHA-256 证据

|项目|摘要|
|---|---|
|正式集成 JSON|9b0ab4803bef42be06de0df8df4d219227ecd0116f031237d0e85d37a3dadf16|
|看球记分 HTML|79de7393f4cd3993260997f027cc743218df6a1f4f2cce05c93b0d4c11f1522f|
|候选清单|d4f138d31c0eea64293c38803e10cf2f34cd098c6482673be5aecf7c0de536ee|
|tmp8qtpvgrp/results.json|6d9fdea0bfefd3225e0cb5c19192de526329cc77d8f7ec13aef9ad078e34fd26|
|tmpo09qjm9g、tmporsi4w8j、tmpqm32xpfw 的 result.json 各自相同|078c8bfdb13771d77e68bc2c91a0174a98d37faeece2db3f1e440fc4dae36fd1|
|tmpMcV2o1/result.json|fd314857346ac891ca0dd19412aca817429f4a9761df23501d216b23909c30ed|
|.local/102/ledger.tap|14def5e70f3a16ff8fd55ed4710abbe1da60dc54b4b56a36422c4de0b179b8a2|
|.local/102/audit.py|16289c4df147799bf4e39da3a14dba7de8eb52550aa6300fc7b823a786625115|

本次签署不覆盖浏览器之外的系统出站、文件实际来源、真实 HEVC 兼容、原片帧身份、桌面录像库、自动计分或正式交付。离开页面前仍须下载工作稿，重开后需自行重新确认录像。
