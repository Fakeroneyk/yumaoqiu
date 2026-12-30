# REVIEW-248 · 机位专用线程代码审查

2026-12-30 · review248 独立审查 · M1.113 · [TEST-248](../06-测试与验收/TEST-248-机位专用线程与单任务.md) · [设计走查](REVIEW-247-机位持有线程设计走查.md)

**首轮发现 BUG-390，修复后同意按下表最终摘要集成。BUG-388、389、390 在可信内部执行器范围复核通过。** 此结论限源码评审和独立补测。集成和独立 QA 仍需另行签署。

## 输入与复核

相对 `33d4a84a1c571ab4ffc9b4556b47706e1f007293` 核对 `build-support/production_inputs.py`、`src/core/rl_imports.py`、`src/core/rl_camera_jobs.py`、`tests/sample_pipe/test_inputs.py` 和 `tests/camera_archive/test_executor_{frames,slot,start}.py`。按 [REVIEW-245](REVIEW-245-机位请求解析代码审查.md) 的相对路径及紧凑排序 JSON 算法独立计算。生产项由 production_inputs.snapshot 枚举。

|范围|项数|SHA-256|
|---|---:|---|
|首轮生产输入|103|`895d94f6473366fccbc216a4a1413ab3542bd6b15c19c643251ccb24be3fef75`|
|首轮工程改动|7|`f935799760b83fc3e3553cfdabee57221e01156bdca7852837f02a9975b40d71`|
|最终生产输入|103|`15ea7d81713c32e908d9effa4f07587118a033393757838a17dadcdcc3d8ef40`|
|最终工程改动|7|`85819498426b450da79ce2581abcd6e126a116ee186376bb176946bcd0dca769`|

- 首次合法提交预占任务位，启动成功并发布线程身份后才允许调用业务。每连接独立保存任务号和句柄，用对象身份核对领取，任务未领时不能再次提交。持有者不进入普通导入 worker，回调不持有执行器条件锁，拒绝自身等待。清理工作结束后才发布结果。工作失败先撤销机位申请，若撤销失败则停用本执行器。已交付结果和工作函数不留在空闲线程局部变量中。
- [档案测试](../../tests/camera_archive/test_executor_frames.py)逐次申请、取帧及分四块领取，核对线程对象、原始帧键和封存摘要。独立连接即使同号也不能互领。覆盖普通验证工作、故障释放像素、撤旧票及写者重开。检查负责人 executor-dev03 的 22/22 与 inputs-dev03 的 4/4。此处复核测试与日志，独立补测另用空会话。
- 对照 extra-red01 中的两项失败及 extra-dev02 的 10/10。BUG-388 归类过程再次抛错时保留固定错误，失败任务仍能领取一次，下一次申请能复用同一持有者。BUG-389 空闲会话弱引用失效时唤醒并停止线程，显式关闭负责等待。仅有弱引用通知不足以证明写锁和档案关闭顺序。

## 独立失败复现与复验

项目根目录运行 Python 3.12.14，`python -I -B -X utf8 -W error .local/248-review/startup.py` 和同参数的 `edge.py`。只使用本机空会话，使用事件控制时序。

- BUG-390 首轮 startup.py 向第二次 Event 构造注入 MemoryError，任务已占位，启动许可对象却在 try 外构造。启动者和任务位均未清空，业务调用 0 次，下次提交 BUSY。其他线程若等候启动者退出，存在持续等待风险。修订将许可对象构造纳入启动的错误处理，许可为空时跳过通知。原脚本复跑报告 UNAVAILABLE，两处占位均清空，业务调用 0 次，随后提交成功 1 次。工程用例 gate-red01 为 6/7，gate-dev03 为 7/7。
- edge.py 在首轮与最终版本各执行 48 轮。每轮令 OSError 的 hint 属性抛 SystemExit，验证安全失败、重复拒绝和持有者复用。再放弃一份空闲会话，核实弱引用失效并等待实际线程结束。最后阻塞一个正在执行的任务，同时等待领取并分别关闭连接和执行器，等待者获 DENIED，两个关闭操作都需等业务释放后完成，旧结果不可领取。每轮末存活线程集合均等于初始集合。

|本机文件，位于 `.local/248-review/`|SHA-256|
|---|---|
|edge.py|`e88a2d90529ada3d817706e19a964da755842043646f473b5f5b1c57aed44258`|
|edge01.log|`8e13fd2d12dfe5c38f6aa5b1b9f713f00e62ccaffa2794c707c27c2ed88cd2f8`|
|edge02.log|`5f8dd6433603d9bf39ad58b377f2b8a3fba3d2d9739f80194768fa8efefcaa48`|
|fixed.log|`85cd62f3644c958b14faff5b02e6ac79d42e17da0b3cb492961ebdd8f647016f`|
|red.log|`2433f7eefe77810988bf43a50f5296aa36c8d25edd373bd39881a62afa5389b0`|
|startup.py|`6b338d417b309e7120a98f3d4fd40d2621c2664e5fc9b099f0b599888f456d4c`|

M1.114 须核实领取前终检、普通命令撤权与核销先后，M1.115 须复验实际断管、进程退出与档案释放。本次未开放外部命令，未验收主机实窗、写入、实片或新包。
