"""EXP-021. Make and inspect three fixed lengths of the EXP-015 synthetic source."""
import hashlib
import io
import os
import subprocess
from time import perf_counter_ns

from experiments.exp020.run import h, require, suite, fixture
from rl_wire import decode


LENGTHS = (240, 720, 1440)
_MAX_PROBE = 1 << 20


def _length(n):
    require(type(n) is int and n in LENGTHS, "synthetic frame count")


def arguments(n):
    _length(n)
    seconds, millis = divmod(n * 1001 // 60, 1000)
    args = fixture._arguments()
    inputs = [i + 1 for i, arg in enumerate(args) if arg == "-i"]
    require(len(inputs) == 2, "synthetic inputs")
    for i in inputs:
        require(args[i].endswith(":duration=4.004"), "synthetic duration")
        args[i] = args[i].removesuffix("4.004") + f"{seconds}.{millis:03d}"
    return args


def _verify(meta, n):
    _length(n)
    require(type(meta) is dict and type(meta.get("streams")) is list and len(meta["streams"]) == 2
            and type(meta.get("frames")) is list, "synthetic probe")
    video, audio = meta["streams"]
    fixture._expect(video, index=0, codec_type="video", codec_name="hevc", profile="Main 10",
                    pix_fmt="yuv420p10le", width=3840, height=2160, sample_aspect_ratio="1:1",
                    time_base="1/60000", start_pts=0, duration_ts=n * 1001, nb_frames=str(n))
    require(video.get("side_data_list", []) == [] and video.get("color_transfer") in (None, "bt709"),
            "unexpected video profile")
    samples = n * 4004 // 5
    # The stream count includes one AAC priming packet, absent from decoded frames.
    packets = 1 + (samples + 1023) // 1024
    fixture._expect(audio, index=1, codec_type="audio", codec_name="aac", profile="LC", channels=1,
                    channel_layout="mono", sample_rate="48000", time_base="1/48000", start_pts=0,
                    duration_ts=samples, nb_frames=str(packets))
    require(len(meta["frames"]) == n + packets - 1, "synthetic frame table length")
    ordinal = total = 0
    keys = []
    for row in meta["frames"]:
        require(type(row) is dict, "synthetic frame")
        if row.get("stream_index") == 0:
            fixture._expect(row, stream_index=0, pts=ordinal * 1001, duration=1001,
                            key_frame=int(ordinal % 30 == 0), width=3840, height=2160)
            if row["key_frame"]:
                keys.append(ordinal)
            ordinal += 1
        else:
            duration = min(1024, samples - total)
            require(duration > 0, "extra AAC frame")
            fixture._expect(row, stream_index=1, pts=total, duration=duration, nb_samples=1024)
            total += duration
    require((ordinal, total) == (n, samples), "incomplete synthetic input")
    return dict(video=video, audio=audio, keyframes=keys)


def _read_probe(out):
    raw = out.read(_MAX_PROBE + 1)
    require(0 < len(raw) <= _MAX_PROBE, "synthetic metadata length")
    return raw


def _inspect(stream, n):
    args = ["-show_entries",
            "stream=index,codec_type,codec_name,profile,pix_fmt,width,height,sample_aspect_ratio,"
            "time_base,start_pts,duration_ts,nb_frames,sample_rate,channels,channel_layout,color_transfer:"
            "stream_side_data=side_data_type,rotation:frame=stream_index,key_frame,pts,duration,"
            "width,height,nb_samples:frame_side_data=",
            "-of", "json=compact=1", "-err_detect", "explode", *h.media._INPUT]
    raw = h.media._run("ffprobe.exe", args, stream, _read_probe, fixture._deadline(120))
    return dict(_verify(decode(raw), n), probe_sha256=hashlib.sha256(raw).hexdigest())


def create(folder, n):
    """Create input.mp4 exclusively in an unused EXP-015 workspace."""
    args = arguments(n)
    fixture._tools()
    with fixture._new_output(folder) as output:
        with h.media._tool("ffmpeg.exe", h.never) as exe:
            started = perf_counter_ns()
            child = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.PIPE, timeout=300, cwd=h.media._BIN,
                                   env={"SystemRoot": os.environ["SystemRoot"]}, close_fds=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
            encode_ns = perf_counter_ns() - started
        size = output.seek(0, 2)
        require(child.returncode == 0 and not child.stderr and 0 < size <= fixture._MAX_BYTES,
                "synthetic encode")
        with h.readonly(output) as stream:
            before = h.digest(stream)
            if n == 240:
                require(before == suite.SYNTHETIC, "EXP-015 source")
            started = perf_counter_ns()
            details = _inspect(stream, n)
            probe_ns = perf_counter_ns() - started
            require(h.digest(stream) == before, "synthetic input changed")
    return dict(details, sha256=before, bytes=size, args=args, encode_ns=encode_ns, probe_ns=probe_ns)


def reference(stream, ordinals, n):
    """Independently decode selected source frames in display order without seeking."""
    _length(n)
    require(isinstance(stream, io.IOBase) and not stream.closed and not stream.writable()
            and stream.readable() and stream.seekable(), "read-only stream required")
    require(type(ordinals) is list and 0 < len(ordinals) <= n, "frame list required")
    requested = tuple(ordinals)
    require(all(type(i) is int and 0 <= i < n for i in requested)
            and all(a < b for a, b in zip(requested, requested[1:])), "invalid display order")
    fixture._tools()
    select = "+".join(f"eq(n\\,{i})" for i in requested)
    args = ["-nostdin", "-nostats", "-xerror", "-noautorotate", "-err_detect", "explode",
            "-max_pixels", str(h.media._MAX_PIXELS), *h.media._INPUT, "-map", "0:0", "-an",
            "-vf", "select=" + select, "-fps_mode", "passthrough", "-pix_fmt", "rgb24",
            "-threads:v", "1", "-f", "rawvideo", "pipe:1"]
    return h.media._run("ffmpeg.exe", args, stream,
                        lambda out: fixture._hash_frames(out, requested, 3840 * 2160 * 3),
                        fixture._deadline(120))
