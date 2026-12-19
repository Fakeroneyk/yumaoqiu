# REVIEW-117 · 离线故障标记与进程清理

2026-12-20 · review117 · BUG-166 · 第十四包回归工具

**初审退回，第二版代码复审通过，可进入集成。** 仅签署下表第二版的 [故障用例](../../tests/offline/exit_cases.py) 和 [测试入口](../../tests/offline/check.py)。本次未启动真实观察、编译、桌面、媒体或子进程试验。七种退出模式、整包重跑和独立验收另记。

## 初审

核对 cbd9730 首轮 `.local/m0-runs/tmp0zmn7ztm/offline-tools.log`，在 normal-running 读取标记时拒绝访问，清理中 TerminateProcess 又报拒绝访问。事后 `.local/offline/tmp86od84rk` 两枚标记均只有字节 0x31，不能据此认定出错时可读或当时已退出。原版对文件存在和读取分两步判断，清理时也未检查最后一次等待结果。开发红灯 red.log 仅表明原版没有新函数，原始故障以首轮日志为准。

第一版直接读并重试，但只在读取失败后、等待前检查截止时间。模拟在第 10 秒、10.5 秒读完，或 9.999 秒首次未找到或拒绝访问、10.009 秒再读完，四次均误收合法标记。另在关闭进程、线程句柄时分别注入异常，后续句柄都未尝试关闭。共 6 项失败，退回修订。

## 第二版复核

1. 单调时钟只设置一次 10 秒期限。成功读取后仍须严格早于截止时间且内容精确为 `b"1"`。文件尚未出现或读取暂拒时按 10 毫秒间隔等待，观察进程已退出后再次缺失立即失败。其他 I/O 异常、错误字节、持续占用均不能通过。期限约束成功认定，无法抢占正在阻塞的系统读取。
2. 清理只对创建时获得的进程句柄操作。已发信号则不重复终止。请求终止成功或拒绝访问后都要求同一进程句柄在 5 秒内发信号，否则失败。外层作业清理失败、退出未确认、任一关闭抛错时，仍逐一尝试关闭进程、线程和作业句柄，错误继续上抛。
3. 七种模式和触发点未改。强制终止前仍检查作业活动成员下限，预分配为 2，其他强制模式为 4。正常和强制退出码仍分别为 21、22。进程等待 10 秒、作业排空 5.2 秒、清理前后零残留断言均保留。旧 21 个测试方法的语法树完全一致。未改动观察器和产品。

## 证据与复现

在根目录运行 `python -I -B -X utf8 -W error .local/117-offline/review.py first-exit_cases.py exit_cases.py`，以模拟时钟、文件和系统调用执行两个版本的实际函数。8 项读取、5 项终止确认、8 项 run_case 异常分支共 21 项，首版 15 项通过，第二版 21 项通过。另将观察器和系统调用替换为内存对象，单独运行新增的 5 个测试，全部通过。开发人员的独占文件试验 exclusive-hi79m7_i 报告记录先拒绝、释放后验证成功，候选摘要一致，仅核对记录。

输入均在 `.local/109b3/bug166/`，原版与初审时工作区对应文件逐字节相同。

|输入|SHA-256|
|---|---|
|before-exit_cases.py|b6e5490a9756b6493233c2233ad0602bd3f561649c23ab08269449da706cb4ed|
|before-check.py|20dfe2ed494bfbb7d33ca1f8ec5820f39524ad3380aff8be43a884f3a56a30b7|
|first-exit_cases.py|372753300b7abe0b03d6128b050dde919ecb151cbda66ea8922eb36f75d465f3|
|first-check.py|15dfe94276a6798c2e45042edcca609a8b5ec8932b5026d58d3121065a5a0e80|
|exit_cases.py|457249fdae4ccb02d2aff578e897405b0671539032069b8b7a9ec8ac7ee3baf4|
|check.py|2baa0b316dc4ce1faefc1ef230ab0f7a8b671c2dd2973f558c1d9cbb1904ce9d|

|本机证据（相对 .local）|SHA-256|
|---|---|
|m0-runs/tmp0zmn7ztm/offline-tools.log|025b194666ea2b4ddc31f0971be48f6b9b27fbe9f9ead06cb731dc020afbc147|
|117-offline/review.py|db5b33b7528c3b8ebfb1af1a66ee3a378c98856f4827694d9c8bc936d27683d8|
|117-offline/comparison.log|8f4ccb75e4f8dbd562408ee9362ddae9ca4932284a2e41a3cc7b5f43910530c6|
|117-offline/isolated.log|7ff0c23a9022e1bdac3868dd78630551da62ed1c31dd97feca92fb26cadde16b|
|109b3/bug166/exclusive-hi79m7_i/report.json|a33304db496fd3fb6a65216cb13d460ef2d71a5ef3ede46aa72b0ce33e2297c1|
