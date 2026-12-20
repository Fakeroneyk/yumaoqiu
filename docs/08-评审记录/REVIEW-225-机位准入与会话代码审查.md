# REVIEW-225 · 机位准入与会话代码审查

2026-12-21 · 独立非作者 storage_review · 基线 `24e2fc1ab90ea9d96e04715215cbce910526eef7` · [TEST-225](../06-测试与验收/TEST-225-机位写入者与人工确认.md) · [TEST-225A](../06-测试与验收/TEST-225A-机位准入与会话归属.md)

**初审退回 BUG-370、371。修订后同意 M1.74、M1.75 的核心内部准入与会话准备进入集成。** 本次复核实现、开发证据和独立内存反例。未启动桌面、解码、正式服务或整批测试，未读取用户资料或合成档案正文。集成结果和独立验收须另签。

## 初审反例与修复核对

1. **BUG-370，文件检查期间到期。** 在内存中使用真实 ImportSession、CameraSession 及 Archive 的交付上下文，替代底层准入、媒体准备和后继探测。时钟从 0 启动，到最后一次 camera_current 才推进至 120 秒。初版已在探测前查过时钟，仍交付了替身字节。开发在隔离合成档案上保留原探测，在其返回时推进时钟，`tmp_kqajowz` 的准入和准备两项均漏拒。修订后，档案锁覆盖最后一次后继查询、取消回调、时钟复核及交付。最后一次回调之后再次检查关档、写锁、内存版本，准入还检查当前票据。取连接锁时不再调用外部回调。
2. **BUG-371，复制后沿用原件凭据。** 初版中浅复制连接后，副本可使用原件的票据，原件反而被拒绝。另以真实 Archive 和 Intent 替代底层重放、磁盘探测及核源准备，证实复制档案之后，两份实例可各自消费同一票据，另一次在原件关闭后副本仍能准备。开发在同批次复现两类对象浅复制未拒绝。深复制原本受锁对象限制。修订后 Archive 与 ImportSession 均明确拒绝浅复制和深复制。
3. **独立复验。** 沿用内存替身，两个实例类型各试浅复制和深复制共 4 项，全部抛 TypeError，原件均可成功准备一次，再用被拒。准入和准备两个交付点各试 −1、119.999、120、1200 秒共 8 项，均仅 119.999 成功。另在最终时钟回调分别触发会话取消、关档、全局版本推进共 3 项，依次返回 DENIED、DENIED、STALE，未发生死锁。三组共 15 项，归属与交付代码为真实实现，内存替身不验证文件系统和视频内容。

## 代码及证据边界

- **A01、A02。** 只接受已打开、持写锁、有机位能力、全局版本一致的档案。先核提交、回执和登记片，再查所选片头并重放历史。缺回执或坏轴均不能降级为无记录，准入不负责初始化及修复。准备前按对象身份消费档案凭据，复核链尾版本与摘要、片头及九类动作的精确类型。核源与时间轴检查复用原准备路径。内部准备只返回规范请求字节，未调用保存或发布。
- **A03。** 每连接一份持有人状态，绑定原档案实例和 Thread 对象，新申请替换旧凭据。错连接、错线程或凭据副本不能消费原持有人的有效票。普通命令含状态查询会撤权，活动准备排空前命令报忙。样片、已发出的文件选择或活动工作线程排斥申请。取消和关闭经撤权标志通知，等待完成事件在连接锁外进行，原工作线程不会等待自己。会话从首次申领计 120 秒，等于期限即失效，受控时钟倒退亦拒绝。
- **A04。** 核对 `red03.log` 中 B 片更新和关档后仍交付的两次失败，以及 `review01.log` 中已取消的选择操作号获准的一次失败。BUG-368 的回归分别在准备后、最终回调内换版或关档，均应拒绝。BUG-369 的回归用受控选择器元数据与实际选择、撤销路径，核对已发操作号由连接的 issued 集合拒绝。对已持久化操作号另有原档案判重。外部协议仍只接受 camera.history。开发测试经内存输入输出调用真实 serve，拒绝四类外部写命令后仍可查询。
- **A05。** 准入测试在持锁期间排除独占租约文件，比对其余文件清单。会话测试在关闭后比对清单。B 片独立标签测试只允许多出标签对象及对应提交与回执，原文件必须保留。双会话与独立读者覆盖代码归属边界，未验证真实双窗写入。来源与实际观察范围、扫描候选来源、人工确认、发布前撤权、丢答查证及真实双窗分别留给 M1.76–81。未签署 M1.68 汇总、迁移、实片、新包或发布。

## 冻结输入与开发日志复算

独立列举 src、build-support、八个组件包与两个单文件组件。以相对路径和文件 SHA-256 建表，按键排序、紧凑 JSON、UTF-8 取 SHA-256。生产 91 项为 `5e204e978a6340c949d8e5f7411882b6b8aaaf6fac6f5dd3b147a3ae06629562`，本次 10 项为 `6f7988f5fb40b2a97322597b7413077429cff3f4cad0c27ff6bd6f48f01707e3`。

|相对路径|SHA-256|
|---|---|
|[build-support/production_inputs.py](../../build-support/production_inputs.py)|`bed1c3a949abbe7eb75aab804cf812a9b4d327ea2c1531fe60bc2b52ffda4646`|
|[src/core/main.py](../../src/core/main.py)|`d9d9567327b917927e1dfa12e6eab9eacbf8bd7895bd73b684881467717c8aa2`|
|[src/core/rl_archive.py](../../src/core/rl_archive.py)|`87c57011e7559e781aa8a1458abcc71beb06e62e27d2cefdf30268feae2b2d88`|
|[src/core/rl_camera_archive.py](../../src/core/rl_camera_archive.py)|`e5e036d3ca277cc248d1360b68c0ae501d9f93c385be0a6f9afbd1821ec3ec38`|
|[src/core/rl_camera_session.py](../../src/core/rl_camera_session.py)|`c76daa2adc15b0ce8359d8aa77b4d6ee334fc1faaf7d63033391a6074f07fe96`|
|[src/core/rl_imports.py](../../src/core/rl_imports.py)|`b0f6d88a533e0ebb88acbece9617e6e7b1b34d08191116481fe8f765a0680abe`|
|[tests/camera_archive/test_admission.py](../../tests/camera_archive/test_admission.py)|`1edc92d3b8c11a362482da50a4d63df6f538e9993d5a00826a88422207046a16`|
|[tests/camera_archive/test_camera_session.py](../../tests/camera_archive/test_camera_session.py)|`c973fb5843d3afaeb8d8a19d0a1efed7e3ce35fe749f75a0e2fdf688a90c2eda`|
|[tests/camera_archive/test_delivery.py](../../tests/camera_archive/test_delivery.py)|`5f8e32ab03c91aa33f3cc6005dddb752da142661ce8931a289cb6f00e8ff9cdb`|
|[tests/sample_pipe/test_inputs.py](../../tests/sample_pipe/test_inputs.py)|`6379bdc6d517e720819f0484b62d0f45b4bfc8dd3f6ea045a6a25dd64331caa6`|

逐项核对开发日志中不重复的通过用例、运行总数和终态，共 42 项。交付两项含上述浅复制和截止时刻的子用例。批次分别为 `tmpfu3b__vf`、`tmp0bnrv7ia` 与 `tmpi2d0_sjl`、`tmpx923xfyc`，清单另计。

|.local/225-work 下的开发日志|通过|SHA-256|
|---|---:|---|
|target-dev03.log|14/14|`1e17e771473724372b71507a4453f54702cddf0489461ba39794d2646fd0c67a`|
|session-dev03.log|22/22|`b3a046f09e7527010b686803f912ca928deb74eb707c5462c05699d3895d849c`|
|delivery-dev03.log|2/2|`bc4ded166637575bfb0c50c3029b164c5c74152899070eb63135f4e4634371e7`|
|inventory-dev03.log|4/4|`21020ce4c5bb731625edf898b41acc92e6c71bfafee5aa0e6e8e44ccbb15bce6`|

独立代码评审签署 · storage_review · 2026-12-21
