# REVIEW-255 · 简版代码审查

2026-12-30 · litecheck 独立审查 · [TEST-255](../06-测试与验收/TEST-255-简版单局复盘.md)

**首次退回 BUG-400。修复后允许集成单局简版 927acefc1974。** 正式客户端、真实比赛识别、自动判分与独立发布另验。

## 单局体验与交付

- [根目录入口](../../羽迹简版.html)将选片、播放、计分、改判和回看放在同页。报告和比分均读取同一份 [逐分本](../../components/rl_scorebook/ledger.js)。只有确认我方或对方得分才计入得分率，待确认会分开连分。[画面变化](../../components/rl_lite/motion.js)只提供前十分钟的跳转建议。快捷回看长度不能推断真实回合用时。
- [工作稿](../../components/rl_lite/lite.js)先验内容和修订，再询问是否放弃原修改。五处抽样只能减少误选，仍须核对画面。抽查 dev02 和 dev03 记录、浏览器用例及合成回看截图。两种入口均有合成播放、改判、报告、恢复和窄屏回归，dev03 含取消下载反例。审查人未重跑浏览器全套。
- [转换脚本](../../tools/lite_preview.ps1)核实本机 FFmpeg，使用单独文件名，成功后才移交 MP4。核对 .local/255-video/test.py 与隔离批次 d77db7f80 的九份结果日志。转换依赖原项目及本机工具。独立 HTML 可单独打开兼容录像。系统对话框和资源管理器不在本轮签署内。

## BUG-400 的复现与复验

下载请求发出时即清除离开保护，实际取消下载后点新一局会直接丢失手录。独立用 Node 加载真实逐分本与页面逻辑，在简化 DOM 中让下载点击无落盘。首版夹具缺少 setAttribute，补齐后用 guard2.cjs 验证。修复前未询问、离开无保护、手录丢失。修复后同脚本询问一次，退出有保护，取消重开仍保留记录。revision.cjs 另验撤销后旧确认无效，重新下载并由用户确认当前版才清除保护，再编辑恢复保护。用户仍须检查本机下载结果。

|本机材料，位于 .local/255-review|SHA-256|
|---|---|
|guard2.cjs|2eb9b8055c341ef4b05b73792a4eb7fe3a41e0ef21986afc5a4428c4e9d4be42|
|before2.log|d8ea3e05e4237c1c9e051b15a85802f821eb93a288803a8b33d3cc0d5a96efdb|
|fixed.log|7afe4c69308917081cae13d447361d9432ab7765c2a3d918a4ea560608b281ab|
|revision.cjs|8a654af24b28e6659fbd2d76116b01725b0506822de76a633bf9c236c0a02457|
|revision.log|4acedf572be824e144ed2f88236c2f77826c5c077b9977aa86699e11c262a152|

## 核对范围

根目录 HTML 和转换 CMD、rl_lite 三文件、逐分本 ledger.js、tools 下 build_lite.py 和 lite_preview.ps1、tests/lite 下 browser.cjs 和 motion.cjs 共十项。按正斜线相对路径到文件 SHA-256 小写十六进制的字典计算，键排序、紧凑 ASCII JSON、末尾无换行，摘要为 `d2cf3f3b117be36d3820a5abbdf16ade0cde14e971bd58367ed5b9deee2e1106`。单文件摘要 `927acefc1974e12335530da3dd1e51759202c4834eb08073be8cdb0118298609`，已核对四份组件正文各嵌入一次。
