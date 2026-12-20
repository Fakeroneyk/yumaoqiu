# REVIEW-216 · 机位档案代码审查

2026-12-20 · 非作者独立评审 storage_review · [TEST-216](../06-测试与验收/TEST-216-机位修订原子提交.md) · [兼容与发布要求](../06-测试与验收/TEST-214-机位档案兼容与发布.md) · [断源查阅](REVIEW-214-断源重开代码审查.md)

**初审退回 BUG-347、348。修订后通过本轮档案事务代码复审，允许独立集成和 QA。** 相对 `a5bfa9ecb83115b14eb00fb787de4d0dff0f582c` 审查十份源码。以下独立测试使用新建临时档案、合成字节和模拟的两帧检查结果。采用真实 NTFS 目录、来源及映射句柄、档案锁、提交和回执。不访问用户资料，不调用媒体工具，不重跑旧实验或整批开发测试。

## 初审退回与复核

- **BUG-347**　提交前原顺序为检查取消、检查持锁者、复核来源、发布。复核来源会重新打开多级目录并检查所有者状态。独立在 .local/216-review 下的 tmpni490kh8 中，仅当临时回执已就绪且实际核源成功，分别置取消或关闭持锁者。两次均意外发布第 2 版并返回成功。
- 修订后在核源返回时再次检查取消及持锁状态，准备请求时也再查取消。tmp9m27p7d1 重放两条路径，取消得到 DENIED/cancelled，关闭得到 UNAVAILABLE/archive。两例都只有第 0、1 版提交。准备阶段最后一次核源中取消，也没有返回可用请求。
- **BUG-348**　初版生产清单按当前目录收集核心脚本，未声明机位档案入口为必需。若检查前已少文件，两次清单仍会一致。修订后独立核算生产清单 84 项。在内存中分别隐藏机位档案入口和三个组件包的 13 项源码，14 种缺项均明确拒绝。没有删除实际文件。
- **BUG-345、346**　开发先修订长路径判断，断源样例复制验证使用受控原生路径并断言 11 个档案文件。旧的同号查证未验证外层版本，red-retry01.log 保留反例。本次独立确认原请求以错误外层基准提交时拒绝，以原基准重试只得原回执。

## 独立合成核验

1. tmpmydfqd73 手工构造首提交、清单和第 0 版回执。无能力、仅标签、标签与核对三类分别按引用和托管正常入库。再次以新能力选项打开，原录像可列出，机位历史、准备、写入、查证共 24 次均拒绝。每个引用档 8 件、托管档 9 件，全部文件名与内容摘要保持不变。
2. tmppvj_7u75 使用两端，先确认只读端拒绝准备与保存，再确认其可读取已发布事件及回执。错片、用原请求摘要跨命令查询、借标签操作号查机位均冲突。插入标签修订后旧全局版本读取过期，精确请求仍可查证和幂等重试，机位链不重复。准备后旋转从 0 改为 90 度，拒绝写入并保持第 1 版。
3. 在同批另一份档案中，仅在回执改名时模拟磁盘满。写者得到 NO_SPACE，提交已可见。只读端查证失败且未补单，写者重新查证后才出现末回执。重试原请求仍返回第 2 版。另由源码检查四个对象发布阶段的强退、磁盘满和未签收对象损坏用例。强退限于新建隔离测试子进程，开发试验不代表真实掉电耐久性。

## 权限、恢复及未过项

- 新能力只在新建时显式声明。格式 5 复用单写者、全局父摘要和操作号空间，另核每片的前版、前摘要、索引引用、事件摘要和基准。已有对象须核对真实内容，有冲突时不得覆盖。仅持锁写者可在完整复验机位历史后补末回执。
- 列表刷新只核对象身份、长度、事件外层和链条。打开机位历史、命中机位查证、继续写入或修复末回执时再复验所需轴及修订。列表可见不代表已授权使用标定。旧 d10 记录和新关联分开。断源查阅只给历史读出。
- 当前可信核心按次重新核验来源、指纹、展示方向和时间轴。实际生产主机仍须验证会话、持有人及人工授权，不能把核心方法直接暴露给渲染层。超出单对象上限的请求会被拒绝。大扫描分块、正式主机与 UI、跨进程断源重开、迁移回退、旧安装版本遇新档、正式整包和真实录像均不在本次签收范围。

## 开发回归与代码摘要

开发 dev02.log 的 31 项已过，随后独立复核提出上述两项退回。新增 4 项先全部失败，修订后 4/4。最终 dev03.log 中 Boundaries、CameraFaults、Transactions 分别为 tmpft_fvlrs、tmpg03_l543、tmpmz0gw4aw，共 35/35，无跳过。日志位于 .local/216-work。另见同目录 core01、sources01 的首轮失败及 core02、sources02 的通过记录。本审查未独立执行这些组。

|文件或工程相对路径|SHA-256|
|---|---|
|red-review01.log|`45306ab98d9fa92f4e65398660c5c01c48582c5d5ec136dbc9c42e02a6a66dd5`|
|review-fix01.log|`962340bcd575c497b40d0dc06c6d1b4cb7faba46dc4512085c6260458eef7ba6`|
|dev03.log|`6ae363ae7b6f1dc4b18663ff129612393bf9acafee1d9b121feda7984194647d`|
|[tests/camera_archive/fixtures.py](../../tests/camera_archive/fixtures.py)|`8a54225cdda6bfb14f6e66503cbb815e37806a561b8202472bfe303ce3095a59`|
|[tests/camera_archive/test_boundaries.py](../../tests/camera_archive/test_boundaries.py)|`3d0118e85fb9153770225f4ba5f6bbac2fa1337d12b229b6349c9c98c07df215`|
|[tests/camera_archive/test_faults.py](../../tests/camera_archive/test_faults.py)|`fcfa5653e3e4d06aea5c73e2dd5e5db074112cdf6b924b2fb5de8ad101484520`|
|[tests/camera_archive/test_transactions.py](../../tests/camera_archive/test_transactions.py)|`f0bf93b4efab8dc5e21ec2576620b76a376289723a85eeae0b6d2ee72687f50d`|
|[src/core/rl_camera_archive.py](../../src/core/rl_camera_archive.py)|`e34225dd04218d7d27387655ad6dfd87ee7833681a0d731de0133049d63a0285`|
|[src/core/rl_archive.py](../../src/core/rl_archive.py)|`f055e4a6d8edb896112025206b5fff3088a792162403c5625c3eb7ae665341e4`|
|[src/core/rl_library.py](../../src/core/rl_library.py)|`4f6e14e2c5768db670b3570056cec9a0c750d4bd39a6f2ff03ca6c63d1664dfd`|
|[src/core/rl_sources.py](../../src/core/rl_sources.py)|`11cb4ff8da7d6d0649b4c2886c79841a624fe559e88b0e86c3e29f33a141638a`|
|[src/core/rl_inspection.py](../../src/core/rl_inspection.py)|`ce84a25b04d737f4e20d66362f6d3091a87c1f12730d54f79239d5a131b299f6`|
|[build-support/production_inputs.py](../../build-support/production_inputs.py)|`e4819b8b4770ed61591ff7b932ae8c2ce07bc19ca01abb5ae1d6452faaacf49e`|
