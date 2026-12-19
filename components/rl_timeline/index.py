"""Exact source frame identities and display-order lookups for one video stream."""
from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction
import re


_MAX_FRAMES = 20_000_000
_I64 = 1 << 63


def _check_source(fingerprint: str, stream: int, time_base: Fraction) -> None:
    if type(fingerprint) is not str or not re.fullmatch("[0-9a-f]{64}", fingerprint):
        raise ValueError("fingerprint")
    if type(stream) is not int or not 0 <= stream < 32:
        raise ValueError("stream")
    # FFmpeg AVRational uses signed 32-bit components.
    if (type(time_base) is not Fraction or not 0 < time_base.numerator < 2**31
            or not 0 < time_base.denominator < 2**31):
        raise ValueError("time base")


def _check_pts(pts: int) -> None:
    # INT64_MIN is AV_NOPTS_VALUE.
    if type(pts) is not int or not -_I64 < pts < _I64:
        raise ValueError("pts")


@dataclass(frozen=True, slots=True)
class FrameKey:
    fingerprint: str
    stream: int
    pts: int
    time_base: Fraction

    def __post_init__(self):
        _check_source(self.fingerprint, self.stream, self.time_base)
        _check_pts(self.pts)


@dataclass(frozen=True, slots=True, init=False, eq=False, repr=False)
class Timeline:
    """Immutable index of frame starts and random-access ordinals.

    Consecutive display timestamps delimit the frames. Only the final frame
    needs an explicit duration. The packed arrays are private to this process.
    """
    fingerprint: str
    stream: int
    time_base: Fraction
    duration: Fraction
    _timestamps: bytes
    _anchors: bytes

    def __init__(self, fingerprint: str, stream: int, time_base: Fraction,
                 rows: Iterable[tuple[int, bool, int | None]]):
        _check_source(fingerprint, stream, time_base)
        try:
            iterator = iter(rows)
        except TypeError:
            raise ValueError("frame table") from None

        timestamps = array("q")
        anchors = array("I")
        duration = None
        for ordinal, row in enumerate(iterator):
            if ordinal >= _MAX_FRAMES:
                raise ValueError("too many frames")
            if type(row) not in (tuple, list) or len(row) != 3:
                raise ValueError("frame row")
            pts, keyframe, duration = row
            _check_pts(pts)
            if timestamps and pts <= timestamps[-1]:
                raise ValueError("display order")
            if type(keyframe) is not bool or (ordinal == 0 and not keyframe):
                raise ValueError("keyframe")
            if duration is not None and (type(duration) is not int or not 0 < duration < _I64):
                raise ValueError("frame duration")
            timestamps.append(pts)
            if keyframe:
                anchors.append(ordinal)
        if not timestamps or duration is None:
            raise ValueError("incomplete timeline")

        ticks = timestamps[-1] - timestamps[0] + duration
        object.__setattr__(self, "fingerprint", fingerprint)
        object.__setattr__(self, "stream", stream)
        object.__setattr__(self, "time_base", time_base)
        object.__setattr__(self, "duration", ticks * time_base)
        object.__setattr__(self, "_timestamps", timestamps.tobytes())
        object.__setattr__(self, "_anchors", anchors.tobytes())

    @property
    def _pts(self) -> memoryview:
        return memoryview(self._timestamps).cast("q")

    def __len__(self) -> int:
        return len(self._pts)

    def key_at(self, ordinal: int) -> FrameKey:
        if type(ordinal) is not int or not 0 <= ordinal < len(self):
            raise ValueError("ordinal")
        return FrameKey(self.fingerprint, self.stream, self._pts[ordinal], self.time_base)

    def ordinal(self, key: FrameKey) -> int:
        if (type(key) is not FrameKey or key.fingerprint != self.fingerprint
                or key.stream != self.stream or key.time_base != self.time_base):
            raise ValueError("frame source")
        pts = self._pts
        i = bisect_left(pts, key.pts)
        if i == len(pts) or pts[i] != key.pts:
            raise ValueError("unknown frame")
        return i

    def elapsed(self, key: FrameKey) -> Fraction:
        self.ordinal(key)
        return (key.pts - self._pts[0]) * self.time_base

    def display_ms(self, key: FrameKey) -> int:
        return int(self.elapsed(key) * 1000)

    def segment(self, key: FrameKey) -> int:
        return self.elapsed(key) // 8

    def _check_time(self, time: Fraction) -> None:
        if type(time) is not Fraction or not 0 <= time <= self.duration:
            raise ValueError("video time")

    def window(self, start: Fraction, stop: Fraction) -> range:
        """Ordinals of frame starts in [start, stop), excluding earlier held frames."""
        self._check_time(start)
        self._check_time(stop)
        if start > stop:
            raise ValueError("reversed window")
        pts = self._pts
        return range(bisect_left(pts, pts[0] + start / self.time_base),
                     bisect_left(pts, pts[0] + stop / self.time_base))

    def seek(self, t: Fraction) -> tuple[FrameKey, FrameKey]:
        """Find the preceding decode anchor and the frame displayed at t.

        A replay request exactly at the exclusive endpoint uses the last frame.
        """
        self._check_time(t)
        pts = self._pts
        target = bisect_right(pts, pts[0] + t // self.time_base) - 1
        anchors = memoryview(self._anchors).cast("I")
        anchor = anchors[bisect_right(anchors, target) - 1]
        return self.key_at(anchor), self.key_at(target)
