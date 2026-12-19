# REVIEW-115 · 主视频时长桌面代码

2026-12-20 · review115 · [109B3a 实现契约](../03-技术设计/主视频时长与拍摄检查.md) · [d01–07](../06-测试与验收/TEST-109B3-主视频时长与拍摄检查.md)

**独立代码复审通过，可进入集成。** 对照 6f51051422f8 后的工作区，检查桌面、页面、宿主和页面测试、双窗口测试及共用快照。未发现仍阻断本段集成的桌面问题。仅签署代码和测试设计，双窗口运行、随包核心、媒体事实及独立验收另记。

## 初审及修订复核

- **BUG-162**。选片进入 prepare 后，外层请求筛选曾丢弃提前到达的检查。修前 `.local/109b3-host/tmppqzdoyo4` 留有 `no busy reply during prepare`。复核 [StudioWindow](../../src/desktop/StudioWindow.cs) 的接收入口、[DesktopProtocol](../../src/desktop/DesktopProtocol.cs) 的请求筛选和 [ImportController](../../src/desktop/ImportController.cs) 的忙碌判断。刷新档案独占通道，prepare 或导入中允许检查消息抵达控制器，返回 busy，不另开读取或消费已有选择。核对修前后同一份 InspectionTests.cs，在普通选片和重连选片的等待中、选中后都验证拒绝检查，原选择仍可取消。
- **BUG-163**。旧页面测试 `.local/109b3-ui/run-Sv3Hkg` 在 prior-verification 阶段仍见“本次一致”。复核 [app.js](../../src/ui/app.js) 的 send、finish 和 inspectionError。重新读取引用行时立即改为“未核对”，找不到、内容不符及位置记录失效时改为“待核对”。托管失败不建议重连。只读窗对失联原片提示到可写窗口处理。独立在同一行先核对成功，再逐一输入 origin、missing、changed、format、stale、busy，并在失败后补发同号成功，均未显示旧结论或时长。成功读取时长也不签发核对或播放权限。
- **BUG-161**。窗口测试原先要求桌面首开前后的工作目录完全相同。对照 [隐私日志](../../src/desktop/PrivacyStateLog.cs)，可写窗首开应生成受保护的 101 字节首记录及空初始化标记，重开时不得再追加。新版 [window.py](../../tests/inspection/window.py) 将这两项的相对位置和完整内容摘要加入原始预期，两轮都复用相同基线。初审另发现共用快照按文件名排除了所有 writer.lock，建议缩小范围。复核 [wire.py](../../tests/inspection/wire.py) 已仅排除 archive/writer.lock。以虚构内存文件表执行实际快照和窗口预期比对，正确表通过，缺日志、缺标记、改标记、追加一条、错误日志、额外文件、回执变化及新增 privacy/writer.lock 八项全部拒绝。

## 跨层检查

1. 首次从未绑定的旧列表进入时，先按原条件、偏移和索引重查，核实指纹、模式、大小与名称。后续检查取已绑定页行。宿主限定同一修订和递增序号，核心命令体仅含指纹。只读窗可检查两种来源。核对、重连、选片、导入与检查共用互斥状态。网页无法通过该命令指定路径、流或选择凭证。
2. [消息解析](../../src/desktop/ImportProtocol.cs) 要求检查成功启动时为 running，末态只由轮询或取消返回。控制器再按当前操作核实阶段、散列总量、修订和目标。页面成功消息要求精确 14 项，检验编码、尺寸与像素数、帧数、流号、方向及安全整数毫秒。90°、270° 交换尺寸，未知方向只报编码尺寸，取整为零时提示不足一毫秒。对照 JS 大整数计算检查 4,010 个输入，含跨日及最大安全整数附近连续 4,001 个值，逐一删去 14 个字段及另给 16 个错误结果均被拒绝。
3. 停止复用原序号。双击停止只发送一次，迟到成功不显示，重试取新号。独立复测错误散列总量、错误阶段及无回应后停止超时，检查页绑定失效。关闭清空结果与片名，焦点指向原入口。实际键盘、窄屏和滚动行为核对开发测试设计及记录。检查界面不显示可播放、质量合格或已分析，保留筛选输入、草稿和导入提示。
4. [双窗口用例](../../tests/inspection/InspectionWindow.cs) 延迟第一次真实检查回复，覆盖停止、重试、筛选、只读窗的旋转引用和托管片、重开失联及焦点返回。此处没有在检查中推进写者修订。该交错由 [会话测试](../../tests/inspection/test_session.py) 的 test_reader_new_revision_is_stale 在替代媒体读取期间提交，页面另注入过期回复。不能据此宣称已做真实窗口并发写入实验。

## 可复核证据

独立运行 `node .local/115-inspect/review.cjs` 和 `python -I -B -X utf8 -W error .local/115-inspect/privacy.py`。前者调用生产页面函数，使用内存控件、消息和计时器，后者仅执行文件清单比对部分。两组均通过。未启动构建、浏览器、桌面或媒体工具，未读用户档案或原片。

另核对开发自测输入及本机结果。宿主四个源码和相关测试摘要与当前内容一致，三份运行日志分别为检查 1,346、重连 1,419、检索 271 项。StudioWindow 的入口为静态核查。页面三份源码与测试脚本摘要相符，14 组、26 个错误结果、40 组布局及对应截图摘要吻合。截图仅比对摘要。以上开发记录与独立复核分列。

|本机相对位置|SHA-256|
|---|---|
|`.local/115-inspect/logic.json`|a7d437bb263b5d9850c3a20bda181c4cef041684c57eea1117a99a601760606d|
|`.local/115-inspect/privacy.json`|e7ada59d58fd995dd3aa7a6e3d5b9de461f5cf3309176bc00f9908cde96b80bb|
|`.local/109b3-host/tmp9kogoja3/report.json`|b73eb60379b69fb7b0e4de67bc347bccf7e4c1f31c2009af252b89abc9229ac9|
|`.local/109b3-ui/run-cOrxAU/result.json`|f891df725d0ec07e4ed4abfa3ff0f88baf5c3e5d16ae09054d00fc79f0508afa|
