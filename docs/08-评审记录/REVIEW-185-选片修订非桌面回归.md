# REVIEW-185 · 选片修订非桌面回归

2026-12-20 · 非作者独立复核 storage_review · [TEST-181](../06-测试与验收/TEST-181-选片后同长度改写.md) · [选片保护](REVIEW-182-选片变化保护.md) · [核心复算](REVIEW-184-选片变更核心复算.md)

**第 37 包 `ddadca0cf491` 非桌面复验通过，60/60 组命令退出成功。首轮 59/60 保持退回。** 两轮各有 12 项条件跳过。未运行回归、启动窗口或读取视频。本次签署限已有非桌面证据，不涉及桌面、实片和发布。

## 证据边界

分别按 [生产清单](../../build-support/production_inputs.py) 和 [测试入口](../../tools/test_m0.py) 重建工作树的 70 个生产输入与 139 个测试及脚本输入，逐件计算摘要。两份终态报告均与工作树一致，desktop 为假。复核包内 32 件文件和清单，清单 SHA-256 为 `f51a7ec48257d490a4d9ba73eceab1a9871947480c721f70e386c6082da7309a`。逐组核对顺序、退出码、120 份日志、两份控制台和 12 份下级报告。时长按各组记录求和。

|项目|首轮 tmpnf4y1vwn|复验 tmpd5dn7wqr|
|---|---|---|
|终态及分组耗时|failed，386.800 秒|pass，357.856 秒|
|result.json|`9a4a954e86d5699c95a9c7b9ec96b775aee402486932d29b0f5fc83bf979c744`|`3f26534582911e6b044a6a390f47580f4e1c3c2362d6283e950e83aa35ea3e9a`|
|控制台|`2d7622c8e91a95715fcbef9bf6c001e08d166101fb8d9bde98fcc8e0a52b430e`|`c792a4c500ece71e5cbbf924927e59e99da6a3163c3360b9bb03e07ce950217f`|
|core-source.log|`846d4545943fd3ffaf402d1fa58b213cdd38eb69353d575085e25ea035f8c0ab`|`c5f683918d2b6a21f94217e37180fbf9961b47edf2784dad63638b84b3ae9ae7`|

## 首轮失败与复验

首轮唯一非零组 core-source 共 37 个方法。[test_pin_desktop](../../tests/core/test_pin_desktop.py) 的 test_conflicting_ancestor 在 file，test_delete_access_first 在 ancestor、folder、file 共四次本应收到 blocked，另 test_held_and_released 本应收到 held。五处均先收到 InvalidDataException，涉及三个方法。最后一处日志未注明模式。不能从异常类型独立断定具体系统调用。结合 [PickerFiles](../../src/desktop/PickerFiles.cs) 在固定盘判定失败会先于目录固定抛出此异常，与 TEST-181 所记设备查询权限差异相符。本次未复做设备查询。

复验 37 个方法全部通过，三个方法均明确记录 ok。两轮打包核心另跑 16 个方法通过。两轮条件跳过均为隐私硬链接和联接 2 项、启动桌面测试 03–09 共 7 项、导入链接 1 项、重连来源的文件链接及父目录链接 2 项。没有将跳过项计入实测通过。

## 导入和重连

- 两轮 ingest 分别为 `tmp7b2mo48_` 与 `tmp9z8nlxfl`。40 个方法中 39 个通过、1 个条件跳过。复核六份输入和两项工具摘要。原选片后改写、固定七项同值、变化记录格式及文件号、无记录不得授权、持有句柄和发布前复查、已有指纹重连均明确成功。两轮报告摘要均为 `d308bebe177347db56a576e4c0e89ca2203083f5dbfe613282da8b969ea06c0e`。
- 两轮导入会话 14 项、打包管道 3 项、普通界面 39 项通过，含无法核验时保留旧列表并清除选择。打包导入 `wire-j9rjmwav` 与 `wire-oajm_c_o` 均依次为取消、托管新增、引用重复、引用新增。日志没有附下级报告摘要，另按目录、包号、清单、脚本和逐案完整记录核实。两份报告摘要为 `45bcaa8bc76462457a6ad8cc1e32e6f3f2faaa4c70368e7eed3aac05a295c728` 和 `a4330036ab5c38f872a3de7b35b6dc2647dd9e0be924d353302784edb889524b`。
- 重连核心每轮 15 项通过，来源 12 项含 2 项跳过。打包重连 `wire-sai1jeq6`、`wire-grbsrvz0` 均记录新增、核实、失联、拒绝变化、取消、再拒绝变化、重连、两次核实。报告摘要均为 `0f1af5500c737cc2ff8a3624a07f77986fcb197434f7d188e9ec14c796068c65`。来源宿主 `tmp8ajd7yi2`、`tmp3s8p3qcb` 编译和运行均退出 0，各 1616 项。宿主报告的 build 字段是编译退出码。
- 另查两轮核对宿主各 2325 项，核对管道 `pipe-lnz447d3` 与 `pipe-vhlt73_m` 各记录 18 次进程运行、18 页、宿主提交 2、4、44。均为常规路径，未启用 transfer。

复算程序留在本机 `.local/185-audit/audit.py`，摘要 `49c909f9599e1ac8e6cdbce7838691767c4ee5857c434dac8d1245172424854a`。
