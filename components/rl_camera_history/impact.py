"""Read-only camera review effects. No writer, projection, receipt or media handles."""
from dataclasses import dataclass

from rl_camera.intervals import Opinion, Span
from rl_camera.plane import Point
from rl_sample import SampleSpan
from rl_timeline.index import FrameKey
from .changes import Adjust, Adopt, Confirm, Edit, Link, Remove, Scan, Survey, Undo, require
from .review import current_risk


@dataclass(frozen=True, slots=True)
class Side:
    start: int
    stop: int
    blocked: tuple[str, ...]
    cuts: tuple[str, ...]  # Only on the row containing the actual boundary.


@dataclass(frozen=True, slots=True)
class Band:
    start: int
    stop: int
    span: Span
    last: FrameKey
    targeted: bool
    before: Side
    after: Side


@dataclass(frozen=True, slots=True)
class Source:
    revision: int
    engine: str
    level: str
    coverage: tuple[Span, ...]


@dataclass(frozen=True, slots=True)
class Choice:
    source: int | None  # Scan or manual revision. None denotes a proposed edit.
    event: str
    scope: Span
    level: str
    cut: FrameKey | None
    reason: str
    status: str


@dataclass(frozen=True, slots=True)
class Hazard:
    scan: int
    index: int
    reason: str
    original: Span
    current: Span | None
    adjustment: int | None  # 0 original, None proposed


@dataclass(frozen=True, slots=True)
class Court:
    revision: int | None
    extent: Span
    verified: Span
    target: str
    direction: str
    anchors: tuple[FrameKey, ...]
    corners: tuple[Point, ...]
    net: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class Reference:
    version: int
    sample: Span
    end_pts: int  # Exact clip end, possibly inside the last included frame.
    original_camera: None  # Legacy rows explicitly have no association.
    original_court: None
    added: int | None
    camera: int
    court: int | None
    matches: bool


@dataclass(frozen=True, slots=True)
class State:
    camera: int | None  # 0 absent, None proposed
    pending: tuple[int, ...]
    adopted: tuple[int, ...]
    scanned_ticks: int
    stable: tuple[Span, ...]
    choices: tuple[Choice, ...]
    risks: tuple[Hazard, ...]
    courts: tuple[Court, ...]
    links: tuple[Reference, ...]


@dataclass(frozen=True, slots=True)
class Impact:
    archive: str
    revision: int
    head: int
    rotation: int
    end_pts: int
    kind: str
    target: int | str | None  # Scan/edit, court or quality revision, or event name.
    risk_index: int | None
    required: tuple[Span, ...]
    rebuilt: bool
    scans: tuple[Source, ...]
    before: State
    after: State
    bands: tuple[Band, ...]
    unverified: tuple[str, ...] = ("score", "identity", "training", "retest")


def required_frames(video, action, prior, sample):
    """Validated actions only. Shared with final observed-frame checks."""
    if type(action) is Edit:
        if action.opinion.cut is None:
            return (action.opinion.scope,)
        i = video.ordinal(action.opinion.cut)
        return (Span.frames(video, i-1, i+1),)
    if type(action) is Adjust:
        if prior is None:
            return ()
        if action.span is None:
            return (prior,)
        a, b = prior.bounds(video)
        c, d = action.span.bounds(video)
        return tuple(Span.frames(video, lo, hi) for lo, hi in ((a, min(b, c)), (max(a, d), b))
                     if lo < hi)
    if type(action) is Confirm:
        return (action.span,)
    if type(action) is Survey:
        return tuple(Span.frames(video, i, i+1) for i in map(video.ordinal, action.anchors))
    if type(action) is Link:
        require(type(sample) is Span, "missing review sample")
        return (sample,)
    require(type(action) in (Scan, Adopt, Undo, Remove), "unsupported action")
    return ()


def _bands(before, after, spans, poll):
    """Walk section and selection endpoints, never materialize a row per frame."""
    video = before.video
    targets = sorted(s.bounds(video) for s in spans)
    boundaries = []
    for start, stop in targets:
        poll()
        if boundaries and start <= boundaries[-1]:
            boundaries[-1] = max(boundaries[-1], stop)
        else:
            boundaries.extend((start, stop))

    i = j = k = start = 0
    while start < len(video):
        poll()
        left, right = before.sections[i], after.sections[j]
        if k < len(boundaries) and boundaries[k] == start:
            k += 1
        end = boundaries[k] if k < len(boundaries) else len(video)
        stop = min(left.stop, right.stop, end)

        def side(part):
            return Side(part.start, part.stop, part.blocked, part.cuts if start == part.start else ())

        yield Band(start, stop, Span.frames(video, start, stop), video.key_at(stop-1),
                   bool(k % 2), side(left), side(right))
        i += left.stop == stop
        j += right.stop == stop
        start = stop


def _choices(view, scans, proposal, poll):
    # All source claims remain visible. Only the latest active manual choice for
    # each event participates, exactly as in review._rebuild.
    manual = {}
    for revision, item in view.edits:
        poll()
        if type(item) is Opinion:
            manual[item.event] = (None if revision == proposal else revision, item)
    claims = [(n, o) for n in view.adopted for o in scans[n].evidence.opinions]
    claims.extend(manual.values())
    strongest = {}
    for _, item in claims:
        poll()
        level, positions = strongest.get(item.event, (0, None))
        if item.level.value > level:
            strongest[item.event] = item.level.value, {item.cut}
        elif item.level.value == level:
            positions.add(item.cut)
    for n, item in claims:
        poll()
        level, positions = strongest[item.event]
        if level > item.level.value:
            state = "overridden"
        else:
            state = "conflict" if len(positions) > 1 else "effective"
        yield Choice(n, item.event, item.scope, item.level.name, item.cut, item.reason, state)


def _hazards(view, scans, proposal, poll):
    changes = {}
    for revision, item in view.edits:
        poll()
        if type(item) is Adjust:
            changes[item.scan, item.index] = (None if revision == proposal else revision), item.span
    for n in view.adopted:
        for i, item in enumerate(scans[n].evidence.risks):
            poll()
            revision, active = changes.get((n, i), (0, item.span))
            yield Hazard(n, i, item.reason, item.span, active, revision)


def _state(view, scans, lookup, additions, proposal, poll):
    courts = []
    active = set()
    for survey in view.courts:
        poll()
        binding = survey.binding
        active.add(binding.court)
        courts.append(Court(lookup[binding.court], survey.extent, survey.verified,
                            binding.target, binding.direction, survey.anchors,
                            survey.plane.corners, survey.plane.net))
    links = []
    for link in view.links:
        poll()
        matches = link.camera == view.camera and (link.court is None or link.court in active)
        video = view.chart.video
        clip = SampleSpan(video, video.elapsed(link.sample.start))
        links.append(Reference(link.version, link.sample, clip.end_pts, None, None, additions.get(link),
                               lookup[link.camera], lookup[link.court] if link.court else None, matches))
    return State(lookup[view.camera] if view.camera else 0, view.pending, view.adopted,
                 view.chart.scanned_ticks, view.chart.evidence.stable,
                 tuple(_choices(view, scans, proposal, poll)),
                 tuple(_hazards(view, scans, proposal, poll)), tuple(courts), tuple(links))


def _selection(action, old, new, scans, lookup):
    if type(action) is Adopt:
        return action.scan, scans[action.scan].evidence.scans
    if type(action) is Confirm:
        return None, (action.span,)
    if type(action) is Survey:
        return None, (action.extent,)
    if type(action) is Link:
        return action.version, (new.links[-1].sample,)
    if type(action) is Remove:
        return lookup[action.court], tuple(c.extent for c in old.courts if c.binding.court == action.court)
    if type(action) is Edit:
        return action.opinion.event, (action.opinion.scope,)
    if type(action) is Undo:
        _, item = old.edits[-1]
        if type(item) is Opinion:
            return action.edit, (item.scope,)
        target = action.edit
    else:
        item, target = action, action.scan
    # An adjusted risk can extend beyond its original scope on either side.
    spans = tuple(current_risk(v, scans, item.scan, item.index) for v in (old, new))
    return target, tuple(s for s in spans if s is not None)


def compare(status, kind, action, old, new, scans, operations, additions, poll):
    lookup = {_PROPOSED: None}
    for _, receipt in operations.values():
        poll()
        lookup[receipt.seal] = receipt.revision
    proposal = status.revision + 1
    target, spans = _selection(action, old, new, scans, lookup)
    prior = current_risk(old, scans, action.scan, action.index) if type(action) is Adjust else None
    sample = new.links[-1].sample if type(action) is Link else None
    required = required_frames(status.video, action, prior, sample)
    sources = tuple(Source(n, scan.engine, scan.level.name, scan.evidence.scans)
                    for n, scan in scans.items())
    video = status.video
    end_pts = video.key_at(0).pts + int(video.duration / video.time_base)
    return Impact(status.archive, status.revision, status.head.revision, status.rotation, end_pts,
                  kind, target, action.index if type(action) is Adjust else None,
                  required, old.camera != new.camera, sources,
                  _state(old, scans, lookup, additions, proposal, poll),
                  _state(new, scans, lookup, additions, proposal, poll),
                  tuple(_bands(old.chart, new.chart, spans, poll)))


# Only used inside the reducer. Cannot be a canonical seal, never exposed.
_PROPOSED = "proposed"
