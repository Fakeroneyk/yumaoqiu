"""Pair source frames on the intersection of two anchor-relative clocks."""
from dataclasses import dataclass, field
from fractions import Fraction

from rl_timeline.index import FrameKey, Timeline


_MAX_SKEW = Fraction(1, 50)


class NoOverlap(ValueError):
    """The comparison needs new bounds, anchors or an offset."""


class SkewError(ValueError):
    """Pause synchronized review here. No usable second frame is supplied."""

    def __init__(self, relative: Fraction, skew: Fraction):
        self.relative = relative
        self.skew = skew
        super().__init__(relative, skew)


@dataclass(frozen=True, slots=True)
class Pair:
    left: FrameKey
    right: FrameKey
    relative: Fraction
    skew: Fraction


@dataclass(frozen=True, slots=True)
class Span:
    """Inclusive source keys with elapsed-time bounds [start, stop)."""

    index: Timeline
    first: FrameKey
    last: FrameKey
    anchor: FrameKey
    start: Fraction = field(init=False)
    stop: Fraction = field(init=False)
    pivot: Fraction = field(init=False)

    def __post_init__(self):
        index = self.index
        if type(index) is not Timeline:
            raise ValueError("timeline")
        first = index.ordinal(self.first)
        after = index.ordinal(self.last) + 1
        if not first <= index.ordinal(self.anchor) < after:
            raise ValueError("anchor outside span")
        end = index.duration if after == len(index) else index.elapsed(index.key_at(after))
        object.__setattr__(self, "start", index.elapsed(self.first))
        object.__setattr__(self, "stop", end)
        object.__setattr__(self, "pivot", index.elapsed(self.anchor))


def _check_consistency(a: Timeline, b: Timeline) -> None:
    if a is b or a.fingerprint != b.fingerprint or a.stream != b.stream:
        return
    # Two independent reads of the same stream must agree on the entire index.
    # Compare its packed immutable data once, without allocating frame objects.
    if (a.time_base != b.time_base or a.duration != b.duration
            or a._timestamps != b._timestamps or a._anchors != b._anchors):
        raise ValueError("inconsistent source timelines")


@dataclass(frozen=True, slots=True)
class Alignment:
    """The left stream is the master. Positive offset advances the right stream."""

    left: Span
    right: Span
    offset: Fraction = Fraction(0)
    lower: Fraction = field(init=False)
    upper: Fraction = field(init=False)
    left_range: range = field(init=False)
    right_range: range = field(init=False)

    def __post_init__(self):
        a, b = self.left, self.right
        if type(a) is not Span or type(b) is not Span or type(self.offset) is not Fraction:
            raise ValueError("alignment")
        _check_consistency(a.index, b.index)
        base = b.pivot + self.offset
        lo = max(a.start - a.pivot, b.start - base)
        hi = min(a.stop - a.pivot, b.stop - base)
        if lo >= hi:
            raise NoOverlap("empty interval")
        left = a.index.window(lo + a.pivot, hi + a.pivot)
        right = b.index.window(lo + base, hi + base)
        if not left or not right:
            raise NoOverlap("no frame starts in common interval")
        object.__setattr__(self, "lower", lo)
        object.__setattr__(self, "upper", hi)
        object.__setattr__(self, "left_range", left)
        object.__setattr__(self, "right_range", right)

    def match(self, left_key: FrameKey) -> Pair:
        """Return the nearest eligible pair, keeping ties on the earlier B frame."""
        a, b = self.left, self.right
        if a.index.ordinal(left_key) not in self.left_range:
            raise ValueError("master frame outside common interval")
        relative = a.index.elapsed(left_key) - a.pivot
        target = b.pivot + self.offset + relative
        # window.start is the first ordinal at or after target, even for an
        # empty tail. Neither neighbor may come from outside the intersection.
        after = b.index.window(target, b.stop).start
        best = None
        for i in (after - 1, after):
            if i in self.right_range:
                candidate = b.index.key_at(i)
                delta = b.index.elapsed(candidate) - target
                if best is None or abs(delta) < abs(best[1]):
                    best = candidate, delta
        if best is None:
            raise NoOverlap("no eligible neighbor")
        right_key, skew = best
        if abs(skew) > _MAX_SKEW:
            raise SkewError(relative, skew)
        return Pair(left_key, right_key, relative, skew)
