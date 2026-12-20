"""Deterministic camera and court transitions. No writer or media privileges."""
from bisect import bisect_left
from dataclasses import dataclass, replace

from rl_camera import calibration
from rl_camera.calibration import Binding, Calibration
from rl_camera.intervals import Chart, Evidence, Level, Opinion, Span, partition
from .changes import Adjust, Adopt, Confirm, Edit, Link, Remove, Scan, Survey, Undo, require


@dataclass(frozen=True, slots=True)
class Association:
    version: int
    sample: Span
    row_digest: str
    camera: str
    court: str | None


@dataclass(frozen=True, slots=True)
class View:
    chart: Chart
    camera: str | None = None
    pending: tuple[int, ...] = ()
    adopted: tuple[int, ...] = ()
    edits: tuple[tuple[int, Opinion | Adjust], ...] = ()
    courts: tuple[Calibration, ...] = ()
    links: tuple[Association, ...] = ()


def _coverage(chart):
    """Index holes once so validation does not rescan the chart per claim."""
    holes = [(part.start, part.stop) for part in chart.sections if "unscanned" in part.blocked]

    def covered(span):
        start, stop = span.bounds(chart.video)
        i = bisect_left(holes, (stop,))-1
        return i < 0 or holes[i][1] <= start

    return covered


def _check_scan(video, scan, cancelled):
    e = scan.evidence
    require(e.scans and not e.stable, "scan cannot confirm stability")
    chart = partition(video, e, cancelled=cancelled)
    covered = _coverage(chart)
    require(all(covered(risk.span) for risk in e.risks), "risk outside scan")
    for claim in e.opinions:
        require(claim.level is scan.level and covered(claim.scope), "unobserved or mixed scan")


def _rebuild(view, scans, version, cancelled):
    # Keep every raw claim. Only the latest outstanding manual opinion for
    # that event participates in the sweep, including after a reversal.
    latest = {item.event: item for _, item in view.edits if type(item) is Opinion}
    overrides = {(a.scan, a.index): a.span for _, a in view.edits if type(a) is Adjust}
    risks = []
    for n in view.adopted:
        for i, risk in enumerate(scans[n].evidence.risks):
            span = overrides.get((n, i), risk.span)
            if span is not None:
                risks.append(replace(risk, span=span))
    inputs = [scans[n].evidence for n in view.adopted]
    e = Evidence(scans=tuple(s for batch in inputs for s in batch.scans),
                 risks=tuple(risks),
                 opinions=tuple(o for batch in inputs for o in batch.opinions) + tuple(latest.values()))
    # No resurrection of old confirmations, even if the new cuts are identical.
    chart = partition(view.chart.video, e, cancelled=cancelled)
    return replace(view, chart=chart, camera=version, courts=())


def _stable(chart, span):
    _, end = span.bounds(chart.video)
    part = chart.at(span.start)
    require(end <= part.stop and not part.blocked, "single verified section")
    return part


def _survey(view, action, version, rotation):
    part = _stable(view.chart, action.extent)
    require(len(set(action.anchors)) == len(action.anchors), "duplicate anchors")
    binding = Binding(view.camera, version, action.target, action.direction, rotation, action.parameters)
    candidate = Calibration(binding, action.extent, part.span, action.anchors, action.plane)
    require(not calibration.refusals(view.chart, action.extent, candidate, binding), "ineligible survey")
    # Re-selecting a court invalidates that section's previous selection only.
    remaining = tuple(c for c in view.courts if c.verified != part.span)
    return replace(view, courts=remaining+(candidate,))


def _link(view, action, revision, archive, read_page):
    from .legacy import resolve
    require(callable(read_page) and action.version < revision, "existing review required")
    sample, digest = resolve(view.chart.video, archive, action.first, action.version, read_page)
    require(digest == action.row_digest, "changed review")
    _stable(view.chart, sample)
    if action.court is not None:
        selected = next((c for c in view.courts if c.binding.court == action.court), None)
        require(selected is not None and not calibration.refusals(view.chart, sample, selected,
                                                                 selected.binding), "review crosses court")
    link = Association(action.version, sample, digest, view.camera, action.court)
    require(link not in view.links, "duplicate association")
    return replace(view, links=view.links+(link,))


def current_risk(view, scans, scan, index):
    """Resolve the last active manual range, including a prior dismissal."""
    require(type(scan) is int and scan in view.adopted, "unaccepted risk")
    risks = scans[scan].evidence.risks
    require(type(index) is int and 0 <= index < len(risks), "missing risk")
    for _, item in reversed(view.edits):
        if type(item) is Adjust and (item.scan, item.index) == (scan, index):
            return item.span
    return risks[index].span


def advance(view, action, scans, revision, version, rotation, archive, read_page, cancelled):
    video = view.chart.video
    if type(action) is Scan:
        _check_scan(video, action, cancelled)
        return replace(view, pending=view.pending+(revision,))
    if type(action) is Adopt:
        require(action.scan in view.pending, "unknown or already adopted")
        proposed = replace(view, pending=tuple(v for v in view.pending if v != action.scan),
                           adopted=view.adopted+(action.scan,))
        return _rebuild(proposed, scans, version, cancelled)
    if type(action) is Edit:
        proposal = action.opinion
        require(proposal.level is Level.MANUAL, "manual decision")
        known = [o for o in view.chart.evidence.opinions if o.event == proposal.event]
        require(known or proposal.cut is not None, "no such event")
        require(proposal not in known, "unchanged edit")
        proposed = replace(view, edits=view.edits+((revision, proposal),))
        return _rebuild(proposed, scans, version, cancelled)
    if type(action) is Adjust:
        prior = current_risk(view, scans, action.scan, action.index)
        evidence = scans[action.scan].evidence
        require(prior != action.span, "unchanged risk")
        if action.span is not None:
            original = partition(video, evidence, cancelled=cancelled)
            a, b = evidence.risks[action.index].span.bounds(video)
            left, right = action.span.bounds(video)
            require(max(a, left) < min(b, right), "different event")
            require(_coverage(original)(action.span), "risk moved outside scan")
        proposed = replace(view, edits=view.edits+((revision, action),))
        return _rebuild(proposed, scans, version, cancelled)
    if type(action) is Undo:
        require(view.edits and view.edits[-1][0] == action.edit, "not the latest manual edit")
        return _rebuild(replace(view, edits=view.edits[:-1]), scans, version, cancelled)
    require(not view.pending and view.camera is not None, "unresolved scans")
    if type(action) is Confirm:
        old = view.chart.evidence
        require(action.span not in old.stable, "already confirmed")
        evidence = replace(old, stable=old.stable+(action.span,))
        chart = partition(video, evidence, cancelled=cancelled)
        _stable(chart, action.span)
        # Confirmation is a new receipt within the same camera version.
        # Bridging two stable runs changes the verified span on both sides.
        kept = tuple(c for c in view.courts
                     if not calibration.refusals(chart, c.extent, c, c.binding))
        return replace(view, chart=chart, courts=kept)
    if type(action) is Survey:
        return _survey(view, action, version, rotation)
    if type(action) is Remove:
        kept = tuple(c for c in view.courts if c.binding.court != action.court)
        require(len(kept) < len(view.courts), "inactive court")
        return replace(view, courts=kept)
    if type(action) is Link:
        return _link(view, action, revision, archive, read_page)
    raise ValueError("unknown revision")
