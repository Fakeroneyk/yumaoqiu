# REVIEW-236 · 原帧跨进程试验复核

2026-12-21 · 非作者 qa228 · 基线 `2cd2cced4c00aaa62782ed44e2e4bb6506782d48`

**[TEST-236](../06-测试与验收/TEST-236-原帧管道与呈现回执.md) 中 M1.103 的隔离管道试验可复现。** 只验证本机 Python 到 C# 的传输可行性。M1.99 业务交付、M1.104–106、真实窗口呈现和用户确认均未签署。

## 独立试验

将三个试验文件逐字节复制到新建的 .local/236-qa，复核原件和副本摘要相同。根目录运行下列命令。再次编译时须用当次输出的目录名和可执行文件摘要。未使用用户录像或原试验二进制。

```text
python -I -B -X utf8 -W error .local/236-qa/compile.py
python -I -B -X utf8 -W error .local/236-qa/pipe.py tmpm2xdd72a 04e78fcb8679b1077ebc0155e3af3cb9752e92d7a3efe155fd59ef266a1b4c6c
```

- 新编译批次 tmpm2xdd72a，framing.log 仅含 `BOUNDARY 6 4`。内存流接受三种长度分别使用 LF 或 CRLF 的 6 例，拒绝截断、超长及换行后夹带的 4 例。
- 隔离档案 tmpzlfs4o40，两项测试均通过。托管 cross-gop 和引用 flash-intra 各读第 0、7、8、40 帧。320×180 RGB24 每帧 172,800 字节，按 49,153 字节分四块。8 帧均核对原始帧键、尺寸与固定解码摘要，C# 重组后整幅摘要一致。
- 每片在第 7 帧分别测试 12 项身份替换、请求号、总长、分块长度、重复偏移、跳块、非规范 Base64、缺末块、单字节损坏及末次模拟取消。两片合计 42 次均拒绝。接收回调全部返回 False，各片有效观察次数均为零，两次切点预演均为 DENIED，档案仍为第 2 版。

## 4K 内存布局

3840×2160 RGB24 为 24,883,200 字节。按三种次序轮换，9 次整幅摘要均通过。PTS 为 −9007199254740993，时基 1/60000，方向字段 270°。这些字段仅作精确身份比对。

|块长 KiB|每幅块数|最长消息字节|C# 三次总耗时（毫秒）|中位数（毫秒）|
|---:|---:|---:|---|---:|
|192|127|262550|398、384、390|390|
|256|95|349934|393、397、387|393|
|576|43|786838|399、401、390|399|

耗时从 C# 首次请求至整幅校验，已包含等待读取、重组和摘要。Python 写入与之重叠。三组各三次，仅为本机确定性字节流测量。未测 4K 原片解码、旋转显示、连续播放或真实呈现。试验入口预置身份、固定字段顺序，未接入生产会话、命令和 UI。传输完成不代表用户已看见。

## 本机证据

按 [host.py](../../tests/camera_desktop/host.py) 的七项 C# 输入加该脚本和 [rl_wire.py](../../src/core/rl_wire.py)，将相对路径和逐文件 SHA-256 建表，按键排序的紧凑 JSON 摘要为 `642fac7158521efde1a67701bf8ce74ddc21efb51e10d7941b7b5a3b2153e625`。以下路径相对于 .local/236-qa。

|试验文件|SHA-256|
|---|---|
|compile.py|`4a4196ca6e61c3dc1ef6d4164a54b74c853b4acc65f616a3cc346b5e284d08aa`|
|pipe.py|`6fc35a525182fa5e8ea96a145aa08ae69dbdf843eab297ddc78a7db3010e53f9`|
|FrameTest.cs|`f93df234f3fbbceebf42e825c6b6d9f015d236692ade60167fc8f756676b7f11`|
|compile.log|`446f39865adeb59f9e65d082e51612d09260bb273b55c4c1c66b9b314f71e415`|
|pipe.log|`fc803ef731523e855cc4f359e1e07e5d96d33116de84e001a9593bc41c09c230`|
|tmpm2xdd72a/FrameTest.exe|`04e78fcb8679b1077ebc0155e3af3cb9752e92d7a3efe155fd59ef266a1b4c6c`|
|tmpm2xdd72a/FrameTest-compile.log|`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`|
|tmpm2xdd72a/framing.log|`6f236bc94fa9c244117fd0ce89f664159cf38694aa47b8d0b9aee36d1186a0a2`|

独立试验复核 · qa228 · 2026-12-21
