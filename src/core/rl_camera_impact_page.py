"""Bounded native-host display of one trusted camera comparison. No wire admission."""
import json

from rl_camera_history.impact import Impact
from rl_wire import RESPONSE_LIMIT

_BOTH = ("bands", "required", "scans")
_STATES = ("pending", "adopted", "stable", "risks", "choices", "courts", "links")
_KEYS = {"view", "side", "parent", "offset", "limit"}


class PageSizeError(ValueError):
    """Request a shorter page of this same comparison."""


def _check(ok):
    if not ok:
        raise ValueError("impact page")


def _poll(cancelled):
    _check(callable(cancelled) and cancelled() is False)


def _span(value):
    if value is None:
        return None
    return dict(first=str(value.start.pts), stop=None if value.stop is None else str(value.stop.pts))


def _section(value):
    return dict(start=value.start, stop=value.stop, blocked=list(value.blocked), cuts=list(value.cuts))


def _points(values):
    return [[f"{n.numerator}/{n.denominator}" for n in point] for point in values]


def _state(value):
    return dict(camera=value.camera, scannedTicks=str(value.scanned_ticks),
                counts={name: len(getattr(value, name)) for name in _STATES})


def _summary(result, events):
    first = result.bands[0].span.start
    target = events[result.target] if result.kind == "edit" else result.target
    return dict(archive=result.archive, revision=result.revision, head=result.head,
                fingerprint=first.fingerprint, stream=first.stream, frames=result.bands[-1].stop,
                numerator=str(first.time_base.numerator), denominator=str(first.time_base.denominator),
                rotation=result.rotation, first=str(first.pts), end=str(result.end_pts),
                kind=result.kind, target=target, riskIndex=result.risk_index, rebuilt=result.rebuilt,
                before=_state(result.before), after=_state(result.after),
                counts={name: len(getattr(result, name)) for name in _BOTH},
                unverified=list(result.unverified))


def _table(result, view, side, parent):
    _check(type(view) is str and (side is None or type(side) is str))
    if view in _BOTH or view == "coverage":
        _check(side is None)
        container = result
    else:
        _check(side in ("before", "after") and (view in _STATES or view == "anchors"))
        container = getattr(result, side)
    if view in ("anchors", "coverage"):
        parents = container.courts if view == "anchors" else container.scans
        _check(type(parent) is int and 0 <= parent < len(parents))
        container = parents[parent]
    else:
        _check(parent is None)
    return getattr(container, view)


class Index:
    """Build display-local numbers once. Avoid rescanning the full clip on each page."""

    def __init__(self, result, cancelled):
        _check(type(result) is Impact)
        _poll(cancelled)
        self._result = result
        self._events = {}
        self._targets = {}
        for state in (result.before, result.after):
            for item in state.choices:
                _poll(cancelled)
                self._events.setdefault(item.event, len(self._events)+1)
            for item in state.courts:
                _poll(cancelled)
                self._targets.setdefault(item.target, len(self._targets)+1)
        _poll(cancelled)

    def _row(self, view, item):
        if view == "bands":
            return dict(start=item.start, stop=item.stop, span=_span(item.span), last=str(item.last.pts),
                        targeted=item.targeted, before=_section(item.before), after=_section(item.after))
        if view == "scans":
            return dict(revision=item.revision, level=item.level, coverage=len(item.coverage))
        if view in ("coverage", "required", "stable"):
            return dict(span=_span(item))
        if view in ("pending", "adopted"):
            return dict(revision=item)
        if view == "choices":
            return dict(source=item.source, event=self._events[item.event], scope=_span(item.scope),
                        level=item.level, cut=None if item.cut is None else str(item.cut.pts),
                        reason=item.reason, status=item.status)
        if view == "risks":
            return dict(scan=item.scan, index=item.index, reason=item.reason, original=_span(item.original),
                        current=_span(item.current), adjustment=item.adjustment)
        if view == "courts":
            return dict(revision=item.revision, extent=_span(item.extent), verified=_span(item.verified),
                        target=self._targets[item.target], direction=item.direction, anchors=len(item.anchors),
                        corners=_points(item.corners), net=_points(item.net))
        if view == "anchors":
            return dict(pts=str(item.pts))
        _check(view == "links")
        return dict(version=item.version, sample=_span(item.sample), end=str(item.end_pts),
                    originalCamera=item.original_camera, originalCourt=item.original_court,
                    added=item.added, camera=item.camera, court=item.court, matches=item.matches)

    def page(self, result, body, cancelled):
        """The host checks selection and authority separately at final delivery."""
        _check(result is self._result and type(body) is dict and body.keys() == _KEYS
               and all(type(key) is str for key in body))
        query = body.copy()
        start, limit = query["offset"], query["limit"]
        _check(type(start) is int and type(limit) is int and 1 <= limit <= 20
               and 0 <= start < 10**12 and start % limit == 0)
        view = query["view"]
        table = _table(result, view, query["side"], query["parent"])
        total = len(table)
        _check(start == 0 or start < total)
        _poll(cancelled)
        rows = []
        for pos in range(start, min(start+limit, total)):
            _poll(cancelled)
            rows.append(dict(position=pos, **self._row(view, table[pos])))
        reply = dict(query, summary=_summary(result, self._events), rows=rows, total=total)
        # Leave room for the host envelope and never truncate large rational coordinates.
        length = len(json.dumps(reply, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
        if length > RESPONSE_LIMIT-4096:
            raise PageSizeError("impact page size")
        _poll(cancelled)
        return reply
