# REVIEW-047 · M1 续拷空间与断点保护

## 2026-12-19 首轮 · 驳回 9458e887105c

独立代码复核人 space_review。范围为 TASK-109A 中 BUG-089 涉及的核心、协议与合成回归，依据 [导入契约](../03-技术设计/手动导入.md) 和 [a02、a06、a10](../06-测试与验收/TEST-109A-手动导入.md)。对照 47f5b0f，核对 34 项构建输入及清单，重新验证包内成员和摘要。仅使用本机自建合成文件，不打开原片、实片档案或窗口。此次不做桌面集成、独立功能验收或 a12 签署。

### 证据

|对象|SHA-256|
|---|---|
|9458e887105c 清单|0a2312a94e2afa8503c7a61e5cbf411b9c6f2f382357c4b26c66b2f50b8cfc5f|
|rl_ingest.py|64d9e31038136c887ed09bff9aff902c754b9d9e1a4437a341ac06dc26926601|
|rl_imports.py|5fd648e9646cf81dddb9b5173fc87cb351deedbb78a9d17d99bd3688c0917502|
|tests/ingest/check.py|36aafc5eaa37bc25c2d246ffd2ac375c3229158a6be19711eb4bfe970c1023c2|
|tests/imports/test_service.py|9e49e0186474a1485d1b093b77a274560f6b21d1383967c4d6afcf466b0bd492|
|tests/space/check.py|7da5015e5bb0b12e284e0d753d9cdde061e1095011e6517007999af96e92d143|
|tests/space/ui.cjs|ee68febdd100f85a0767aaa6ba4036f6dd55e9c2184e8247dea3b2bdbef94470|

- 准备回复新增安全整数 copyBytes，越界、布尔、浮点和缺失值均不能授予选择票。导入命令字段仍严格匹配，页面无权提交断点、偏移或估算值。已选文件在真正导入时重复核验身份。暂存目录及文件检查保留重解析点、硬链接、按句柄核验和长路径边界。预估只读，实际恢复重新检查分块、全文和空间。
- 复核开发记录 .local/space-regression/run-o02vzqoc/report.json，摘要 f463704b562ffbdb4e23a116e31eff18063f129bbd33c0ee7f85356bc8cfe458。逐项核对 7 份子记录及 [初测](../06-测试与验收/BUG-089-初测.json)。输入余量、既有量、核心终态、实际复制量、重开数及暂存量一致。3 个界面与核心决策冲突均消失。脚本调用实际 ImportSession 和页面脚本，余量、页面 DOM 与消息转发由驱动控制。
- 独立试验使用 8,391,155 字节合成 MP4，实际 4 MiB 块、FFprobe 和 FFmpeg、文件输入输出、校验、恢复与发布交接回调。替代等待与剩余空间读数。正常、边界、短写、未记账、空间差 1 字节、结构异常、内容或校验值变化 18 例均符合要求，第 19 例失败。

### 未通过的反例

1. 对应校验文件实际后缀为 `.BLOCKS` 时，预估直接用小写名打开，NTFS 在当前目录可不区分大小写，正常抵扣了 4,194,304 字节。真正导入却按精确目录项判断校验文件缺失，立即隔离并报 partial。实际估计 4,196,851 字节，与保守整片 8,391,155 字节不同。建议预估与实际导入共用精确名称判据。
2. 对应隔离标记实际后缀为 `.part.INVALID` 时，按区分大小写的集合筛选误认未隔离。完好内容被续写，交接回调成功后标记对应的临时件被清理。损坏内容则创建隔离标记失败，回报 archive。小写标记两例均正确保留旧候选并另建。应保守排除不同大小写的隔离标记，确保估计与恢复一致。仅在独立合成目录复现，原始合成来源全文未变。

本机复现命令分别为 `python -I -B -X utf8 -W error .local/047/review.py` 和 `python -I -B -X utf8 -W error .local/047/marker.py`，两者首轮均按预期断言退出 1。后续复核须保留首轮脚本和结果，绑定新清单与修复版本复跑。

|脚本|脚本 SHA-256|.local/047 下目录|report.json SHA-256|
|---|---|---|---|
|review.py|b82c7d706145f0ede78513e0655528fa57b417e7ed11a9ca4e3d2fede8b67d12|tmpg36e87_f|16332409cb63d81e0b2b6365133cf07d44d93d8ccdf4a667a03cad31270b60c5|
|marker.py|9b8ba8ac05ae893a83495a1c8367346c7082f62355b362bfac914e2f0876fa0e|tmphhdttwv8|2de91ed402d2e65b35c49a425f2dcd74fc244d87b6d37b84d9c1ce6941c62e45|

## 2026-12-19 第二轮 · d9aa2e767c4c 核心准入集成

space_review 复审 BUG-089 和 BUG-091，保留首轮反例及驳回。新清单 SHA-256 为 `945c2c23366151f2404f468910c51b6b793d4336aeeea080ec5f70ebd77e5392`。执行前后核对包内文件及 34 项构建输入，与首轮相比只有 rl_ingest.py 的构建输入摘要改变。

- 预估和恢复均经 _has_proof 使用实际目录项精确匹配规范名称。_part 以大小写折叠后的隔离标记集合排除旧候选。仍按原规则严格验证来源、断点形态、前缀、校验值和完整内容，未扩大授权。
- 开发负例 tmp0upvtlcm 包含原三个失败断言。相同摄取测试源码在修复后 tmplj6f_18c 对应两项通过，tmpybul2dti 含链接的 35/35 通过，无跳过。后者结果摘要 `4b9fa3f264d4b7884005e237411e94e277a2fc6d201c3b5255b1424d823dcac5`。
- 复核增强后的 tests/space/check.py。已明确校验续拷前必须存在 64 MiB 候选。逐项对照初测和 run-2g_sw9_5 的 7 份子记录，含来源估算、空间边界、核心终态、实际复制量及重开数。全部一致决策，报告摘要 `5b0e32e047156ca16ebd05a9a6e4f7f57885b0e2d13f525ee63eec61fa927a66`。
- 独立复验原两份脚本只改包号、清单和摄取源码摘要。原 19/19 和 4/4 通过。额外 6 例对隔离标记整名分别用小写、混合大小写和大写，各含完整及损坏前缀。每次重新建件，旧候选、凭证和标记的内容摘要与最后写入时间均未变。合成源全文不变。

|变更项|SHA-256|
|---|---|
|src/core/rl_ingest.py|7b019974b34cbf8de2e85c1e863a7260d986fd3e5c79bd111d6af4a0327e1f4e|
|tests/ingest/check.py|effaaad2285917322079ee34c854b0ea4f2e576f1568ea83d7282abca8e5e362|
|tests/space/check.py|858c35670caef319e5f3d92ff26c371b40058c692390c7528546f5b765c0ae39|

在项目根使用 `python -I -B -X utf8 -W error` 依次执行 .local/047 下各脚本。复验沿用首轮合成边界与发布交接范围。

|脚本|脚本 SHA-256|.local/047 下目录|report.json SHA-256|
|---|---|---|---|
|review_r2.py|2c5a8616cad061113a297b68559e470459f8f03f6aafcec03dca121c0f2632fd|tmp2h91glv9|b47aa38f7392840f4057f6800419418bf5e91591fc3e0ec3151109d73050ec99|
|marker_r2.py|6ac164eb5db21018f105b0ee1bdbf7bc498d7ccd0733ca8fa81734fb4a8b6070|tmphoh2zajk|20893a8d2466603cec529e1456734bb9b6bd5b7f846602f2a1c7c3ab0d9d17b2|
|mixed_r2.py|47280fff128719517a0a31b003e7f7da4e4f290fa8c99c7aa95f8f0ba8f6a6bc|tmprj2t1pbo|2d568dc2a4793c2cd7d02b6e752779fefb2e9017963c3e29c1a47e64702d9270|

结论为 d9aa2e767c4c 的续拷核心及本次回归脚本可进入正式集成。宿主、桌面、独立功能 QA 和实片仍须另验。
