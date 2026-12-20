# REVIEW-210 · 曝光与机位变化代码审查

2026-12-20 · 非作者独立评审 storage_review · [TEST-200D](../06-测试与验收/TEST-200D-曝光模糊与切镜区分.md) · [连续传输](../07-算法实验/EXP-024.md) · [复杂机位基线](../07-算法实验/EXP-025B.md)

**通过 EXP-026 合成对照代码复审，允许进入独立集成与 QA。** 仅核查代码、开发日志及合成批次的结构化证据。使用独立内存程序复算，无媒体访问、生成或解码。留出组仍有错误和拒判，不能批准生产接入、自动稳定、旧校准沿用或真实录像精度。

## 冻结与隔离

- 复核两套生成器。开发组 18 种条件各做原向、旋转及正逆顺序。新组更换投影、场地与运动参数，16 组条件各做正反顺序。画面在父进程按来源坐标、裁切重合、曝光查表、另一路窗口求和核验，变更标签、顺序或像素有拒绝测试。同组换向共享底图，32 对不等于 32 个独立场馆。
- 判别器只接收前后画面。对原判为 cut 或 lines 的提议检查双向配准、分布范围和双尺度相关性。平移要满足互逆误差和细尺度改善。几何接近不动时，冲突降至 unknown，仍需复核。场线冲突另验暗到亮的增益、截顶、像素一致率和剩余线条。其余首轮类型原样返回。
- 原始进程工作目录限定四个核对摘要的脚本。配对流只传宽高与两帧，逐片重新启动的 RGB3 会话只提供显示画面及协议字段。逐片来源、旧结果与真值留在控制侧。两个块长均封存后才汇总计分。配对明细另由终报绑定两个摘要，不能单凭 seal.json 复核配对。
- dev02 的 tmpa0mam6i4 在隔离进程首次求中位数时被禁止读取依赖，未落配对输出及完成凭据。red04.log 保留同类负例。dev03 在安装原审计钩子前，以两个常数预加载 NumPy 中位数依赖，单测又确认安装后打开文件失败。dev-units03.log 记录开发 31/31。比对 dev02、dev03 计划，变更仅涉及 rgb26.py、test_proof.py、pairs.py。判别器及 104 对真值摘要保持一致。
- 逐片会话继承管道取消。配对比较在主线程等待 communicate，超时 90 秒，取消可延至该步结束并留下配对原始输出。下一次取消检查阻断后续阶段。该实验不证明配对取消延迟达到交互要求。

## 独立复算

按原始顺序核对 controls.json、pairs.jsonl 的双帧摘要、宽高和标签，再查终报逐条结果。72 对开发真值去掉前缀后与 dev01 一致。32 对新组有 16 组无向摘要对，与开发组没有共用画面摘要。

- dev01 的 4 次饱和误报场线、12 次移机错报硬切均可复算。red03.log 有 16 个失败及一个接口缺失。dev03 的 4 次饱和全部改为拒判，12 次移机均改为 pan。开发组外观 24 对中 8 对无候选、16 对拒判。移机 28、切换 8、场线 4、遮挡 4 均命中预期类型。无纹理 4 对按预期拒判。
- 新组 32 对中 24 对符合，2 对拒判，2 对误报，4 对错类。外观 8 对中 4 对无候选，04、20 拒判，27、30 误报 fade。换线 00、16 和移机 08、24 均错报 cut。其余换线 6、移机 6 和切换 8 符合预期。编号取 holdout-held 后缀。单对不能证明持续渐变或平移。
- 对两种块长分别复算每帧 RGB3 累计链、接收字节和每片观察摘要，再对照 024 与 025B 集成批同块长的来源、逐帧记录及所有首轮特征。每轮 852 帧、825 对。变化清单按片名和帧号对齐，只有 combo 两条的第 10、27 帧由 cut 转 unknown。两处时间按展示轴每条共 10,000 刻度。没有把待核计成正确。两批的归一化结果、校准检查和计分与 dev01 一致。
- 复杂片的可见突变命中 4/4，全域 4/10，遮挡内 6 处仍未命中。4 条遮挡均覆盖 [13,20)，共 136,000 刻度。2 条往返平移均为 [7,12) 和 [20,22)，共 68,000 刻度。旧 15 条保留 10 个点及平移、渐变、遮挡区间。缺稳定批准时 852 帧均拒绝，复杂片危险区未覆盖、旧锚跨界、最近清晰锚跨界均为空。故意授予稳定声明的无变化对照可放行。
- 两阶段分别记录 65.312、64.781 秒，作业提交峰值 826,986,496 和 826,384,384 字节。每阶段显式启动 27 个 FFmpeg、135 个 FFprobe 和 27 个检测进程。状态统计含其他作业成员，不据此推定额外解码。批次目录文件逻辑长度合计 1,426,641 字节，含四个隔离脚本。未独立重测资源。

## 复核索引

开发记录为 `.local/026-work/dev03.log`，合成批次 `.local/exp026/tmpj80yb_ln`。仅引用脱敏标识。

|文件|SHA-256|
|---|---|
|plan.json|`c0981ffc76731e934bdf019e53c1cf1a7b69844f8a57add87e22ef4ca1b5e1cd`|
|controls.json|`657f9552ebf4ce7de38d2c450c3dd8f0502d9c4a0ad49f9889a496b9ce0d7043`|
|pairs.jsonl|`1bb088496af85ae1873fbd0021126aa32917349c4d246d13c59dc3180f41003c`|
|seal.json|`1b11a44e8b0d1734f94d4845ce9dc77c771ac7aa923545e1ba75f44b9f3ff678`|
|verified.json|`41fbf2185572ad3adc704f35dc1e8804824843973048ba0477fc1316bafeeb45`|
|metrics.json|`c59cfd81af982b06445c438907165dd0e3c9c7d87cf99bbd6d568fe822a001fa`|
|[controls.py](../../experiments/exp026/controls.py)|`77a121e57cf1a3c03af803a3fb823d97afbb016e27c8d4f84fdda112cc8f9a86`|
|[holdout.py](../../experiments/exp026/holdout.py)|`76e2597c2cccdd829967652f947d9df578c2781fe8c75f7527bd4cbbbb1ac720`|
|[pairs.py](../../experiments/exp026/pairs.py)|`40d4cb38484db6c64560f7fb5676a22a225e8aa3dad51b4038984fd55ed57114`|
|[photometry.py](../../experiments/exp026/photometry.py)|`236cd5128da4e0ed766cdeed94c6e441c01fa8b47a5dcded994e1c37f4078d9c`|
|[receipts.py](../../experiments/exp026/receipts.py)|`e9f74200fb44003073a0ec10b0158cfbe63e7eab501e800fdf108b050ea9bb14`|
|[references.py](../../experiments/exp026/references.py)|`88dd5c3ed09f0567f892368149642fd02c3ed28a92cd9829d61ff4428aaf55c9`|
|[rgb26.py](../../experiments/exp026/rgb26.py)|`2eab136f7b91a1404281ba03ab013f3b4ec6951b175c9e2cea46d5011bf97039`|
|[scan.py](../../experiments/exp026/scan.py)|`c2e534aed121e3379cd3f8ea0f780dd11ad28f647d55e7035497768c6d7e5e58`|
|[test_controls.py](../../experiments/exp026/test_controls.py)|`5e74ff01499b5df7db71c4f9b692f5a51b37fb947a506f7ed667cfc48d8645cc`|
|[test_holdout.py](../../experiments/exp026/test_holdout.py)|`0d8d8d23553c9ad02e1f9c668ccfd010c43e76b72d6f687cc7a9c5f96c7a62e5`|
|[test_photometry.py](../../experiments/exp026/test_photometry.py)|`4420e356fb4a4609dfd703461da796ee1ef5c8eeb5391743b37cb974d9b6f885`|
|[test_proof.py](../../experiments/exp026/test_proof.py)|`65b4441f6999c8cd35a024092c0c4ae5b6c33b402fdb798556071485c7ae70cc`|
|[test_receipts.py](../../experiments/exp026/test_receipts.py)|`d6d1f9de1784c1cc8769e6ec0cf58c7ba0c49c142f6873e86f51e15b8a6d08e6`|
|[test_recovery.py](../../experiments/exp026/test_recovery.py)|`d707d73f7e0bd21fc3a2c7ce598dfaf60dce1fb4b239464bbc23e990a959eabf`|
|[test_scan.py](../../experiments/exp026/test_scan.py)|`a347b44ab6c688068e0e37a3f1b2cefaff67f98512104564c120e9163df8e04f`|
