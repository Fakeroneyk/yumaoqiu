# TEST-112B · 看球记分

按[方案](../03-技术设计/看球记分.md)，只在断网浏览器和 .local/112b 新建的合成媒体、虚构工作稿上操作。禁止选用实验视频、档案、历史样例或媒体旧文件。保留首次失败和每轮结果。

|编号|检查与标准|
|---|---|
|v01|首屏无资料。新建和重开进入工作区仍无片，仅主动选片后本机读取。确认前不可采点和业务跳转。首个可解码画面、文本文件名及正时长均可核对。取消、关片、重新选择后无自动播放或旧文件残留。|
|v02|新制可区分画面区域的 MP4、WebM。真实播放进度增加、暂停、前后定位及时间轴图像对照。确认后捕获一段起止，实读进度向下到毫秒，写入可编辑字段，选择结果后才新增一条。有时间和无时间记录混合，重发、待核与训练不计分。|
|v03|回看已记行，画面回到对应颜色或图案，保持暂停，按钮不移动或变更行。重复回看、改判后回看、撤销重做、越界、未选片、未确认、定位失败和重新选择不同长度影片。跳转反馈可辨认，本稿次序、ID、待核、修订和比分保持准确。|
|v04|带备注、已填起止、编辑中、到达容量、起分不明及按钮连点。不得覆盖手录时间和编辑内容，必须保留时间倒序、半空、冲突与局末提示。切局设置、改判弹框、后台切换暂停，无自动续播。|
|v05|空文件、错误扩展名、坏容器、仅声音、无效时长、载入超时、中途取消、错误或迟到事件均不能采点或误记。关闭与页面离开释放对象 URL。故障后可换新片，纯手录可用。模拟故障与真实解码分开报告。|
|v06|下载 JSON 和 TXT，逐字节核对，禁混入文件名、路径、blob URL、播放器状态。工作稿与签署的 112A 双向读写，重开不自动找片。无地址输入、网络请求、存储或弹窗。禁用远程播放。断网实跑，保留 112A 规则 18 项及受影响表单、工作稿损坏、构建和键盘回归。|
|v07|320、390、830、1280、1440 宽，横竖视频、超长文件名、错误和未加载状态，确认框、输入与回看均无覆盖、可通过滚动和键盘到达。人工复看本机结果。|
|v08|签署输入、精确锚点、模板及策略边界、冲突拒绝、目录逃逸与同版复建。代码静态、独立审查、正式集成、独立 QA、失败修复复测、手册和限制。只判局内手动定位与记录，禁止以合成片推定真实 HEVC、原片帧身份及整机能力。|

## 开发记录

112A 已签后开始。合成素材由 `python -I -B -X utf8 -W error tests/playbook/fixtures.py` 全新生成，`test_fixtures.py` 6 项通过。首轮 .local/112b/tmp5veqxeza 及再制 tmput_b240w、tmpl53cm1xg 的 result.json 均为 078c8bfdb13771d77e68bc2c91a0174a98d37faeece2db3f1e440fc4dae36fd1。4 秒横屏红蓝 H.264 含单声道 AAC、2 秒绿色竖屏 VP9 无声、1 秒 AAC 仅声音，三批逐字节一致。构建 `python -I -B -X utf8 -W error tools/build_playbook.py`，首稿 1bfa4d627972。实际页面构建 `python -I -B -X utf8 -W error tests/playbook/test_build.py`，tmpvk_lg3he/results.json 为 2006b02c9abbad28784cc1b498868bd95f4fe92dffd52ae8519592f7d6375399，9/9。目录联接测试另经批准。

- `node tests/playbook/browser.cjs 1bfa4d627972 tmp5veqxeza` 初稿 tmpQuCAxM，空文本状态区误报遮挡，旧脚本在 before139。调整检测后 tmpXH1gcV/result.json 为 3295972a54040ee24400fcad219f7f86c4ec1f08fa07d6bb6099697de5825a93。横屏 0.5008 秒红、2.7508 秒蓝，写入 500 和 2750 毫秒，按回看重返 0.5 秒红色画面，竖屏为绿色。两工具互开并修改，6 个下载逐一比对。此时尚缺故障测试。目视检查发现 BUG-140，补测 v04 写入后过期提示、定位和手录交错，附加填满 256 条及页面隐藏暂停。

- before140 的浏览器脚本和播放器为 465bc71513a10cc6498f3619c0e92e709b848102c49b363fc2de2aef896ebff3、c9474257b42cdf476d9906d66876954a8e1db1bab92b800479abf9efd57dfed6。tmpPcAyVf 复现提交后仍提示清空。修订后 50d288cd382d 的 tmppPGlpq/result.json 为 9fccfec54618a8ad72a1af836b9f9eccdf307278b17bb0eb2de7b1e79f3f48e4，共 37 项含 20 项故障检查。补测空表取消，tmpZ4dKKL/result.json 为 841321a9eb17884a91923a8208f636af833de7592bd1716a3c2eaa7cdf2d58b9，仍提示已填开始时间 1.5 秒。before140a 对应脚本和播放器为 949f095c3ad9229f21e8a17b2f3f266165922c3068fb46b8a80bc544e852a717、76578dafad6b35195b452c7e0a30c416db9df7848594efcbe0c56f8cee2c1f41。
- 1ab467b32fb2 修订后页面为 e26012aff985fb9cdfa6b18ed4396f25a7c1a49a3167593b5f616b50bbaa8799，清单 a88f72067697d9ec6a1d66602529f5c69b8124d94a5c30407279cc15e3702f66。脚本语法及原逐分规则 18 项通过。构建 tmp1os20ob4/results.json 为 f1c93407e6d7f51b5bbb59351934ad4dd8ad520f748ebab1d2c58fef4094716b，9/9。浏览器 tmpPvCyxE/result.json 为 c9f9473b173adb08280057fa49ef90bffa75de8c99e7817d0963e10b11449b42，43 项、6 页、6 下载、15 布局、9 个画面读点，其中隐藏、超时、迟到事件属于故障注入。回看 500 毫秒读到 RGB 254/0/0，2 秒短片拒绝越界回看。复看桌面横屏与窄屏竖片正常。核对脚本两处错误见 141。初审提出构建漏检 142。

[101](../08-评审记录/REVIEW-101-看球记分交互代码.md) 和 [101A](../08-评审记录/REVIEW-101A-看球记分构建代码.md) 初审退回 140 其他路径、142 和 143。before143a 中脚本 9fa2b469750d3abf7af9c11102672772f309dd1512e661f289a1023e47744d4f 针对原版重跑，tmpHDiby1/result.json 为 1ac3b56ea6daded477273ba182bde6bfe71c05bf66a1e602c861b6d8c1908a3a，v02 原字段不变但仍播放。修改后增加已有两端、禁编、1024 步上限、已达局末、继续播放与手改时刻、展开输入与弹窗的五种宽度、桌面及窄屏 Tab 逐次聚焦。等待实际浏览器回归。

### 受理 101 和 101A 后

- 140 以时刻输入及播放、拖动事件分别撤下旧采点和旧暂停提示。143 在判断能否写入前暂停。已有手录两端和禁编状态均增加播放中再采点的检查。构建版 f2e136b78338，HTML 为 79de7393f4cd3993260997f027cc743218df6a1f4f2cce05c93b0d4c11f1522f。tmpfp0xy7hb/node.json 为 dc4aaa397d4d794f5a83d0a296a09bcb373a32db997f5dab956223a300abf4e0，六份脚本语法和原 18 项规则通过。
- 142 首次辅助测试误将 HTML 的 input 当成 XML 标签，见 144。保留原始负例及更正。首轮工具修改前 69 个负例漏拦 46 个，补全后 78 个漏拦 55 个。修订构建器后 78 个均拒绝，正常模板两种写法都通过。[101B](../08-评审记录/REVIEW-101B-看球记分构建复审.md) 未发现新的静态阻断。按复审建议另加 videoDuration 元素次序不变、仅移出 videoInfo 的负例。新增前测试文件 9013644dd42ac9f56637c4f4b12cd99aa2fc1cfe76d2fefa9ccf4d046f64f186 已存在 .local/112b/after142，新增后 f939a444bcbff6176f116b8efefa293e1d14b119b90cb742784c0ac5ba74e902。单测 test_panel_controls 在内存实测 79 个错误模板全部拒绝。

- f2e136b78338 构建回归 tmpre9d7ioj/results.json 为 924c78cdda73a74e35a17276411401e702f5a9c7fb4a56382bdae7a977a89673，10/10。浏览器首轮 tmpFyN3E2 因 BUG-148 误报。修正测试脚本后，tmp_kv3a4vh/node.json 为 a08717e5f86e073eb2f459ae9e5642e510221f9e175c6a5b925c8dc8e3bfd588，6 份语法及 18 项规则均通过。用同一 tmp5veqxeza 执行 `node tests/playbook/browser.cjs f2e136b78338 tmp5veqxeza` 得到 tmpl6nbKa/result.json，40d0650488a81eb49d4cc2cdd88396978e8d1f0a2fd53b0d213ae2a540a6e7e7。8 页、56 项、25 组布局、9 个画面采样、6 次下载全部通过。两种宽度从关闭录像开始按 Tab，依次到两端采点、开始、结束、备注和回看，Enter 回看后未覆盖编辑内容。开发结果仍待代码复审、正式集成及独立验收。

## 2026-12-20 正式集成

[101B 构建](../08-评审记录/REVIEW-101B-看球记分构建复审.md) 与 [101C 交互](../08-评审记录/REVIEW-101C-看球记分交互复审.md) 同版准入后，负责人按下列次序分别运行。[集成结果](M4-看球记分集成.json) SHA-256 为 9b0ab4803bef42be06de0df8df4d219227ecd0116f031237d0e85d37a3dadf16。私有证据在 .local/112b。

1. 项目根用 Python 3.12.14 及 `-I -B -X utf8 -W error` 执行 tools/build_playbook.py，仍为 f2e136b78338。对集成记录 node.inputs 中六份输入分别运行 node --check，另用 `node --test-reporter=tap tests/scorebook/ledger.cjs` 验证 18 条规则，结果 tmpp9wmby68，全部通过。
2. 相同 Python 参数执行 tests/playbook/test_build.py，tmpx2wkcc58 通过 10 项，零跳过。隔离目录重建的页面和清单与受测件相同。再运行 tests/playbook/test_fixtures.py，通过 6 项，tmp0slcul0x 与 tmph85i8kx1 输出一致。运行 tests/playbook/fixtures.py 重建 tmpj47bhb__，三份输入及清单均与开发阶段相符。
3. 执行 `node tests/playbook/browser.cjs f2e136b78338 tmpj47bhb__`。tmpSbrp0K 通过 8 个文档、56 项检查、25 个布局、9 个画面采样、6 次下载及两组 Tab 顺序。重新核对输入文件、合成件、下载及截图长度和摘要。人工复看同版开发记录的 320 宽展开输入和 1280 宽改判提示，均可读。合成片浏览器结果与注入的故障分别保留，未试原片或正式客户端。
4. 另交独立 QA 复跑。代码复审、集成及验收分列。

[102 独立验收](../08-评审记录/REVIEW-102-看球记分验收.md)以不同目录重新制源、构建与实跑，v01 至 v08 通过。负责人核对 tmpqm32xpfw、tmp8qtpvgrp 和 tmpMcV2o1，与集成的脚本、输入、页面清单、检查项、布局和键盘顺序一致。两轮新建不同工作稿，六份导出含各自的工作稿编号，JSON 另有对应摘要。各自重算 book 的 SHA-256 一致，扣除各自编号及已核实的摘要，导出内容全部相符。
