"""Rebuild the pinned TEST-900 synthetic clip when its verified cache is absent."""
from bisect import bisect_left
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

import rl_files as files
import rl_media as media


_LOCAL = Path(__file__).resolve().parents[2] / ".local"
BASE = _LOCAL / "media-tests"
MANIFEST_SHA = "692c8b598376ac034ab27454927c734973a3c690076e95f0d975f2c837c85237"
_VIDEO = "synthetic-101.mp4"
_VIDEO_SHA = "a658155bb8667ee4f4ffec20e0d86c882e692adfea4cf4613751e80bf44f9496"
_SIZE = 40891049
_COUNT = 48600
_STEP = 1001


@contextmanager
def _storage():
    """Create only inside .local and refuse junctions before descending."""
    if not BASE.is_relative_to(_LOCAL) or ".." in BASE.parts:
        raise files.UnsafePath
    files.require_local(BASE)
    with ExitStack() as stack:
        for path in (*reversed(BASE.parents), BASE):
            if path == Path(BASE.anchor):
                continue
            if path.is_relative_to(_LOCAL):
                try:
                    files.native(path).mkdir()
                except FileExistsError:
                    pass
            stack.enter_context(files.pin(path))
        yield


def _verify_video(source):
    if (os.fstat(source.fileno()).st_size != _SIZE
            or hashlib.file_digest(source, "sha256").hexdigest() != _VIDEO_SHA):
        raise ValueError("TEST-900 video changed")


def _manifest(probe):
    """Check the entire display sequence before recording the five boundary pairs."""
    expected = dict(codec_name="h264", width=192, height=108, time_base="1/60000",
                    start_pts=0, duration_ts=_COUNT * _STEP, nb_read_frames=str(_COUNT))
    if (type(probe) is not dict or probe.get("streams") != [expected]
            or type(probe.get("program_version")) is not dict):
        raise ValueError("TEST-900 stream")
    stream = probe["streams"][0]
    if any(type(stream[k]) is not type(v) for k, v in expected.items()):
        raise ValueError("TEST-900 metadata types")
    frames = probe.get("frames")
    if type(frames) is not list or len(frames) != _COUNT:
        raise ValueError("TEST-900 frame count")
    pts = []
    for i, row in enumerate(frames):
        if type(row) is not dict or type(row.get("pts")) is not int or row["pts"] != i * _STEP:
            raise ValueError("TEST-900 timestamp")
        pts.append(row["pts"])
    around = {}
    for second in (200, 472, 480, 800, 808):
        split = bisect_left(pts, second * 60000)
        around[str(second)] = pts[split - 1:split + 1]
    video = {k: stream[k] for k in expected if k not in ("width", "height")}
    report = dict(synthetic=True, version=probe["program_version"].get("version"),
                  file=_VIDEO, size=_SIZE, sha256=_VIDEO_SHA, video=video, around=around)
    raw = (json.dumps(report, indent=2) + "\n").encode("ascii")
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA:
        raise ValueError("TEST-900 manifest mismatch")
    return raw


def _generate(folder):
    args = ["-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
            "testsrc2=s=192x108:r=60000/1001", "-frames:v", str(_COUNT),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "29", "-threads", "2",
            "-pix_fmt", "yuv420p", "-g", "240", "-video_track_timescale", "60000",
            "-an", "-movflags", "+faststart", _VIDEO]
    with media._tool("ffmpeg.exe", lambda: False) as encoder:
        result = subprocess.run([encoder, *args], cwd=folder, stdin=subprocess.DEVNULL,
                                env={"SystemRoot": os.environ["SystemRoot"]},
                                timeout=120, capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode or result.stdout or result.stderr:
            raise ValueError("TEST-900 encoding failed")
    entries = ("program_version=version:stream=codec_name,width,height,nb_read_frames,"
               "time_base,duration_ts,start_pts:frame=pts:frame_side_data=")
    args = ["-select_streams", "v:0", "-show_program_version", "-show_entries", entries,
            "-count_frames", "-of", "json", *media._INPUT]
    with files._file(folder / _VIDEO) as source:
        _verify_video(source)
        limit = 4 * 1024 * 1024
        raw = media._run("ffprobe.exe", args, source, lambda out: out.read(limit + 1), lambda: False)
        if len(raw) > limit:
            raise ValueError("TEST-900 probe size")
        data = _manifest(json.loads(raw))
        with files.native(folder / "verified.json").open("xb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())


def ensure():
    """Return a verified directory. Never take a media path from cached JSON."""
    with _storage():
        for name in sorted(os.listdir(files.native(BASE))):
            if not re.fullmatch(r"TEST-900-[a-z0-9_]{8}", name):
                continue
            folder = BASE / name
            with files.pin(folder):
                try:
                    raw = files.read(folder / "verified.json", 1024)
                except FileNotFoundError:
                    continue  # Interrupted generation. Do not modify or reuse it.
                if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA:
                    raise ValueError("TEST-900 manifest changed")
                with files._file(folder / _VIDEO) as source:
                    _verify_video(source)
                return folder
        folder = Path(tempfile.mkdtemp(prefix="TEST-900-", dir=BASE))
        with files.pin(folder):
            _generate(folder)
        return folder
