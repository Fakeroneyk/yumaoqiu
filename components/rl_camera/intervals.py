"""Resolve supplied camera evidence on a validated source timeline.

No media I/O, geometry, archival decisions or confidence thresholds here.
All intervals use display ordinals internally and exact source keys at entry.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import InitVar, dataclass, field, replace
from enum import Enum
from itertools import pairwise

from rl_timeline.index import FrameKey, Timeline


class Cancelled(Exception):
    """Caller cancelled. Do not publish any partial partition."""


class Level(Enum):
    NORMAL = 1
    FINE = 2
    MANUAL = 3


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _require_index(video):
    _check(type(video) is Timeline, "source timeline")


@dataclass(frozen=True, slots=True)
class Span:
    start: FrameKey
    stop: FrameKey | None  # None is the exclusive end of this source only.

    @classmethod
    def frames(cls, video: Timeline, start: int, stop: int):
        _require_index(video)
        _check(type(start) is int and type(stop) is int
               and 0 <= start < stop <= len(video), "frame range")
        return cls(video.key_at(start), None if stop == len(video) else video.key_at(stop))

    def bounds(self, video: Timeline) -> tuple[int, int]:
        _require_index(video)
        _check(type(self) is Span, "source span")
        a = video.ordinal(self.start)
        b = len(video) if self.stop is None else video.ordinal(self.stop)
        _check(a < b, "empty or reversed")
        return a, b


@dataclass(frozen=True, slots=True)
class Risk:
    span: Span
    reason: str


@dataclass(frozen=True, slots=True)
class Opinion:
    """One choice for an identified change, never a vote about other events."""
    event: str
    scope: Span
    level: Level
    cut: FrameKey | None
    reason: str


@dataclass(frozen=True, slots=True)
class Evidence:
    scans: tuple[Span, ...] = ()
    stable: tuple[Span, ...] = ()
    risks: tuple[Risk, ...] = ()
    opinions: tuple[Opinion, ...] = ()


def _identity(event, level):
    _check(type(event) is str and event.strip() == event and event.isprintable()
           and 0 < len(event) <= 128 and type(level) is Level, "event identity")


def between(video: Timeline, before: FrameKey, after: FrameKey,
            event: str, level: Level) -> Opinion | Risk:
    """The camera changed after one confirmed frame and by the other."""
    _require_index(video)
    _identity(event, level)
    left = video.ordinal(before)
    right = video.ordinal(after)
    _check(left < right, "change order")
    if left + 1 == right:
        return Opinion(event, Span.frames(video, right, right + 1), level, after, "cut")
    return Risk(Span.frames(video, left + 1, right), "uncertain")


@dataclass(frozen=True, slots=True)
class Section:
    start: int
    stop: int
    ticks: int
    blocked: tuple[str, ...]
    cuts: tuple[str, ...]  # Effective reasons at start, not inside this section.
    span: Span


@dataclass(frozen=True, slots=True)
class Chart:
    video: Timeline
    evidence: Evidence
    cancelled: InitVar[Callable[[], bool] | None] = field(default=None, kw_only=True)
    sections: tuple[Section, ...] = field(init=False)
    scanned_ticks: int = field(init=False)

    def __post_init__(self, cancelled):
        sections, ticks = _sweep(self.video, self.evidence, cancelled)
        object.__setattr__(self, "sections", sections)
        object.__setattr__(self, "scanned_ticks", ticks)

    def at(self, frame: FrameKey) -> Section:
        i = self.video.ordinal(frame)
        return self.sections[bisect_right(self.sections, i, key=lambda s: s.start) - 1]


_HAZARDS = {"motion", "fade", "occlusion", "lines", "uncertain"}


def _resolve(video, opinions, add, poll):
    # All claims, even superseded ones, must refer to the correct source.
    groups = {}
    for claim in opinions:
        poll()
        _check(type(claim) is Opinion and type(claim.reason) is str, "opinion")
        _identity(claim.event, claim.level)
        a, b = Span.bounds(claim.scope, video)
        if claim.cut is None:
            _check(claim.reason == "dismiss", "missing cut")
            i = None
        else:
            i = video.ordinal(claim.cut)
            _check(i > 0 and a <= i < b and claim.reason in ("cut", "lines", "motion"),
                   "cut outside scope")
        level = claim.level.value
        old = groups.get(claim.event)
        if old:
            _check((a, b) == old[:2], "event scope changed")
            if old[2] > level:
                continue
            if old[2] == level:
                old[3].add((i, claim.reason))
                continue
        groups[claim.event] = (a, b, level, {(i, claim.reason)})

    cuts = defaultdict(set)
    for a, b, _, choices in groups.values():
        poll()
        positions = {i for i, _ in choices}
        if len(positions) > 1:
            add(a, b, "conflict")
        elif (i := positions.pop()) is not None:
            cuts[i].update(reason for _, reason in choices)
    return cuts


def partition(video: Timeline, evidence: Evidence, *,
              cancelled: Callable[[], bool] | None = None) -> Chart:
    """Sweep only evidence endpoints. A blocked frame always breaks continuity."""
    return Chart(video, evidence, cancelled=cancelled)


def _sweep(video, evidence, cancelled):
    _require_index(video)
    _check(type(evidence) is Evidence and all(type(items) is tuple for items in
           (evidence.scans, evidence.stable, evidence.risks, evidence.opinions)), "evidence")
    _check(cancelled is None or callable(cancelled), "cancellation")

    def poll():
        if cancelled is not None:
            stop = cancelled()
            _check(type(stop) is bool, "cancellation")
            if stop:
                raise Cancelled()

    poll()
    changes = defaultdict(Counter)
    stable_starts = Counter()

    def add(a, b, reason):
        changes[a][reason] += 1
        changes[b][reason] -= 1
        if reason == "stable":
            stable_starts[a] += 1

    for reason, spans in (("scan", evidence.scans), ("stable", evidence.stable)):
        for span in spans:
            poll()
            add(*Span.bounds(span, video), reason)
    for risk in evidence.risks:
        poll()
        _check(type(risk) is Risk and type(risk.reason) is str
               and risk.reason in _HAZARDS, "risk")
        add(*Span.bounds(risk.span, video), risk.reason)
    cuts = _resolve(video, evidence.opinions, add, poll)
    points = sorted({0, len(video)} | changes.keys() | cuts.keys())
    active = Counter()
    sections = []
    scanned = 0
    end = video.key_at(0).pts + int(video.duration / video.time_base)
    for a, b in pairwise(points):
        poll()
        active.update(changes[a])
        blocked = {name for name, count in active.items()
                   if count and name not in ("stable", "scan")}
        if not active["scan"]:
            blocked.add("unscanned")
        if not active["stable"]:
            blocked.add("unstable")
        ticks = (end if b == len(video) else video.key_at(b).pts) - video.key_at(a).pts
        if active["scan"]:
            scanned += ticks
        reasons = tuple(sorted(blocked))
        # Adjacent stable spans alone do not prove continuity across their seam.
        bridge = active["stable"] > stable_starts[a]
        if (sections and a not in cuts and reasons == sections[-1].blocked
                and (blocked or bridge)):
            prev = sections[-1]
            sections[-1] = replace(prev, stop=b, ticks=prev.ticks + ticks,
                                   span=Span.frames(video, prev.start, b))
        else:
            sections.append(Section(a, b, ticks, reasons, tuple(sorted(cuts.get(a, ()))),
                                    Span.frames(video, a, b)))
    poll()
    return tuple(sections), scanned
