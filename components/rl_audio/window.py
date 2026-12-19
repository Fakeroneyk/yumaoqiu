"""Map inclusive video frame ranges to half-open source PCM intervals."""
from collections.abc import Iterable
from dataclasses import dataclass, field, fields, replace
from fractions import Fraction
import re
from typing import TYPE_CHECKING

from rl_timeline.index import FrameKey, Timeline

if TYPE_CHECKING:
    from rl_sample import SampleSpan


_LIMIT = 1 << 63
_FRAME = 1024


def _identity(fingerprint: str, stream: int) -> None:
    if type(fingerprint) is not str or not re.fullmatch("[a-f0-9]{64}", fingerprint):
        raise ValueError("audio fingerprint")
    if type(stream) is not int or not 0 <= stream < 32:
        raise ValueError("audio stream")


def _position(sample: int) -> int:
    if type(sample) is not int or not -_LIMIT < sample < _LIMIT:
        raise ValueError("sample position")
    return sample


def _boundary(time: Fraction, rate: int) -> int:
    # Nearest sample, with ties towards the later instant even before PTS zero.
    position = time * rate
    return _position((2 * position.numerator + position.denominator) // (2 * position.denominator))


@dataclass(frozen=True, slots=True)
class Track:
    """One contiguous, verified interval. Counts and positions are per channel."""
    fingerprint: str
    stream: int
    rate: int
    channels: int
    start: int
    samples: int

    def __post_init__(self):
        self.validate()

    def validate(self) -> None:
        """Recheck at use sites, even for an already constructed track."""
        if any(not hasattr(self, f.name) for f in fields(Track)):
            raise ValueError("incomplete audio track")
        _identity(self.fingerprint, self.stream)
        if type(self.rate) is not int or self.rate not in (44100, 48000):
            raise ValueError("sample rate")
        if type(self.channels) is not int or self.channels not in (1, 2):
            raise ValueError("channels")
        if _position(self.samples) <= 0:
            raise ValueError("valid samples")
        _position(_position(self.start) + self.samples)


def _verify_frames(frames: Iterable[tuple[int, int]], total: int, valid: int) -> None:
    try:
        iterator = iter(frames)
    except TypeError:
        raise ValueError("decoded frames") from None
    position = 0
    for pair in iterator:
        if type(pair) not in (tuple, list) or len(pair) != 2:
            raise ValueError("decoded frame")
        pts, size = pair
        if type(pts) is not int or pts != position:
            raise ValueError("discontinuous audio")
        if position >= valid:
            raise ValueError("frame beyond valid audio")
        if type(size) is not int or not 1 <= size <= _FRAME:
            raise ValueError("decoded frame size")
        position += size
        if position > total:
            raise ValueError("extra audio frame")
    if position != total:
        raise ValueError("missing audio frames")


@dataclass(frozen=True, slots=True)
class Window:
    """A display window and its measured overlap with the selected track."""
    source: Timeline = field(repr=False)
    first: FrameKey
    last: FrameKey
    track: Track | None
    sample: "SampleSpan | None" = field(default=None, kw_only=True)
    status: str = field(init=False)
    start: int | None = field(init=False, default=None)
    stop: int | None = field(init=False, default=None)
    skip: int | None = field(init=False, default=None)
    offset: int | None = field(init=False, default=None)
    count: int | None = field(init=False, default=None)

    def validate_sample(self) -> None:
        """Only a frame-aligned camera check can truncate the final display interval."""
        if self.sample is not None:
            from rl_sample import SampleSpan
            if type(self.sample) is not SampleSpan:
                raise ValueError("sample span")
            self.sample.validate(self.source, self.first, self.last)

    def validate_track(self) -> None:
        track = self.track
        if track is None:
            return
        if type(track) is not Track:
            raise ValueError("audio track")
        track.validate()
        if track.fingerprint != self.source.fingerprint or track.stream == self.source.stream:
            raise ValueError("audio source")

    def __post_init__(self):
        source, track = self.source, self.track
        if type(source) is not Timeline:
            raise ValueError("video timeline")
        self.validate_sample()
        begin, end = source.ordinal(self.first), source.ordinal(self.last)
        if end < begin:
            raise ValueError("reversed video window")
        self.validate_track()
        if track is None:
            object.__setattr__(self, "status", "absent")
            return
        start = _boundary(self.first.pts * source.time_base, track.rate)
        if self.sample is not None:
            until = self.sample.end_pts * source.time_base
        elif end + 1 < len(source):
            until = source.key_at(end + 1).pts * source.time_base
        else:
            until = source.key_at(0).pts * source.time_base + source.duration
        stop = _boundary(until, track.rate)
        length = _position(stop - start)
        skip = max(0, min(start - track.start, track.samples))
        offset = max(0, min(track.start - start, length))
        count = min(track.samples - skip, length - offset)
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "stop", stop)
        object.__setattr__(self, "skip", skip)
        object.__setattr__(self, "offset", offset)
        object.__setattr__(self, "count", count)
        object.__setattr__(self, "status", "present" if count else "empty")

    def _checked_overlap(self) -> tuple[Track, int]:
        """Rebuild the plan before using its derived fields as PCM bounds."""
        try:
            if type(self) is not Window or type(self.first) is not FrameKey or type(self.last) is not FrameKey:
                raise ValueError("audio window")
            # Reconstruct the keys too. An ordinary window has no SampleSpan
            # to reject a bool or float that compares equal to an integer.
            expected = replace(self, first=replace(self.first), last=replace(self.last))
            if expected.track is None or not expected.count:
                raise ValueError("no audio intersection")
            values = self.start, self.stop, self.skip, self.offset, self.count
            if type(self.status) is not str or any(type(v) is not int for v in values) or self != expected:
                raise ValueError("audio window")
        except (AttributeError, TypeError, IndexError, ArithmeticError):
            raise ValueError("audio window") from None
        return expected.track, expected.count

    def trim(self, preview_id: str, stream: int, decoded: Track,
             frames: Iterable[tuple[int, int]], pcm: bytes) -> bytes:
        """Keep only verified s16le samples of a separately zero-based AAC window."""
        track, count = self._checked_overlap()
        _identity(preview_id, stream)
        if type(decoded) is not Track:
            raise ValueError("preview audio")
        decoded.validate()
        if (preview_id == track.fingerprint
                or decoded.fingerprint != preview_id or decoded.stream != stream
                or decoded.rate != track.rate or decoded.channels != track.channels
                or decoded.start != 0 or decoded.samples != count):
            raise ValueError("preview audio")
        stride = 2 * track.channels
        if type(pcm) is not bytes or len(pcm) % stride:
            raise ValueError("interleaved PCM")
        total = len(pcm) // stride
        if not count <= total < count + _FRAME:
            raise ValueError("decoded length")
        _verify_frames(frames, total, count)
        return pcm[:count * stride]


def plan(source: Timeline, first: FrameKey, last: FrameKey, track: Track | None, *,
         sample: "SampleSpan | None" = None) -> Window:
    return Window(source, first, last, track, sample=sample)
