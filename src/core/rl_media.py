"""Check one locked, seekable video. Never pass source paths to a media process."""
from contextlib import ExitStack, contextmanager
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

import rl_files as files
from rl_wire import decode


_BIN = Path(sys.executable).parent / "media"
_SHA = {
    "ffprobe.exe": "758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb",
    "ffmpeg.exe": "0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c",
}
_INPUT = ["-protocol_whitelist", "fd", "-f", "mov", "-max_streams", "32",
          "-enable_drefs", "0", "-use_absolute_path", "0", "-i", "fd:"]
_TIMEOUT = 120  # No progress, in seconds. Hard limit below covers slow streams too.
_MAX_FRAMES = 20_000_000
_MAX_PIXELS = 8192 * 4320


class IngestError(Exception):
    """Only fixed codes and UI hint keys can cross the host boundary."""

    def __init__(self, code, hint):
        self.code = code
        self.hint = hint
        super().__init__(code, hint)


def _stop(cancelled):
    if cancelled():
        raise IngestError("DENIED", "cancelled")


@contextmanager
def _tool(name, cancelled):
    # Keep the verified file open without sharing write/delete through process exit.
    with ExitStack() as stack:
        try:
            files.require_local(_BIN)
            for parent in reversed(_BIN.parents):
                if parent != Path(_BIN.anchor):
                    stack.enter_context(files.pin(parent))
            stack.enter_context(files.pin(_BIN))
            exe = _BIN / name
            stream = stack.enter_context(files._file(exe))
            digest = hashlib.sha256()
            while block := stream.read(1024 * 1024):
                _stop(cancelled)
                digest.update(block)
            if digest.hexdigest() != _SHA[name]:
                raise IngestError("UNAVAILABLE", "tool")
        except (OSError, files.UnsafePath):
            raise IngestError("UNAVAILABLE", "tool") from None
        yield exe


def _require(condition):
    if not condition:
        raise IngestError("INVALID", "format")


def _probe(stream):
    # Limit the entire response before JSON decoding, including unexpected tags.
    body = stream.read(65537)
    _require(len(body) <= 65536)
    streams = decode(body)["streams"]
    _require(isinstance(streams, list) and len(streams) == 1)
    video = streams[0]
    _require(video["codec_name"] in ("h264", "hevc"))
    _require(type(video["index"]) is int and 0 <= video["index"] < 32)
    _require(all(type(video[k]) is int and 0 < video[k] <= 8192 for k in ("width", "height")))
    _require(video["width"] * video["height"] <= _MAX_PIXELS)
    _require(re.fullmatch(r"[1-9]\d{0,9}/[1-9]\d{0,9}", video["time_base"], re.ASCII))
    _require(type(video["start_pts"]) is int and type(video["duration_ts"]) is int)
    _require(video["duration_ts"] > 0)
    _require(re.fullmatch(r"[1-9]\d{0,7}", video["nb_frames"], re.ASCII))
    _require(int(video["nb_frames"]) <= _MAX_FRAMES)
    return video


def _frames(stream, meta):
    # One line per decoded frame. VFR, edit lists and nonzero start times preclude
    # deriving the final PTS from mean FPS or the container/audio duration.
    count = 0
    last = None
    expected = int(meta["nb_frames"])
    base = meta["time_base"].encode("ascii")
    while line := stream.readline(128):
        _require(len(line) < 128 and line.endswith(b"\n"))
        tb, raw_pts, size = line.split()
        _require(tb == base and int(size) > 0)
        pts = int(raw_pts)
        _require(pts == meta["start_pts"] if last is None else pts > last)
        count += 1
        _require(count <= expected)
        last = pts
    _require(count == expected)
    return {"frames": count, "codec": meta["codec_name"], "time_base": meta["time_base"],
            "index": meta["index"], "first": meta["start_pts"], "last": last}


class _Output:
    """Drain both pipes concurrently. No command or diagnostic text is persisted."""

    def __init__(self):
        self.updated = time.monotonic()
        self.bad = threading.Event()
        self.value = None

    def collect(self, parse):
        try:
            self.value = parse(self)
        except Exception:
            self.bad.set()

    def errors(self, stream):
        try:
            if stream.read(1):
                self.bad.set()
        except OSError:
            self.bad.set()

    def read(self, n):
        return self.channel.read(n)

    def readline(self, n):
        line = self.channel.readline(n)
        self.updated = time.monotonic()
        return line


def _run(name, args, source, parse, cancelled):
    _stop(cancelled)
    with _tool(name, cancelled) as exe:
        source.seek(0)
        _stop(cancelled)
        try:
            child = subprocess.Popen([exe, "-v", "error", "-max_alloc", "268435456", *args],
                                     stdin=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     cwd=_BIN, env={"SystemRoot": os.environ["SystemRoot"]},
                                     close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            raise IngestError("UNAVAILABLE", "tool") from None
        with child:
            output = _Output()
            output.channel = child.stdout
            started = output.updated
            workers = []
            try:
                for target, params in ((output.collect, (parse,)),
                                       (output.errors, (child.stderr,))):
                    worker = threading.Thread(target=target, args=params, daemon=True)
                    worker.start()
                    workers.append(worker)
                while True:
                    _stop(cancelled)
                    now = time.monotonic()
                    if now - output.updated >= _TIMEOUT or now - started >= 21600:
                        raise IngestError("UNAVAILABLE", "timeout")
                    _require(not output.bad.is_set())
                    try:
                        _require(child.wait(timeout=0.04) == 0)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                # Popen uses the exact process handle. The desktop's owning job
                # covers the entire tree if the host exits without unwinding.
                if child.poll() is None:
                    child.kill()
                child.wait()
                for worker in workers:
                    worker.join()
            _stop(cancelled)
            _require(not output.bad.is_set() and output.value is not None)
            return output.value


def check(source, cancelled):
    """Strictly decode the one non-cover video track via its inherited file handle."""
    probe = ["-select_streams", "V", "-show_entries",
             "stream=index,codec_name,width,height,nb_frames,start_pts,time_base,duration_ts",
             "-of", "json", *_INPUT]
    meta = _run("ffprobe.exe", probe, source, _probe, cancelled)
    decode_args = ["-xerror", "-nostdin", "-nostats", "-copyts", "-noautorotate",
                   "-err_detect", "explode", "-max_pixels", str(_MAX_PIXELS), *_INPUT,
                   "-map", f"0:{meta['index']}", "-fps_mode", "passthrough",
                   "-enc_time_base", "demux", "-stats_mux_pre", "pipe:1",
                   "-stats_mux_pre_fmt", "{tb} {pts} {size}", "-f", "null", "-"]
    return _run("ffmpeg.exe", decode_args, source, lambda out: _frames(out, meta), cancelled)
