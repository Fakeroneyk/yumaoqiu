"""One-pass RGB delivery for a pinned source and an already registered timeline."""
from fractions import Fraction
from hashlib import sha256
from io import FileIO
import os
import re
from struct import pack
import subprocess
from threading import Event, Thread
import time

import rl_ingest as ingest
import rl_media as media
from rl_media import IngestError, _require
from . import reader


_TEE = "[f=framehash:hash=sha256:flush_packets=1]pipe:2|[f=rawvideo:flush_packets=1]pipe:1"
_ROW = re.compile(rb"0, +(-?\d{1,19}), +(-?\d{1,19}), +(\d{1,19}), +(\d{1,9}), ([a-f0-9]{64})\n")
_HARD_LIMIT = 21600


def _axis(out, meta, video):
    # Revalidate probe rows directly against the packed index. The packet
    # durations of a reordered GOP are not display intervals. Compare the
    # complete ordered sequence to framehash without keeping another table.
    ticks = video._pts
    anchors = iter(memoryview(video._anchors).cast("I"))
    anchor = next(anchors, None)
    durations = sha256()
    for i, (pts, keyframe, duration) in enumerate(reader._rows(out, meta)):
        _require(pts == ticks[i] and keyframe == (i == anchor)
                 and duration is not None and 0 < duration < 2**63)
        if keyframe:
            anchor = next(anchors, None)
        durations.update(pack("<q", duration))
    _require(anchor is None and (ticks[-1] - ticks[0] + duration) * video.time_base == video.duration)
    return durations.digest()


def _launch(exe, source, video):
    args = ["-v", "error", "-max_alloc", "268435456", "-xerror", "-nostdin", "-nostats",
            "-copyts", "-noautorotate", *reader._DECODE, *media._INPUT,
            "-map", f"0:{video.stream}", "-fps_mode", "passthrough", "-c:v", "rawvideo",
            "-enc_time_base:v", "demux", "-threads:v", "1", "-pix_fmt", "rgb24", "-f", "tee", _TEE]
    try:
        return subprocess.Popen([exe, *args], stdin=source, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=media._BIN, close_fds=True,
                                env={"SystemRoot": os.environ["SystemRoot"]},
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        raise IngestError("UNAVAILABLE", "tool") from None


def _frames(data, side, video, width, height, transport):
    tb = video.time_base
    header = (b"#format: frame checksums\n", b"#version: 2\n", b"#hash: SHA256\n",
              b"#software: Lavf62.13.102\n", b"#tb 0: %d/%d\n" % (tb.numerator, tb.denominator),
              b"#media_type 0: video\n", b"#codec_id 0: rawvideo\n",
              b"#dimensions 0: %dx%d\n" % (width, height))
    for expected in header:
        _require(side.readline(160) == expected)
    _require(re.fullmatch(rb"#sar 0: \d{1,10}/[1-9]\d{0,9}\n", side.readline(160)))
    _require(side.readline(160) == b"#stream#, dts,        pts, duration,     size, hash\n")
    size = width * height * 3
    durations = sha256()
    for i in range(len(video)):
        key = video.key_at(i)
        row = _ROW.fullmatch(side.readline(160))
        _require(row is not None)
        dts, pts, duration, length = map(int, row.groups()[:4])
        _require(dts == pts == key.pts and 0 < duration < 2**63 and length == size)
        durations.update(pack("<q", duration))
        rgb = data.read(size)
        _require(len(rgb) == size and sha256(rgb).hexdigest().encode("ascii") == row[5])
        yield reader.Picture(key, width, height, rgb)
        del rgb
    _require(not side.read(1) and not data.read(1) and durations.digest() == transport)


class _Transfer:
    """A one-frame rendezvous. No user code or archive access on the pipe thread."""

    def __init__(self):
        self.ready = Event()
        self.resume = Event()
        self.stop = Event()
        self.frame = None
        self.complete = False

    def read(self, *args):
        try:
            for frame in _frames(*args):
                self.frame = frame
                del frame
                self.ready.set()
                self.resume.wait()
                self.resume.clear()
                if self.stop.is_set():
                    return
            self.complete = True
        except Exception:
            # Discard diagnostics. Only clean exhaustion of both pipes counts.
            return
        finally:
            self.frame = None
            self.ready.set()


def _pump(proc, check, receive, video, width, height, transport):
    started = last = time.monotonic()

    def poll():
        check()
        now = time.monotonic()
        if now - started >= _HARD_LIMIT or now - last >= media._TIMEOUT:
            raise IngestError("UNAVAILABLE", "timeout")

    transfer = _Transfer()
    worker = Thread(target=transfer.read, args=(proc.stdout, proc.stderr, video, width, height, transport))
    count = 0
    try:
        worker.start()
        while True:
            while not transfer.ready.wait(.04):
                poll()
            poll()
            if transfer.frame is None:
                _require(transfer.complete and count == len(video))
                break
            receive(transfer.frame)
            poll()
            count += 1
            last = time.monotonic()
            transfer.frame = None
            transfer.ready.clear()
            transfer.resume.set()
        while proc.poll() is None:
            poll()
            try:
                proc.wait(timeout=.04)
            except subprocess.TimeoutExpired:
                pass
        _require(proc.returncode == 0)
        poll()
        return count
    finally:
        transfer.stop.set()
        transfer.resume.set()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        if worker.ident is not None:
            worker.join()


def decode(source, video, receive, cancelled):
    """Borrow the same locked file throughout. Discard all work on any failure."""
    if (type(source) is not FileIO or source.closed or source.writable() or not source.readable()
            or not source.seekable() or type(video) is not reader.Timeline
            or not callable(receive) or not callable(cancelled)):
        raise IngestError("DENIED", "denied")

    with ingest._translate():
        identity = reader._identity(source)

        def stopped():
            return cancelled() is not False or source.closed

        def check():
            media._stop(stopped)
            if reader._identity(source) != identity:
                raise IngestError("CONFLICT", "changed")

        check()
        if ingest._digest(source, identity[-1], stopped, lambda *_: None, "checking") != video.fingerprint:
            raise IngestError("CONFLICT", "changed")
        check()
        meta = media._run("ffprobe.exe", reader._PROBE, source, media._probe, stopped)
        _require(meta["index"] == video.stream and Fraction(meta["time_base"]) == video.time_base
                 and int(meta["nb_frames"]) == len(video))
        check()
        transport = media._run("ffprobe.exe", reader._SCAN, source,
                               lambda out: _axis(out, meta, video), stopped)
        check()
        with media._tool("ffmpeg.exe", stopped) as exe:
            source.seek(0)
            check()
            proc = _launch(exe, source, video)
            try:
                with proc:
                    return _pump(proc, check, receive, video, meta["width"], meta["height"], transport)
            finally:
                # Close the Windows process handle even on a retained traceback.
                if proc.returncode is not None:
                    proc._handle.Close()
