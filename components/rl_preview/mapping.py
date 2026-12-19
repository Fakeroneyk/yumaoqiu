"""Validate a complete transcoded window before exposing any frame lookups."""
from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
import re
from typing import TYPE_CHECKING

from rl_timeline.index import FrameKey, Timeline

if TYPE_CHECKING:
    from rl_sample import SampleSpan


_LIMIT = 65_536
_LINE = 128
# FFmpeg -stats_enc_pre_fmt:v "{n} {pts} {ptsi} {tb} {tbi}".
_ROW = re.compile(rb"([0-9]{1,5}) (0|[1-9][0-9]{0,18}) (-?[0-9]{1,19}) "
                  rb"([1-9][0-9]{0,9})/([1-9][0-9]{0,9}) ([0-9]{1,10}/[0-9]{1,10})\r?\n")


def _decimal(value: int) -> bytes:
    return str(value).encode("ascii")


def _validate(source: Timeline, preview: Timeline, start: int, stats: bytes) -> None:
    if type(stats) is not bytes or len(stats) > _LINE * len(preview):
        raise ValueError("encoder record size")
    lines = BytesIO(stats)
    base = source.time_base
    original = _decimal(base.numerator) + b"/" + _decimal(base.denominator)
    origin = source.key_at(start).pts
    clock_fields = None
    for i in range(len(preview)):
        row = _ROW.fullmatch(lines.readline(_LINE + 1))
        if row is None:
            raise ValueError("encoder record")
        number, encoded, raw, num, den, input_clock = row.groups()
        pts = source.key_at(start + i).pts
        if number != _decimal(i) or raw != _decimal(pts) or input_clock != original:
            raise ValueError("source correspondence")
        if clock_fields is None:
            clock_fields = num, den
            a, b = int(num), int(den)
            clock = Fraction(a, b)
            if max(a, b) >= 2**31 or (clock.numerator, clock.denominator) != (a, b):
                raise ValueError("encoder clock")
        elif (num, den) != clock_fields:
            raise ValueError("encoder clock changed")
        relative = (pts - origin) * base
        value = int(encoded)
        if (value >= 2**63 or value * clock != relative
                or preview.key_at(i).pts * preview.time_base != relative):
            raise ValueError("preview correspondence")
    if lines.read(1):
        raise ValueError("extra encoder record")


@dataclass(frozen=True, slots=True, init=False, eq=False, repr=False)
class PreviewMap:
    """One verified, frame-aligned window. The owner supplies both locked timelines.

    Frame times alone do not authenticate images. The caller must use the
    original encoder log and the expected output digest from the same job.
    """
    source: Timeline
    preview: Timeline
    stats: bytes
    _start: int

    def __init__(self, source: Timeline, preview: Timeline, first: FrameKey, last: FrameKey,
                 preview_id: str, stats: bytes, *, sample: "SampleSpan | None" = None):
        if type(source) is not Timeline or type(preview) is not Timeline:
            raise ValueError("timeline")
        if (type(preview_id) is not str or preview_id != preview.fingerprint
                or preview_id == source.fingerprint or preview.stream != 0):
            raise ValueError("preview identity")
        if sample is not None:
            from rl_sample import SampleSpan

            if type(sample) is not SampleSpan:
                raise ValueError("sample")
            sample.validate(source, first, last)
        start = source.ordinal(first)
        stop = source.ordinal(last) + 1
        if not 1 <= stop - start <= _LIMIT or stop - start != len(preview):
            raise ValueError("window length")
        end = source.duration if stop == len(source) else source.elapsed(source.key_at(stop))
        if sample is not None:
            # Only the verified camera sample can shorten the final display interval.
            if not source.elapsed(last) < sample.stop <= end:
                raise ValueError("sample end")
            end = sample.stop
        if preview.duration != end - source.elapsed(first):
            raise ValueError("window duration")
        _validate(source, preview, start, stats)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "preview", preview)
        object.__setattr__(self, "stats", stats)
        object.__setattr__(self, "_start", start)

    def __len__(self) -> int:
        return len(self.preview)

    def to_source(self, preview_key: FrameKey) -> FrameKey:
        return self.source.key_at(self._start + self.preview.ordinal(preview_key))

    def to_preview(self, source_key: FrameKey) -> FrameKey:
        return self.preview.key_at(self.source.ordinal(source_key) - self._start)

    def at(self, t: Fraction) -> FrameKey:
        """Resolve a preview-relative replay position, including the exact end."""
        return self.to_source(self.preview.seek(t)[1])
