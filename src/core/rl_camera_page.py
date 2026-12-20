"""Bounded display projection of a fully verified, detached camera branch."""
from rl_library import argument, check_cancel, valid_hash

_FIELDS = {"fingerprint", "view", "event", "offset", "limit"}
_SCAN = ("scans", "stable", "risks", "opinions")


def validate(body):
    if not (type(body) is dict and body.keys() == _FIELDS and valid_hash(body["fingerprint"])
            and type(body["limit"]) is int and 1 <= body["limit"] <= 20
            and type(body["offset"]) is int and 0 <= body["offset"] < 10**12
            and body["offset"] % body["limit"] == 0):
        raise ValueError("camera page")
    view, parent = body["view"], body["event"]
    if view in ("events", "sections") and parent is None:
        return
    if view in (*_SCAN, "anchors") and type(parent) is int and 0 < parent < 10**12:
        return
    raise ValueError("camera view")


def _pts(frame):
    return None if frame is None else str(frame.pts)


def _span(value):
    return dict(first=_pts(value.start), stop=_pts(value.stop))


def _opinion(value):
    return dict(span=_span(value.scope), cut=_pts(value.cut), reason=value.reason, level=value.level.name)


def _event(row, h, surveys):
    kind, rev, value = row.kind, row.revision, row.detail
    item = dict(kind=kind, revision=rev)
    if kind == "scan":
        item.update(level=value.level.name, pending=rev in h.pending,
                    counts={name: len(getattr(value.evidence, name)) for name in _SCAN})
    elif kind == "adopt":
        item.update(scan=value.scan)
    elif kind == "edit":
        item.update(_opinion(value.opinion), undone=rev not in h.active_edits)
    elif kind == "adjust":
        item.update(scan=value.scan, index=value.index, undone=rev not in h.active_edits,
                    span=None if value.span is None else _span(value.span))
    elif kind == "undo":
        item.update(edit=value.edit)
    elif kind == "confirm":
        item.update(span=_span(value.span))
    elif kind == "survey":
        item.update(span=_span(value.extent), anchors=len(value.anchors), direction=value.direction,
                    retained=value.court in h.courts)
    elif kind == "remove":
        item.update(survey=surveys[value.court])
    elif kind == "link":
        item.update(first=_pts(value.first), review=value.version,
                    survey=None if value.court is None else surveys[value.court])
    else:
        raise ValueError("unknown event")
    return item


def _section(part):
    return dict(start=part.start, stop=part.stop, ticks=str(part.ticks), span=_span(part.span),
                blocked=list(part.blocked), cuts=list(part.cuts))


def _child(view, value):
    if view == "anchors":
        return dict(pts=_pts(value))
    if view == "opinions":
        return _opinion(value)
    if view == "risks":
        return dict(span=_span(value.span), reason=value.reason)
    return dict(span=_span(value))


def page(body, history, supported, cancelled):
    view, start = body["view"], body["offset"]
    stop = start + body["limit"]
    result = dict(body, state="history", availability="unsupported" if not supported else "empty",
                  total=0, rows=[], summary=None)
    if history is None:
        argument(body["event"] is None)
        return result

    h = history
    result.update(availability="available",
                  summary=dict(head=h.head.revision, frames=h.frames, stream=h.scope.stream,
                               rotation=h.scope.rotation, first=str(h.first_pts), end=str(h.end_pts),
                               numerator=str(h.time_base.numerator), denominator=str(h.time_base.denominator),
                               events=len(h.events), sections=len(h.sections), pending=len(h.pending),
                               links=len(h.links)))
    if view == "events":
        total = len(h.events)
        take = h.events[max(0, total-stop):max(0, total-start)]
        surveys = {}
        if any(row.kind in ("link", "remove") for row in take):
            for row in h.events:
                check_cancel(cancelled)
                if row.kind == "survey":
                    surveys[row.detail.court] = row.revision
        rows = [_event(row, h, surveys) for row in reversed(take)]
    elif view == "sections":
        total = len(h.sections)
        rows = [_section(row) for row in h.sections[start:stop]]
    else:
        for row in h.events:
            check_cancel(cancelled)
            if row.revision == body["event"]:
                break
        else:
            argument(False)
        # An event from another branch, or of the wrong type, is never a cursor.
        argument(row.kind == ("survey" if view == "anchors" else "scan"))
        values = row.detail.anchors if view == "anchors" else getattr(row.detail.evidence, view)
        total = len(values)
        rows = [dict(_child(view, row), position=i) for i, row in enumerate(values[start:stop], start)]
    result.update(total=total, rows=rows)
    return result
