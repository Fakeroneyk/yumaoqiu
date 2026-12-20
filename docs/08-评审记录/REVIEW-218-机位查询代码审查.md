# REVIEW-218 · 机位查询代码审查

2026-12-20 · 非作者独立评审 storage_review · [TEST-218A](../06-测试与验收/TEST-218A-主机只读机位分页.md) · [主机授权第一组](../06-测试与验收/TEST-218-机位历史与主机授权.md)

**初审退回 BUG-350、351。修订后通过源码服务只读分页代码复审，可进入独立集成与 QA。** 相对 `c5b649c2146b78e342ba7981b931cf886b0ee0e4` 审查下列十份源码。独立反例使用内存中的真实历史组件、线程、协议及可控读者。未接触用户档案、实片或既有长轴，未启动媒体工具、旧包、整套服务测试或桌面。

## 退回及复测

- **BUG-350**　原实现取出终态后先判定截止和取消，再做一次版本探测，返回前不再检查。独立在探测期间分别让时钟到达第 120 秒、置取消、关闭会话，三次均拿到旧页。修订后只返回 UNAVAILABLE/timeout、cancelled、DENIED。另做 10 次探测期间换片，原任务均拒绝，新任务各领取一次，第二次查询均拒绝。代码同时比对原线程及停止信号对象，保留原任务截止时间。
- **BUG-351**　原实现未覆盖线程构造期间的 RuntimeError 和启动期间的 OSError。独立复现两例首答 UNAVAILABLE，随后查询进度都抛 TypeError，后一例关闭时还会等待未启动的线程并抛 RuntimeError。修订后首答失败，轮询拒绝，可以正常关闭。再让真实线程启动后才报告失败，共 10 次均已回收并能改查下一任务。模拟普通导入完成后才报告启动错误，原成功答复及后续查证均保留，提交计数为 1。
- **BUG-349**　开发者已将长路径档案对象的测试定位改用受控原生路径。复核测试代码和开发结果，未独立重跑原失败现场。

## 只读、分页和披露

1. 在内存中生成 45 个本片事件，包含旧核对关联、标定、撤除、人工改切与撤销、已采用和未决的扫描。对七种视图分别使用 1 至 20 行的页长，包含末页及空页，共 993 页。拼接顺序、总数和每页数量一致。三种错误父事件拒绝。帧 2 和 3 分别保留字符串 0 和 1，排他域尾用 null 表示。
2. 给场名、检测器名和事件标识加入可识别测试文本。上述所有页面均未透出这些文本、参数、矩阵、平面或内容摘要。单页数据对象用默认 JSON 序列化最长 3,093 字节，仅为本组样本观察。大集合只输出数量和当前子页。历史关联与场地撤除使用标定修订号。保留标定记录不赋予投影或回放权限。
3. 服务先握手再接收查询。查询在既有档案的工作线程中按完整回执要求读取，无初始化、补写或来源核验路径。初始 archive.status 仍沿用原恢复行为。旧档无能力、新档未录入、正常记录分开，错片、损坏、版本过期走失败分支。完成时与取结果时查相邻的新提交。末次检查后出现的提交由下次刷新处理。
4. 仅沿用单命令读者、至多一个工作线程的调度方式。截止为协作式，存储调用阻塞时无法保证线程恰在第 120 秒退出。终态交付前重新验时限。轮询不重放全档案。生产输入独立复算 85 项，排序紧凑 JSON 的 SHA-256 为 `16d8bdd0f95cb5cf0e1e3993e5fc01e88ace5fcabea5e54a9933f04bcf6e2682`。

## 开发记录与边界

dev02.log 22 项通过后仍有上述遗漏。开发分别保留 terminal-before、start-before 的失败记录。修订后的 dev03.log 批次 tmpag6i88lw 为 30/30，无跳过。开发 large01.log 记录修订前合成 2,000 万帧轴为 160,666,751 字节，首答、取消、完整查询、关闭耗时分别为 4、53、15,791、48 毫秒。该读数限于原开发运行，不能替代修订后的独立跨进程核验。

本次不签署 C# 主机适配、界面、写入授权、超限扫描分块、档案升级回退、真实媒体或安装包。完整跨进程复跑、生产回归与独立 QA 另验。开发日志位于 .local/218-work。

|文件或工程相对路径|SHA-256|
|---|---|
|terminal-before.log|`8a93c93e3b0e35962076d0a453b42ebe0d5e521434ef56e151be1c8ed1895821`|
|start-before.log|`9ffb6a6d8c8d3ad0ec16254ef9b74062c291e0a9ad907d24c71a51376f3c8319`|
|dev03.log|`33a0fb93fedaf5c35ada50c032e624b424d511bcfb2fd5637a57803a20732fd0`|
|large01.log|`23eb44b8e773d00af841571a3392f10309e7b30ea5a6b22440a0a0b403ed21f9`|
|[tests/camera_host/channel.py](../../tests/camera_host/channel.py)|`f8c22b93670b103cc1b24dfdfe531f9cd7d31d7c525991e7654887bec14601d5`|
|[tests/camera_host/long_pipe.py](../../tests/camera_host/long_pipe.py)|`0b587bcaec09da2f60878eb9b49a20f5b5d04459b389d00dc896cd87cd9124c6`|
|[tests/camera_host/seed.py](../../tests/camera_host/seed.py)|`913299f97156e0e98e8b0997107f602dd9aa0af118ed463304ebfd8e2f780956`|
|[tests/camera_host/test_projection.py](../../tests/camera_host/test_projection.py)|`373d1c6a0f17d007d2e9d24934f3d4a85f4304c478c1cbcb3645871cb36dd23b`|
|[tests/camera_host/test_service.py](../../tests/camera_host/test_service.py)|`7aadd3b784723b1207b11f78065825652115e8d89f3660d75aa92eb8591a0820`|
|[tests/camera_host/test_session.py](../../tests/camera_host/test_session.py)|`a0d03ca0533160a727c4b014e16bfec7a944f4003dee342528181aa8014c4606`|
|[src/core/rl_camera_page.py](../../src/core/rl_camera_page.py)|`ef914966c6804dced68f322050daf150b6fde9512238175b617be2c417f4e1b9`|
|[src/core/rl_archive.py](../../src/core/rl_archive.py)|`755fa12ce1cc8e8113b5e687d0b255591ad44df53f07041f3ec352f21acb9507`|
|[src/core/rl_imports.py](../../src/core/rl_imports.py)|`e49bb6d6ed233556558d1b97568f46a48fcaf4672eb1cd94a93c905444b39d19`|
|[build-support/production_inputs.py](../../build-support/production_inputs.py)|`0f29471851ccf7225cfd49d62214b2cdedcb399494b72fde0e3ae16e72175ded`|

## 补充审查 · BUG-352 旧测试夹具

2026-12-20 · 非作者独立评审 storage_review · 仅审查 [tests/sample_pipe/test_inputs.py](../../tests/sample_pipe/test_inputs.py) 的差异，SHA-256 为 `d97c79cbc7d0f9f8914be4bb2242125c0e5e1e925f9d16a1318d6bda730b3084`。

核读 `.local/218-work/sample-pipe01.log`，38 例中唯一错误发生在逐件改写前建立初始快照时，生产清单拒绝不完整的测试目录。独立在内存比较 Git 原夹具和修订夹具，原 32 项均保留。新增的三个机位包分别显式列出 4、6、3 项，另列出 `rl_camera_archive.py` 和 `rl_camera_page.py`。47 项均唯一，与 `required_sample` 逐项相等。新断言按多重集合比对，新增预期由测试独立列举。逐件改写、逐件移出后双清单均须拒绝、恢复后重比快照的断言均保留。

核读开发 `.local/218-work/fixture-dev.log`，4/4 通过。**同意复跑 sample_pipe 全组。** 本补审仅覆盖该夹具修订，保留上文原结论，全组复跑结果另计。
