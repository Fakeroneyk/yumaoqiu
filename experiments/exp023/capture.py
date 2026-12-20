"""Private EXP-023A outputs and read-back through the verified Windows media stack."""
from contextlib import contextmanager
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

import rl_files as files
import rl_ingest as ingest
import rl_inspection as inspection
import rl_media as media
from rl_timeline import reader
from reference import (CASES, CONTROLS, REMUX, W, H, SIZE, COUNT, check_axis,
                       check_picture, digest, plan, require)


ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local/exp023"
LIMIT = 8 * 1024 * 1024


def workspace(stack):
    files.require_local(LOCAL)
    for parent in (*reversed(LOCAL.parents), LOCAL):
        if parent == Path(LOCAL.anchor):
            continue
        if parent == LOCAL:
            try:
                parent.mkdir()
            except FileExistsError:
                pass
        stack.enter_context(files.pin(parent))
    target = Path(tempfile.mkdtemp(dir=LOCAL))
    stack.enter_context(files.pin(target))
    return target


def canonical(data):
    return (json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")


def record(stack, target, name, value):
    require(name in ("plan.json", "truth.json", "metrics.json", "verified.json"), "record name")
    content = canonical(value)
    path = target / name
    with ingest._private(path, True) as out:
        ingest._write(out, content)
        os.fsync(out.fileno())
    check = stack.enter_context(files._file(path))
    require(check.read(len(content) + 1) == content, "record changed")
    return digest(content)


def pack(frames):
    require(type(frames) is tuple and len(frames) == COUNT and
            all(type(frame) is bytes and len(frame) == SIZE for frame in frames), "raw frames")
    return b"".join(frames)


def source_name(name):
    require(type(name) is str and name in REMUX, "remux case")
    return REMUX[name]


_OUT = ("-video_track_timescale", "60000", "-movie_timescale", "60000",
        "-fs", str(LIMIT), "-f", "mp4", "-fd", "1", "fd:")


def encoding(name):
    p = plan(name)
    require(name not in REMUX, "metadata-only copy")
    filters = []
    if name == "vfr":
        filters = ["-vf", r"settb=1/60000,setpts=9000+5000*N+1000*mod(N\,2)"]
    return ["-protocol_whitelist", "pipe", "-f", "rawvideo", "-s", f"{W}x{H}",
            "-pix_fmt", "rgb24", "-framerate", "12", "-i", "pipe:0", "-map", "0:v:0",
            *filters, "-fps_mode", "passthrough", "-enc_time_base:v", "1/60000",
            "-c:v", "libx264", "-preset", "veryfast", "-g", "1", "-bf", "0",
            "-qp", str(p["qp"]), "-pix_fmt", "yuv420p", "-threads:v", "1", *_OUT]


def file_digest(source):
    source.seek(0)
    value = hashlib.file_digest(source, "sha256").hexdigest()
    source.seek(0)
    return value


def encode(stack, folder, tools, name, frames, locked, cancel):
    require(type(name) is str and name in CASES + CONTROLS, "clip")
    if name in REMUX:
        source = locked[source_name(name)]
        source.seek(0)
        pipe = dict(stdin=source)
        args = ["-display_rotation", "90", *media._INPUT, "-map", "0:v:0", "-c", "copy", *_OUT]
    else:
        pipe = dict(input=pack(frames))
        args = encoding(name)
    path = folder / (name + ".mp4")
    media._stop(cancel)
    with tools.tool("ffmpeg.exe", cancel) as exe, ingest._private(path, True) as output:
        result = subprocess.run([exe, "-nostdin", "-v", "error", "-xerror", "-n", *args],
                                **pipe, stdout=output, stderr=subprocess.PIPE, timeout=30,
                                cwd=media._BIN, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                env={"SystemRoot": os.environ["SystemRoot"]})
        require(result.returncode == 0 and not result.stderr, "synthetic encoding " + name)
        os.fsync(output.fileno())
        size = os.fstat(output.fileno()).st_size
        require(0 < size < LIMIT, "encoded size")
        expected = file_digest(output)
    source = stack.enter_context(files._file(path))
    require(file_digest(source) == expected, "reopened source")
    media._stop(cancel)
    return source, expected, size


def check_tracks(streams):
    expected = dict(index=0, codec_type="video", codec_name="h264", has_b_frames=0, pix_fmt="yuv420p")
    require(type(streams) is list and len(streams) == 1 and type(streams[0]) is dict
            and all(type(streams[0].get(k)) is type(v) and streams[0][k] == v
                    for k, v in expected.items()), "unexpected tracks")


def check_details(name, info):
    p = plan(name)
    millis = int(Fraction(p["stop"] - p["pts"][0], 60))
    expected = dict(codec="h264", width=W, height=H, frames=COUNT, rotation=p["rotation"],
                    stream=0, durationMs=millis)
    require(type(info) is dict and info == expected and all(type(info[k]) is type(v)
            for k, v in expected.items()), "inspection")


def sequential(tools, source, cancel, *, auto=False):
    options = [] if auto else ["-noautorotate"]
    args = ["-nostdin", "-xerror", *options, *media._INPUT, "-map", "0:V:0",
            "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-threads:v", "1",
            "-f", "rawvideo", "pipe:1"]
    size = SIZE * COUNT
    data = tools.run("ffmpeg.exe", args, source, lambda out: out.read(size + 1), cancel)
    require(len(data) == size, "sequential length")
    return tuple(data[i:i + SIZE] for i in range(0, size, SIZE))


@contextmanager
def opened(name, source, expected, tools, cancel):
    """Use the normal reader with both executables held open for the batch."""
    require(file_digest(source) == expected, "source changed")
    source.seek(0)
    args = ["-show_entries", "stream=index,codec_name,codec_type,has_b_frames,pix_fmt",
            "-of", "json", *media._INPUT]
    response = tools.run("ffprobe.exe", args, source, lambda out: out.read(65537), cancel)
    require(len(response) <= 65536, "track probe")
    check_tracks(json.loads(response)["streams"])
    info = inspection.describe(source, expected, cancel, lambda *_: None)
    check_details(name, info)
    with reader._open_video(source, expected, cancel, tools) as video:
        check_axis(name, expected, video.index)
        yield video, info
    require(file_digest(source) == expected, "source changed on exit")


def decode(name, source, expected, tools, cancel):
    with opened(name, source, expected, tools, cancel) as (video, info):
        frames = sequential(tools, source, cancel)
        for i in reversed(range(COUNT)):
            key = video.index.key_at(i)
            check_picture(video.read(key), key, frames[i])
        auto = sequential(tools, source, cancel, auto=True) if name in REMUX else None
    return frames, info, auto
