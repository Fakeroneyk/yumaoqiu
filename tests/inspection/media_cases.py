"""Synthetic fixtures for the desktop and source inspection tests. No real media."""
import os
import subprocess


def _encode(ffmpeg, folder, *args):
    result = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-n", *args],
                            cwd=folder, capture_output=True, timeout=30,
                            env={"SystemRoot": os.environ["SystemRoot"]},
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or result.stderr:
        raise RuntimeError("synthetic encoding failed")


def make_clips(ffmpeg, folder):
    """Given a verified executable and fresh directory, create four 1.2 s clips."""
    clips = {key: folder / (key + ".mp4") for key in ("h264", "hevc", "rot90", "mirror")}
    # TL red, TR green, BR blue, BL white, with movement inside the markers.
    marks = ",".join(f"drawbox={x}:{y}:32:32:{color}:fill" for x, y, color in
                     [(0, 0, "red"), (288, 0, "lime"), (288, 148, "blue"), (0, 148, "white")])
    pattern = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=1.2," + marks]
    common = ["-movflags", "+faststart", "-video_track_timescale", "60000"]
    _encode(ffmpeg, folder, *pattern, "-c:v", "libx264", "-threads", "2",
            *common, clips["h264"])
    _encode(ffmpeg, folder, *pattern, "-f", "lavfi", "-i", "color=c=blue:s=96x96:r=1:d=1",
            "-map", "0:v", "-map", "1:v", "-c:v:0", "libx265", "-pix_fmt:v:0", "yuv420p10le",
            "-tag:v:0", "hvc1", "-preset:v:0", "ultrafast",
            "-x265-params", "pools=2:frame-threads=1:log-level=error",
            "-c:v:1", "mjpeg", "-disposition:v:1", "attached_pic", *common, clips["hevc"])
    for key, opts in (("rot90", ["-display_rotation", "90"]), ("mirror", ["-display_hflip"])):
        _encode(ffmpeg, folder, *opts, "-i", clips["h264"], "-c", "copy", clips[key])
    return clips


def make_vfr(ffmpeg, folder, tail):
    """Audio stream 0 lasts 11 s. Sparse B-frame-free video starts at 150 ms."""
    path = folder / f"vfr-{tail}.mp4"
    _encode(ffmpeg, folder, "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=60000/{tail}",
            "-f", "lavfi", "-i", "sine=d=11:r=48000", "-map", "1:a", "-map", "0:v",
            "-vf", "trim=end_frame=3,settb=1/60000,setpts='if(eq(N,0),9000,if(eq(N,1),30000,608399))'",
            "-enc_time_base:v", "1/60000", "-fps_mode", "passthrough", "-c:v", "libx264",
            "-bf", "0", "-c:a", "aac", "-video_track_timescale", "60000",
            "-movie_timescale", "60000", "-movflags", "+faststart", path)
    return path
