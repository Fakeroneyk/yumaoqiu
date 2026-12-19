"""Exact, frame-aligned intervals for the ten-second camera check."""
from dataclasses import dataclass
from fractions import Fraction

from rl_timeline.index import FrameKey, Timeline


def _valid_key(key):
    return (type(key) is FrameKey and type(getattr(key, "fingerprint", None)) is str
            and type(getattr(key, "stream", None)) is int and type(getattr(key, "pts", None)) is int
            and type(getattr(key, "time_base", None)) is Fraction)


@dataclass(frozen=True, slots=True, init=False)
class SampleSpan:
    """Relative times are measured from the first video frame, end_pts is absolute."""
    source: Timeline
    position: Fraction
    first: FrameKey
    last: FrameKey
    end_pts: int
    frames: int
    start: Fraction
    stop: Fraction

    def __init__(self, source: Timeline, position: Fraction):
        if type(source) is not Timeline or type(position) is not Fraction:
            raise ValueError("source or time")
        _, first = source.seek(position)
        start = source.elapsed(first)
        stop = min(start + 10, source.duration)
        selected = source.window(start, stop)
        if not 1 <= len(selected) <= 1024:
            raise ValueError("sample frame count")
        last = source.key_at(selected[-1])
        end = first.pts + (stop - start) / source.time_base
        if end.denominator != 1 or not last.pts < end < 2**63:
            raise ValueError("unrepresentable sample end")
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "position", position)
        object.__setattr__(self, "first", first)
        object.__setattr__(self, "last", last)
        object.__setattr__(self, "end_pts", end.numerator)
        object.__setattr__(self, "frames", len(selected))
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "stop", stop)

    @property
    def duration(self) -> Fraction:
        return self.stop - self.start

    def validate(self, source: Timeline, first: FrameKey, last: FrameKey) -> None:
        """Recompute the allowed cut. An arbitrary end time is never a valid override."""
        fields = (("source", Timeline), ("position", Fraction), ("first", FrameKey), ("last", FrameKey),
                  ("frames", int), ("end_pts", int), ("start", Fraction), ("stop", Fraction))
        if (type(self) is not SampleSpan
                or any(type(getattr(self, name, None)) is not kind for name, kind in fields)
                or not all(map(_valid_key, (self.first, self.last, first, last)))
                or self.source is not source or self.first != first or self.last != last
                or self != SampleSpan(source, self.position)):
            raise ValueError("sample identity or bounds")
