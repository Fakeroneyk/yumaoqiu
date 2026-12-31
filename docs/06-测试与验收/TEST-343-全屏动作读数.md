# TEST-343 · 全屏动作读数

2026-12-31 · 接续[实时画面](TEST-313-实时骨架球迹与动作分析.md)的重点球员动作分析。交互预审及待验标准。

用户想看清打球画面，同时观察自己或指定球员的动作。现在全屏只放大播放器，侧栏里的关节读数和持拍手留在屏幕外。优先补齐这一处。继续在本机处理，不增加比分、标定或导入步骤。

## 需要看到的效果

1. M5.32 选中一人后，在全屏进度条附近看到持拍侧、肘膝投影角和双踝横距。读数可收起，可改持拍侧和取消选择。不覆盖球员，不挡点选、拖框和进度条。退出全屏仍用原侧栏。
2. M5.33 复用同一份动作读数，切人、切片、失跟、交叉和跳转时清空旧数。局部复查和回看标明来源。回看只显示已核对的历史样本，缺值显示「—」。图层开关和播放保持独立。
3. M5.34 在本机核对全屏进出、键盘操作、窄屏和横屏，验证左右手、遮挡、拖框、回看慢放、定格和逐帧。用合成反例拦截混人和过期读数，实拍开发节选验证播放链路。代码复审后集成，再独立功能验收。

## 核对范围

同一画面的投影读数与原侧栏逐一核对。测不到时不补算。球速沿用原视频像素每秒。人体关节不能直接还原球拍角度、击球瞬间或实际球速。此处不判动作优劣。

## 现有界面核对

当前 [播放器](../../components/rl_live/app.js) 的全屏目标是 deck。已选球员标记与画面速度在全屏目标内，关节读数、持拍手和取消选择都在外面的侧栏。切换时沿用 showMetrics 的读数和原有持拍手处理，避免另起检测。显示条件对照当前骨架、局部复查与回看样本，不能只依赖上一次的文字。改变控件高度会触发播放器重新计算画面范围并取消拖框，需要单独验证。

## 实施和补充验收条件

在全屏进度条上方提供一排可收起的读数，旁边放骨架、球迹、球速和动作分析四个开关。空间不足分行显示，退出全屏后由侧栏接管。读数使用同一套动作计算和单位，不新增后台分析。全屏切换开关必须与侧栏状态一致。历史回看使用记录当时的持拍侧，禁止在回看时切换记录的持拍手。

以真实页面的受控事件分别验证左右手、隐藏骨架、同帧换人、失跟、重新进入、旧片迟到、拖动后旧结果、局部复查、慢放空隙、未确认定格与历史手别。合成视频在本机 Edge 走全屏、键盘、390 像素和横屏交互，核对画面、读数和拖框边界。实拍只复用已核验的静音开发节选，对照全屏和侧栏，记录实际可测与缺测情况。

## 初测

3d4795b48cc4 通过 364 项纯 Node 测试，含 13 项全屏操作与失效用例。离线 Edge 合成全屏验证通过 1366、390 和 844 像素宽的交互，核对手动定格与慢放的原持拍侧、数值和关节画面，开关和收起未打断播放、选人、拖框。按用户 4K 反馈优先做真实分辨率跟随测试，正式集成和签署在后。

## 改选和停滞保护

BUG-521 在改选开始、取消和进出全屏后同步动作开关，防止改选时关闭分析或退出后仍被禁用。BUG-522 同时核对呈现通知、实际解码帧与姿态时间。旧回包、播放暂停、画面未刷新和切换录像时清除不再适用的关节、角度与选中标记。退回补例见[4K 骨架跟随](TEST-345-4K骨架跟随.md)。

## 修订版集成方法

2027-01-01 · [代码复审](../08-评审记录/REVIEW-343-全屏与4K骨架代码审查.md)的 508d71bdc868，单页 21,156,480 字节，SHA-256 为 `508d71bdc86863376cbbbd0f89a44c31cbebad345249c3450bcf54765dae5e5f`。18 项工程文件、36 项测试文件及单页按该记录核对。PAGE 取 `out/live/508d71bdc868/RallyLens.html`，BATCH 仅指本机已核验的六段 1280×720 静音开发节选。使用本机 Node、Playwright 和离线 Edge，没有新增档案导入。性能对照和原片开发测试见[TEST-345](TEST-345-4K骨架跟随.md)。

```text
node --test tests/live/race.cjs tests/live/focus.cjs tests/live/form.cjs tests/live/shuttle.cjs tests/live/worker.cjs tests/live/journal.cjs tests/live/recompute.cjs tests/live/observations.cjs tests/live/difference.cjs tests/live/timeline.cjs
node tests/live/source-time.cjs
node tests/live/fullscreen.cjs PAGE
node tests/live/uhd.cjs PAGE
node tests/live/step.cjs PAGE
node tests/live/mark.cjs PAGE
node tests/live/explain.cjs PAGE
node tests/live/pair.cjs PAGE
node tests/live/compare.cjs PAGE
node tests/live/correct.cjs PAGE
node tests/live/flight.cjs PAGE
node tests/live/refine.cjs PAGE
node tests/live/player.cjs PAGE
node tests/live/gesture.cjs PAGE
node tests/live/replay.cjs PAGE
node tests/live/notes.cjs PAGE
node tests/live/loss.cjs PAGE
node tests/live/paused.cjs PAGE BATCH --drag
node tests/live/development.cjs PAGE BATCH
node tests/live/development.cjs PAGE BATCH --middle
node tests/live/rework.cjs PAGE BATCH --middle
node tests/live/manual.cjs PAGE BATCH
node tests/live/step-real.cjs PAGE BATCH
node tests/live/fullscreen-real.cjs PAGE BATCH
```

e2f3f65d81ce 的 suite01 通过 24 条命令，仍有独立补测中发现的 BUG-522 和 BUG-525，未作为交付依据。修订版首次集成 suite02 在第 2 条独立浏览器定位测试中中止。该用例用合成片和空白页，不加载播放器。每秒 25 帧，18 次定位有一次距请求超过 1.01 帧。实际读到的条纹位置与其解码时间 18 次全部相符，无法确定超差原因。保留原日志与断言。

## 2027-01-01 集成结果

单独重复第 2 条三次，162 次定位全部符合原条件。再以相同命令运行 suite03，24 条命令全部通过，含 387 项纯 Node。总耗时 392.37 秒，每两秒采样的整机内存和显存已用量峰值 23,850、2,215 MiB。合成 4K 片的每秒 600 像素速度在直接传帧、两路拒收后回退位图以及半速播放时均保持。键盘、窄屏、横屏、拖框、同片对照、局部复查、跟丢暂停和图层切换通过。受控改选可采用并撤销。合成变帧率 118 次逐帧通过。

六段实拍静音开发节选检查结果如下。

- 不同片段的两轮普通播放分别收到 1,132 和 1,161 次姿态回复、1,623 和 1,897 次球迹回复。画面回调对姿态标记时刻的中位时差均 17 毫秒，95 分位 33 和 17 毫秒。该计时口径与 4K 的原始取图时差分列。分别核对 4 次同片双动作、5 和 3 次慢放以及相同次数的笔记回跳。
- 实拍全屏采样 273 次，142 次有读数。暂停逐帧另核 18 次，5 次选中并可读。侧栏与全屏共对照 441 个字段。切换图层 48 次，收起 6 次，隐藏后检查清空 13 次，跟丢后检查清空 12 次。未触发局部复查，该分支仅有受控验证。
- 单步 96 次，选中 16 次，其中 14 次有读数。手动标记 24 次，同片对照 12 次。改选中段的八次操作均恢复原记录，时刻变化 5 次、未检出 2 次、证据不足 1 次，未取得可采用的新结果。实拍验证页面错误与外部请求均为零。这些计数不表示位置或动作正确率。

suite02、timing01 与 suite03 日志 SHA-256 依次为 `2c6d08db988dc1ab5b95c6d8c60e7460986bba24b8d17b2a843dcedea6f21417`、`54710c3c1f6512bc506197c3a9e4e6fc43539fb65286cf3b74317ce0e8ae932e`、`63b4f9c01174be663f9357636ad6751f5536cf6888b0ed42bc1424cfb3721470`。

## 独立验收

[REVIEW-344](../08-评审记录/REVIEW-344-全屏与4K骨架独立验收.md) 限定签署 508d71bdc868 的全屏动作读数、图层开关、4K 取图和异常恢复。BUG-521 至 525 按复现范围关闭。未独立复测原生 HEVC、真人身份或关节位置准确率。

## 改选补查

另用相同单页和六段节选，移除第 21 条命令的 `--middle`，从各段开头复测。八条线索，一段无自动动作。三次采用后撤销，五次取消，八次恢复。检查 106 帧，越界、页面错误、外部请求均为零。没有确认实际选中不同的人。与同帧首轮合并的 match01 日志摘要见 [TEST-345](TEST-345-4K骨架跟随.md)。
