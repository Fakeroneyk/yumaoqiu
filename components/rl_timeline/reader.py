"""Decode evidence by source PTS. The owner keeps a pinned, read-only file open."""
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
import re
import threading

import rl_ingest as ingest
import rl_media as media
from rl_media import IngestError

from .index import FrameKey, Timeline


_FRAME = re.compile(
    rb"frame\|stream_index=([0-9]{1,2})\|key_frame=([01])\|pts=(-?[0-9]{1,19})"
    rb"\|duration=(N/A|[0-9]{1,19})\|width=([0-9]{1,4})\|height=([0-9]{1,4})\|?\r?\n"
)
_PROBE = ["-select_streams", "V", "-show_entries",
          "stream=index,codec_name,width,height,nb_frames,start_pts,time_base,duration_ts",
          "-of", "json", *media._INPUT]
_DECODE = ["-err_detect", "explode", "-max_pixels", str(media._MAX_PIXELS)]
_SCAN = ["-select_streams", "V", "-show_frames", "-show_entries",
         "frame=stream_index,key_frame,pts,duration,width,height:frame_side_data=",
         "-of", "compact=p=1:nk=0", *_DECODE, *media._INPUT]


def _rows(out, meta):
    expected = int(meta["nb_frames"])
    count = 0
    while line := out.readline(192):
        match = _FRAME.fullmatch(line)
        media._require(match is not None)
        stream, key, raw, duration, width, height = match.groups()
        pts = int(raw)
        media._require(count < expected and int(stream) == meta["index"]
                       and int(width) == meta["width"] and int(height) == meta["height"]
                       and (count or pts == meta["start_pts"]))
        count += 1
        yield pts, key == b"1", None if duration == b"N/A" else int(duration)
    media._require(count == expected)


def _timeline(out, meta, fingerprint):
    return Timeline(fingerprint, meta["index"], Fraction(meta["time_base"]), _rows(out, meta))


def _picture(out, size):
    pixels = out.read(size + 1)
    media._require(len(pixels) == size)
    return pixels


def _command(anchor, first, target):
    args = ["-xerror", "-nostdin", "-nostats", "-copyts", "-noautorotate", *_DECODE]
    # Timestamp seeks are in absolute microseconds. Floor toward the previous
    # sync sample. Keep preroll so the exact test still runs in source ticks.
    if anchor != first:
        micros = anchor.pts * anchor.time_base * 1_000_000
        us = micros.numerator // micros.denominator
        if 0 < us < (1 << 63):
            args += ["-seek_timestamp", "1", "-ss", f"{us}us", "-noaccurate_seek"]
    pts = target.pts
    media._require(pts < (1 << 63) - 1)
    return [*args, *media._INPUT, "-map", f"0:{target.stream}", "-an",
            "-vf", f"trim=start_pts={pts}:end_pts={pts + 1}", "-frames:v", "1",
            "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-threads:v", "1",
            "-f", "rawvideo", "pipe:1"]


@dataclass(frozen=True, slots=True, repr=False)
class Picture:
    key: FrameKey
    width: int
    height: int
    rgb24: bytes


def _identity(source):
    return ingest._identity(ingest._handle(source))


class _Video:
    def __init__(self, source, identity, cancelled, meta, index, tools=None):
        self._source = source
        self._identity = identity
        self._cancelled = cancelled
        self._width = meta["width"]
        self._height = meta["height"]
        self._index = index
        self._tools = tools
        self._lock = threading.Lock()

    @property
    def index(self):
        return self._index

    def _check(self):
        media._stop(self._cancelled)
        if self._source is None or self._source.closed or _identity(self._source) != self._identity:
            raise IngestError("CONFLICT", "changed")

    def _decode(self, anchor, target):
        # An open GOP can depend on pictures preceding a marked keyframe.
        # Keep strict decoding and the same target. After two earlier sync
        # samples, make one final attempt from the start of the stream.
        first = self.index.key_at(0)
        size = self._width * self._height * 3
        for attempt in range(4):
            self._check()
            args = _command(anchor, first, target)
            try:
                run = media._run if self._tools is None else self._tools.run
                return run("ffmpeg.exe", args, self._source,
                           lambda out: _picture(out, size), self._cancelled)
            except IngestError as exc:
                if exc.code != "INVALID" or "-ss" not in args:
                    raise
                if attempt < 2:
                    previous = self.index.key_at(self.index.ordinal(anchor) - 1)
                    anchor, _ = self.index.seek(self.index.elapsed(previous))
                else:
                    anchor = first
        raise IngestError("INVALID", "format")

    def read(self, key):
        if not self._lock.acquire(blocking=False):
            raise IngestError("BUSY", "busy")
        try:
            with ingest._translate():
                self._check()
                anchor, target = self.index.seek(self.index.elapsed(key))
                data = self._decode(anchor, target)
                self._check()
                return Picture(target, self._width, self._height, data)
        finally:
            self._lock.release()

    def close(self):
        with self._lock:
            self._source = None


def open_video(source, fingerprint, cancelled):
    """Exclusively borrow the owner's locked handle. No path or file ownership transfer."""
    return _open_video(source, fingerprint, cancelled, None)


@contextmanager
def _open_video(source, fingerprint, cancelled, tools, *, parallel=False):
    run = media._run if tools is None else tools.run
    with ingest._translate():
        media._stop(cancelled)
        if (source.closed or source.writable() or not source.readable() or not source.seekable()
                or type(fingerprint) is not str or not re.fullmatch("[a-f0-9]{64}", fingerprint)):
            raise IngestError("DENIED", "denied")
        identity = _identity(source)
        actual = ingest._digest(source, identity[-1], cancelled, lambda *_: None, "checking")
        if actual != fingerprint:
            raise IngestError("CONFLICT", "changed")
        meta = run("ffprobe.exe", _PROBE, source, media._probe, cancelled)
        scan = ["-threads", "8", *_SCAN] if parallel else _SCAN
        index = run("ffprobe.exe", scan, source,
                    lambda out: _timeline(out, meta, actual), cancelled)
        video = _Video(source, identity, cancelled, meta, index, tools)
        video._check()
    try:
        yield video
    finally:
        video.close()
