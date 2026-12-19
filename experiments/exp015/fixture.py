"""EXP-015. Generate one synthetic 4K stream and hash sequential reference frames."""
from contextlib import ExitStack, contextmanager
import ctypes
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import time

from experiments.exp012 import run as h
from rl_wire import decode


_AREA = h.ROOT / ".local/exp015"
_PACKAGE = h.ROOT / "out/app/3899847a1add"
_MAX_BYTES = 128 * 1024 * 1024
_SOURCE = (3840, 2160)
_PREVIEW = (1280, 720)


def _tools():
    if h.media._BIN != _PACKAGE / "core/media" or h.media._SHA != h.fixture.PINS:
        raise ValueError("media configuration")


def _deadline(seconds):
    end = time.monotonic() + seconds

    def check():
        if time.monotonic() >= end:
            raise TimeoutError("synthetic decode")
        return False

    return check


@contextmanager
def _new_output(folder):
    if (not isinstance(folder, Path) or folder.parent != _AREA
            or not re.fullmatch(r"tmp[a-z0-9_]{8}", folder.name)):
        raise ValueError("synthetic workspace")
    files = h.files
    files.require_local(folder)
    with ExitStack() as stack:
        for parent in (*reversed(folder.parents), folder):
            if parent != Path(folder.anchor):
                stack.enter_context(files.pin(parent))
        if [p.name for p in folder.iterdir()] != ["start.json"]:
            raise ValueError("fresh experiment required")
        stack.enter_context(files._file(folder / "start.json"))
        # Keep the output locked until the read-only duplicate has been verified.
        target = files.native(folder / "input.mp4")
        handle = files._open(str(target), files._GENERIC_READ | files._GENERIC_WRITE, 0, None,
                             h._CREATE_NEW, files._OPEN_REPARSE_POINT, None)
        if handle == files._INVALID:
            raise ctypes.WinError(ctypes.get_last_error())
        with files._stream(handle, writable=True) as output:
            yield output


def _arguments():
    return [
        "-v", "error", "-nostdin", "-nostats", "-xerror", "-max_alloc", "268435456",
        "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=60000/1001:duration=4.004",
        "-f", "lavfi", "-i", "sine=frequency=997:sample_rate=48000:duration=4.004",
        "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
        "-vf", "setsar=1", "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",
        "-preset:v", "ultrafast", "-threads:v", "1", "-g", "30", "-bf", "0",
        "-x265-params", "pools=4:frame-threads=1:open-gop=0:scenecut=0:log-level=error",
        "-fps_mode:v", "passthrough", "-enc_time_base:v", "1/60000", "-video_track_timescale", "60000",
        "-c:a", "aac", "-profile:a", "aac_low", "-b:a", "128k", "-movie_timescale", "240000",
        "-fs", str(_MAX_BYTES), "-f", "mp4", "-fd", "1", "fd:",
    ]


def _expect(row, **fields):
    if type(row) is not dict or any(type(row.get(k)) is not type(v) or row[k] != v
                                    for k, v in fields.items()):
        raise ValueError("synthetic stream mismatch")


def _verify(meta):
    video, audio = meta["streams"]
    _expect(video, index=0, codec_type="video", codec_name="hevc", profile="Main 10",
            pix_fmt="yuv420p10le", width=3840, height=2160, sample_aspect_ratio="1:1",
            time_base="1/60000", start_pts=0, duration_ts=240240, nb_frames="240")
    if video.get("side_data_list") or video.get("color_transfer") not in (None, "bt709"):
        raise ValueError("unexpected video profile")
    _expect(audio, index=1, codec_type="audio", codec_name="aac", profile="LC", channels=1,
            channel_layout="mono", sample_rate="48000", time_base="1/48000", start_pts=0,
            duration_ts=192192, nb_frames="189")
    n = total = 0
    keys = []
    for frame in meta["frames"]:
        if frame["stream_index"] == 0:
            _expect(frame, stream_index=0, pts=1001 * n, duration=1001, key_frame=int(n % 30 == 0),
                    width=3840, height=2160)
            if frame["key_frame"]:
                keys.append(n)
            n += 1
        else:
            # Exclude encoder priming and the padded end of the last AAC frame.
            duration = min(1024, 192192 - total)
            if duration <= 0:
                raise ValueError("extra audio frame")
            _expect(frame, stream_index=1, pts=total, duration=duration, nb_samples=1024)
            total += duration
    if (n, total) != (240, 192192):
        raise ValueError("incomplete synthetic input")
    return dict(video=video, audio=audio, keyframes=keys)


def _inspect(stream):
    args = ["-show_entries",
            "stream=index,codec_type,codec_name,profile,pix_fmt,width,height,sample_aspect_ratio,"
            "time_base,start_pts,duration_ts,nb_frames,sample_rate,channels,channel_layout,color_transfer:"
            "stream_side_data=side_data_type,rotation:frame=stream_index,key_frame,pts,duration,"
            "width,height,nb_samples:frame_side_data=",
            "-of", "json=compact=1", "-err_detect", "explode", *h.media._INPUT]
    raw = h.media._run("ffprobe.exe", args, stream, lambda out: out.read(131073), _deadline(60))
    if len(raw) > 131072:
        raise ValueError("synthetic metadata length")
    return dict(_verify(decode(raw)), probe_sha256=hashlib.sha256(raw).hexdigest())


def create(folder):
    """Write input.mp4 once in this run. A failed run cannot be reused."""
    _tools()
    args = _arguments()
    with _new_output(folder) as output:
        with h.media._tool("ffmpeg.exe", h.never) as exe:
            started = time.perf_counter_ns()
            child = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.PIPE, timeout=120, cwd=h.media._BIN,
                                   env={"SystemRoot": os.environ["SystemRoot"]}, close_fds=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
            encode_ns = time.perf_counter_ns() - started
        size = output.seek(0, 2)
        if child.returncode != 0 or child.stderr or not 0 < size <= _MAX_BYTES:
            raise ValueError("synthetic encode")
        with h.readonly(output) as stream:
            before = h.digest(stream)
            started = time.perf_counter_ns()
            details = _inspect(stream)
            probe_ns = time.perf_counter_ns() - started
            if h.digest(stream) != before:
                raise ValueError("synthetic input changed")
    return dict(details, sha256=before, bytes=size, args=args, encode_ns=encode_ns, probe_ns=probe_ns)


def _hash_frames(out, ordinals, size):
    result = {}
    for n in ordinals:
        digest = hashlib.sha256()
        remaining = size
        while remaining:
            block = out.read(min(remaining, 262144))
            if not block:
                raise ValueError("short RGB frame")
            digest.update(block)
            remaining -= len(block)
        result[n] = digest.hexdigest()
    if out.read(1):
        raise ValueError("extra RGB data")
    return result


def reference(stream, ordinals, width, height):
    """Decode in display order from a borrowed handle. Only hashes survive each frame."""
    if (not isinstance(stream, io.IOBase) or stream.closed or stream.writable()
            or not stream.readable() or not stream.seekable()):
        raise ValueError("read-only stream required")
    shape = width, height
    if type(width) is not int or type(height) is not int or shape not in (_SOURCE, _PREVIEW):
        raise ValueError("unexpected RGB size")
    limit = 240 if shape == _SOURCE else 120
    if type(ordinals) is not list or not 0 < len(ordinals) <= limit:
        raise ValueError("frame list required")
    requested = tuple(ordinals)
    if (any(type(n) is not int or not 0 <= n < limit for n in requested)
            or any(a >= b for a, b in zip(requested, requested[1:]))):
        raise ValueError("invalid display order")
    _tools()
    select = "+".join(f"eq(n\\,{n})" for n in requested)
    args = ["-nostdin", "-nostats", "-xerror", "-noautorotate", "-err_detect", "explode",
            "-max_pixels", str(h.media._MAX_PIXELS), *h.media._INPUT, "-map", "0:0", "-an",
            "-vf", "select=" + select, "-fps_mode", "passthrough", "-pix_fmt", "rgb24",
            "-threads:v", "1", "-f", "rawvideo", "pipe:1"]
    return h.media._run("ffmpeg.exe", args, stream,
                        lambda out: _hash_frames(out, requested, width * height * 3), _deadline(90))
