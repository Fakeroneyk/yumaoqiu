# REVIEW-022 · D3 独立测试走查

2026-12-19 · QA / 测试负责人 · TASK-011

**通过下表精确版本的 D3 候选走查，BUG-029 复验通过。** 未发现需退回 D1 或 D2 的内容改动。签署范围仅为设计三件套。根目录发布、发布后的文件核验和软件验收均由后续环节独立执行。

|候选对象|SHA-256|
|---|---|
|out/freeze/candidate.json|25a3051ca0f27eed734686b2dd6df531d057b4323aa6e57dfb3b6e1bc2b65f16|
|羽迹-v1.1-产品设计.html|befd516cf357248aef86d7e1b49fe3eb93305449cd1c47b8f50f0c5fa1eecfd9|
|羽迹-v1.1-技术设计.html|ccfa968b9952d27c9a8e6bd56bdeb2086c4e166ee957c0f1fabfd6d1096b1bf7|
|羽迹-v1.1-交互Demo.html|ca2b2ce438175000c83fa6692e7bcd3a385266e9c36be6e9ecf543fde1f4e80b|

## 独立复跑

在本机 `.local/qa/D3-w170yp2h` 隔离目录中保留 v1.0 根文件只读副本、清单副本、原 [QA 脚本](../../tests/qa_draft.cjs) 的同路径副本。将 `out/freeze/v1.1` 三个候选文件逐字节复制到隔离目录的 `out/v1.1`，不改变仓库中的已审稿或测试路径。在隔离目录运行 `node tests/qa_draft.cjs`。Node 24.14.0、Playwright 1.62.1、Chrome 159.0.8154.107，浏览器离线，禁止 Service Worker，拦截 HTTP(S)。仅使用 FFmpeg 生成的本机合成录像和内置样例。

- 原脚本 52/52 通过，覆盖标记替换及撤销、449/450/451 毫秒、同尺寸同长度错片、重叠窗口与待核、计分转训练、双屏清空、本人档案、授权撤销与未验证环回回退等。零页面异常，零 HTTP(S) 请求尝试。六份 HTML 测试前后摘要一致。
- 逐字节对照 [D2 通过稿](REVIEW-021-D2汇总.md) 和清单。独立按预期文本替换重新生成对照字节，产品 3 处、技术 23 处、Demo 3 处完全相同。产品与技术变动均为设计基线标识。Demo 变动仅含页面标题、导航分组、折线提示。三页各一个文档标题，均含 v1.1 与设计基线。
- 在 1366 × 900 下依次点击 Demo 全部 19 个模块并核对当前内容和状态。工作台说明原片手动标记、比分及训练统计来自独立示例。管理、记忆、模型、排练分别标为模拟管理、模拟复测、模拟配置、模拟排练。本人档案初始为手填暂存。示例分析保留示例数据标识。

## BUG-029 反例与修复复验

1. 打开已审稿 Demo 的 `#brief`，默认视角 78/78 个分差点的 SVG 提示末尾误带“ · 复审草案”。源码对文档标题和 SVG 标题共用结束标签的处理导致串入，分数本身未变。
2. 打开候选同页。分别选择单打两人、双打四人，再逐一选择全场、第一局、第二局。对 QA 导出的六份示例 CSV 按局归零，逐条累加“得分”或“失分”，先核对 CSV 的本方与对方分，再检查每个圆点唯一子标题严格等于回合编号、全角空格与双方局分。同时核对所在局次、领先或落后相对中线的位置及得失颜色。
3. 1366 × 900 与 390 × 844 各运行 18 种组合。单打每人 78 行，双打每人 77 行，合计 464 条视角记录。含分局重绘和两个宽度共 1,856 次提示全部一致，首末点 72 次鼠标悬停均命中。独立脚本未捕获页面异常、HTTP(S) 或 WebSocket 尝试。已验证浏览器中的 SVG 标题及悬停命中，未对操作系统原生提示框做像素比对。

## 交叉复核与证据

在项目根目录另行执行下列命令。发布相关负例仅在临时目录运行。

```powershell
python -B tests/freeze.py
node tests/freeze.cjs
node tests/technical_layout.cjs .local/qa/D3-w170yp2h/out/v1.1/羽迹-v1.1-技术设计.html
```

冻结测试 6/6 通过，覆盖精确差异、拒绝未签字节、保留本机修改、重复及续发、刷盘失败和预检后抢占同名文件。静态链接 345 个，运行时三个页面分别解析 143、155、70 个本机链接，目标文件和锚点均存在，无重复 ID。两种宽度下技术文档 10 章及 16 个命令跳转均通过，打印可见全部 10 章。

|隔离目录内证据|SHA-256|
|---|---|
|tests/qa_draft.cjs，与仓库原件相同|99fbfe882a66085855fcc439ed9fb7eaaf2f887cf95d8f353cc27cb1ede5f0bc|
|.local/qa/draft-KlFhLF/report.json|190e5b9507d8bbdcd345ef056a8ce1bb0ef44301cdcfc614293971998949a66f|
|qa-review.cjs|05f7a3651c47319c3875dcfdcc9a41af5ae3dff4b33ce308b446b6cafdfb383e|
|qa-review.json|d342bacb3b6250cc8091a55c9aca7a456e8be1e55611fd50e31af05d873b9cde|

同机在隔离目录运行 `node qa-review.cjs draft-KlFhLF` 可复查该批 CSV。新批次改用原脚本输出的目录名。上述本机证据不入库。离线观察限浏览器上下文，未检查系统级出站。未读取用户原片，未调用外部服务，未执行根目录发布。正式桌面程序、算法指标、真实长片、跨机与安装验收仍待验证。

## BUG-029 持续回归

保留原证据和脚本，另存 [tests/qa_freeze.cjs](../../tests/qa_freeze.cjs)，SHA-256 为 `b4702634219d3a5f162f3623c6287c9a7951615a0581d2fefdf6a80df672e4a9`。项目根目录需存在上述 D2 已审稿和 D3 候选，Node 可解析 Playwright，Chrome 和 FFmpeg 已在本机可用。两种方式任选其一。

```powershell
# 复用隔离批次，核对 52 项结果和六份 HTML 摘要后重新比对图表
node tests/qa_freeze.cjs .local/qa/D3-w170yp2h draft-KlFhLF

# 在 .local/qa 新建隔离目录，运行未经改动的原脚本，再执行图表走查
node tests/qa_freeze.cjs --new
```

两种方式均实跑通过。新批次 `D3-nl7Isk / draft-3h4C8T` 的 report.json 摘要为 `d61cbcd293d5ba1fd48411ec2df82308ca7b15cc6cf6ba043d2fba19e3c5823c`，52/52、1,856 项提示、72 次悬停均通过。另在独立副本仅把单打首行的本方分由 1 改成 2，维持“得分”和对方分不变。运行 `node tests/qa_freeze.cjs .local/qa/D3-negative-b40jxr2a draft-mismatch` 在第一行分数校验退出 1，实际重算为 1∶0，错误输入为 2∶0，原证据不变。
