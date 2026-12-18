# TEST-900 · 第 101 段中断用合成长片

2026-12-19。现有 6 段原片中最长约 410 秒。为提前准备第 03 和 04 步故障注入，另用 FFmpeg 本机生成 810.81 秒的合成测试图，完全独立于真实档案与算法测量。此证据仅证明测试输入满足时间要求。尚未执行正式中断恢复验收。

本机位置 .local/media-tests/TEST-900-38ev8l17，文件 synthetic-101.mp4。时间表核验结果保存在同目录 verified.json。编码器版本为 gyan.dev 2026-04-30-git-cc3ca17127-full_build，文件 40,891,049 字节，SHA-256 为 a658155bb8667ee4f4ffec20e0d86c882e692adfea4cf4613751e80bf44f9496。已有合格文件时直接复用。其他构建产生的字节可能不同，复测须记录实际摘要和帧表。

在全新本地隔离目录复建，只使用合成测试源。

```powershell
ffmpeg -v error -nostdin -n -f lavfi -i testsrc2=s=192x108:r=60000/1001 -frames:v 48600 -c:v libx264 -preset ultrafast -crf 29 -threads 2 -pix_fmt yuv420p -g 240 -video_track_timescale 60000 -an -movflags +faststart synthetic-101.mp4
ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,nb_read_frames,time_base,duration_ts,start_pts:frame=pts -count_frames -of json synthetic-101.mp4
```

逐帧核验全 48,600 帧，时间基准 1/60000，首帧 PTS 0，每帧递增 1001，总时长 48,648,600 个时基单位。按每段 8 秒切分，共 101 个完整段和最后 2.81 秒。第 101 段为 [800,808) 秒。测试暂停在此段正式提交前，应从累计 800 秒继续。对应 [TEST-208](../../management/BACKLOG.md) 的 199.9998 秒也出现在本片中。

|边界秒|前一帧 PTS|首次不早于边界的 PTS|
|---|---|---|
|200|11999988|12000989|
|472|28319291|28320292|
|480|28799771|28800772|
|800|47999952|48000953|
|808|48479431|48480432|

夹具没有声音、球员或真实球路。不得作为比赛场景、准确率、真实负载或实片链路的通过依据。
