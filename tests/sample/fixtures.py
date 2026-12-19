"""Local, synthetic media only. Reference decodes run sequentially, without seeking."""
from array import array
from dataclasses import dataclass
import hashlib
import json
import os
import subprocess

from media_cases import _encode, make_clips, make_vfr


def _sparse(ff, folder, name, pts, *, rate=None):
    # 1/20 second for the final frame. Other durations come from the next PTS.
    path = folder / (name + ".mp4")
    expr = str(pts[-1])
    for n in reversed(range(len(pts) - 1)):
        expr = f"if(eq(N,{n}),{pts[n]},{expr})"
    args = []
    if rate:
        # Two different sweeps make an incorrect time origin or swapped channels audible.
        args = ["-f", "lavfi", "-i", "aevalsrc=0.25*sin(2*PI*(311+100*t)*t)|"
                f"0.25*sin(2*PI*(863+120*t)*t):s={rate}:d=13", "-map", "0:v", "-map", "1:a",
                "-c:a", "aac", "-b:a", "224k"]
    _encode(ff, folder, "-f", "lavfi", "-i", "testsrc2=s=320x180:r=20", *args,
            "-vf", f"trim=end_frame={len(pts)},settb=1/60000,setpts='{expr}'",
            "-enc_time_base:v", "1/60000", "-fps_mode", "passthrough", "-c:v", "libx264",
            "-bf", "0", "-video_track_timescale", "60000", "-movie_timescale", "17640000", path)
    return path


def create(ff, folder):
    clips = make_clips(ff, folder)
    for tail in (600, 601, 602):
        clips[tail] = make_vfr(ff, folder, tail)
    clips["held"] = _sparse(ff, folder, "held", [9100, 129100, 429100, 489100, 729100, 1329100],
                            rate=44100)
    clips["sweep"] = _sparse(ff, folder, "sweep", [9000, 30000, 608399], rate=48000)
    for extra in (0, 1):
        key = f"eight-{extra}"
        clips[key] = _sparse(ff, folder, key, [0, 60000, 477000 + extra])
    clips["dense"] = folder / "dense.mp4"
    _encode(ff, folder, "-f", "lavfi", "-i", "testsrc2=s=64x64:r=120", "-frames:v", "1025",
            "-c:v", "libx264", "-bf", "0", "-threads:v", "2", "-video_track_timescale", "60000",
            "-movie_timescale", "60000", clips["dense"])
    for key, tracks in (("two", ["-map", "0:a", "-map", "0:a"]),
                        ("late", ["-itsoffset", "0.5", "-i", clips[601], "-map", "1:a"])):
        clips[key] = folder / (key + ".mp4")
        _encode(ff, folder, "-i", clips[601], *tracks, "-map", "0:v", "-c", "copy",
                "-movie_timescale", "60000", "-video_track_timescale", "60000", clips[key])
    return clips


def _run(tool, stream, *args):
    stream.seek(0)
    proc = subprocess.run([tool, "-v", "error", "-protocol_whitelist", "fd", "-f", "mov",
                           "-enable_drefs", "0", "-use_absolute_path", "0", "-i", "fd:", *args],
                          stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
                          cwd=tool.parent, env={"SystemRoot": os.environ["SystemRoot"]},
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode or proc.stderr:
        raise RuntimeError("reference decode")
    return proc.stdout


def probe(tool, stream):
    return json.loads(_run(tool, stream, "-show_entries",
                           "stream=index,codec_type,codec_name,pix_fmt,time_base,width,height,start_pts,"
                           "duration_ts,sample_rate,channels:stream_disposition=attached_pic:"
                           "frame=stream_index,pts,duration,nb_samples:frame_side_data=",
                           "-of", "json"))


@dataclass
class Decoded:
    fingerprint: str
    video: dict
    covers: list
    frames: list
    rgb: list
    audio: dict | None
    blocks: list
    pcm: array


def decode(ff, ffprobe, stream):
    stream.seek(0)
    fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
    data = probe(ffprobe, stream)
    covers = [s for s in data["streams"] if s["disposition"]["attached_pic"]]
    video, = [s for s in data["streams"] if s["codec_type"] == "video" and s not in covers]
    tracks = [s for s in data["streams"] if s["codec_type"] == "audio"]
    if len(tracks) > 1 or len(data["streams"]) != len(covers) + 1 + len(tracks):
        raise ValueError("unexpected tracks")
    frames = [f for f in data["frames"] if f["stream_index"] == video["index"]]
    stride = 3 * video["width"] * video["height"]
    raw = _run(ff, stream, "-map", f"0:{video['index']}", "-fps_mode", "passthrough",
               "-threads:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1")
    if len(raw) != stride * len(frames):
        raise ValueError("reference frame count")
    rgb = [raw[i:i+stride] for i in range(0, len(raw), stride)]
    pcm = array("h")
    blocks = []
    if tracks:
        track, = tracks
        blocks = [f for f in data["frames"] if f["stream_index"] == track["index"]]
        pcm.frombytes(_run(ff, stream, "-map", f"0:{track['index']}", "-f", "s16le", "pipe:1"))
    return Decoded(fingerprint, video, covers, frames, rgb, tracks[0] if tracks else None, blocks, pcm)
