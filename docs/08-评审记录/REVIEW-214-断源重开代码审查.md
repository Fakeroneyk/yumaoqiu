# REVIEW-214 · 断源重开代码审查

2026-12-20 · 非作者独立评审 storage_review · [TEST-214A](../06-测试与验收/TEST-214A-断源重开与旧档兼容.md) · [完整档案要求](../06-测试与验收/TEST-214-机位档案兼容与发布.md) · [机位修订组件](REVIEW-212-机位修订代码审查.md)

**初审退回 BUG-344，修订后通过 214A 的代码复审，可进入集成及独立 QA。** 相对 `000cacb7c5b6c6f8ca97d6343a174dff7e4bd992` 核查八份源码。独立运行内存反例，读取开发日志及脱敏结果。未运行档案、长轴或媒体任务，未接触用户档案。

## BUG-344 · 索引读取前的长度限制

初版 offline_check.disconnected 将声明长度直接传入 files.read，后者先按上限加一读取。以哨兵代替真实文件读取，负二、布尔真和 240,000,084 均抵达读取层。负二使底层请求长度变成负一，有读取整件的风险。已加载字节的长度检查不能防止这一步分配。

开发先在 red-review02.log 复现三项失败。修订新增 axis.read_object，先核引用类型、整数长度 95 至 240,000,083 以及摘要格式，再调用受控读取器。返回值须为等长不可变字节且摘要一致。_restore 复用引用检查并在构造时间轴前核对头部和实际长度。

独立重测原三项，另加 0、94、浮点 95 和十的三十次方，七项均未触发读取。以空返回值检测允许的两端，读取器各收到准确上限一次，随后短读被拒。dev02.log 的 11 项通过未覆盖该缺口，修订后 dev03.log 开发 13/13。

## 绑定与离线读出

- 用 [第 37 包生产输入快照](../06-测试与验收/M1-第37包生产输入快照.json) 内的提交号和相对路径逐项从 Git 读取原始对象。生产 70 项、历史组件 24 项，去重 88 个路径，全部摘要匹配。快照摘要为 `c6abf2d8ca800ea70fa47b2740608f7978ff31734272bc21d81cb0dc54eb559d`。
- 六帧轴含负起点和同显示毫秒的相邻帧。对 135 字节轴逐位变更，逐次重算存储摘要并保持独立轴登记，1,080 项均被拒。另以两档案、四旋转、两流号及四组时间表组合，64 项均准确重建起止、帧数、时基和覆盖刻度，含有符号极值及单帧。
- 用 d10 内存历史构造包含九种操作的 11 个事件，覆盖风险调整、撤销、场地、两条旧核对关联及待采纳扫描。递归查验返回字段只含冻结记录、元组、枚举和不可变标量，无 Timeline、矩阵、写分支、投影接口或活动授权。逐个更改操作号、逐个去掉事件共 22 项均拒绝。缺分页读取器或第二条关联对应的答案改变也均拒绝。逐次在 89 处回调取消，未得到部分结果。
- 受信会话及档案层仍须提供已核实的独立来源登记、受控读取器、对象引用、机位末回执及同一档案快照，负责核验全局操作号和写入顺序。原片重新出现后须单独核实来源。离线识别历史事件不授权重算或投影。

## 开发批次复核

1. 旧档批次 `.local/214-legacy/tmpih84z2av` 的 inventory.json 和 result.json 覆盖未声明能力、仅标签、标签与核对三类，各有引用及托管。逐阶段检查清单中旧对象的路径和摘要均保留，双开、锁交接后及重开清单无差异。六案最终分别 8/9、11/12、20/21 个对象，共 81 个。复算 24 次 DENIED、6 次 STALE 和 6 次 CONFLICT。旧能力由空档合成，清单与初提交、回执同步构造，不在已有档案上改清单。
2. 断源复测 dev-offline02.log 对应 tmp8iy052r4，结构化结果与首次开发一致。在线父进程验证引用，复制档案时不带来源映射，另存测试用索引与机位记录。父进程持写锁，独立子进程核实只读、MISSING 及旧核对空关联。41 帧、423 字节，起止 PTS 为 9,000 和 214,000，原人工切点 25,000。读回 11 个事件、3 条关联，无当前球场，变更旧核对后拒绝。开发记录显示原档及副本各 16 件一致。
3. 修订后 dev-long02.log 的两种轴与 dev-long01.log 的帧数、锚间隔、长度和对象摘要均一致。按 83 字节头、每帧 8 字节、每锚 4 字节复算长度。下表来自开发者同一进程测量，峰值为截至各阶段的进程工作集峰值，未独立测量。

|帧数|锚间隔|对象字节|建轴秒|封装秒|恢复秒|峰值字节|
|---:|---:|---:|---:|---:|---:|---:|
|432,000|120|3,470,483|0.1551394|0.0034272|0.1918591|34,902,016|
|20,000,000|1|240,000,083|8.4172960|0.2319584|10.3518923|743,567,360|

**仍待验证**　正式机位档案写入与能力声明、全局并发和故障恢复、迁移回退、跨代安装包、桌面及实片均未签收。临时档外文件只用于断源恢复试验。

## 证据摘要

开发日志位于 `.local/214-work`，旧档两份清单位于上述批次。

|文件|SHA-256|
|---|---|
|red-review02.log|`7165145505f433dff3ed662b9ddaa09c21efdbc43915c9521620af72211b1469`|
|dev03.log|`deaddf6fa03e12981380823be2fcb7393d3528c466f71f21fb4b90f3b762101e`|
|dev-offline02.log|`3e66ab03b4a5a82a5035b6170499a9eb38d8a8d6a388a1c0423874411c13c5ef`|
|dev-long02.log|`7e607a7f80f6911249412675aaf932ad0ba67d0893dd293a38e4e83a6652a420`|
|inventory.json|`1ee3a655d58c204a4c36a7e9051c71d02a6bdef0903304998b4a264878a89066`|
|result.json|`5986ebfe2a8dd844f929491ec2e1adbb4fd1d5eb323c4cdb0319df7a6defbebc`|
|[components/rl_camera_store/__init__.py](../../components/rl_camera_store/__init__.py)|`a7559a015a0cea2b7c65397e47df754a9fa9dfc6716b7b808451e416b244dc23`|
|[components/rl_camera_store/axis.py](../../components/rl_camera_store/axis.py)|`c1463fdaef12db8808c894826a6858764069bffa4d0cf45ac315d90c49bfcdf6`|
|[components/rl_camera_store/detached.py](../../components/rl_camera_store/detached.py)|`c8089c0b4ed3eda6024ad85102e762bf2e6a8eb9f9fea6e95e92b6e19e084560`|
|[tests/camera_history_compat/legacy_check.py](../../tests/camera_history_compat/legacy_check.py)|`6e1c4c39cf96d11b255c4b28ff863ca043ad53fd2af48d022cc41844261d2146`|
|[tests/camera_history_compat/long_check.py](../../tests/camera_history_compat/long_check.py)|`38ea5d0262a96a04d7e49285436a4d7f206cc4174c7ff26c8a6db725b45832d9`|
|[tests/camera_history_compat/offline_check.py](../../tests/camera_history_compat/offline_check.py)|`33175a655df2515febf1dd4a368073815dc2b4b637e0d05d80ba41b712216a69`|
|[tests/camera_history_compat/test_axis.py](../../tests/camera_history_compat/test_axis.py)|`4f34cdd0f5f8ee73e560949d43472955c6b75444cfda41580b8fd2be4a94bf26`|
|[tests/camera_history_compat/test_detached.py](../../tests/camera_history_compat/test_detached.py)|`8b75b736bdd2e012b2374b7e3cdf5749e325d4f58aeefe3bf61050fdf6857c9f`|
