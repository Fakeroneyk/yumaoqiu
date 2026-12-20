"""EXP-023B. Score sealed per-clip tables only. No detector or file access."""
from collections import Counter
from itertools import pairwise


# Fixed protocol identities, never event labels or timing. Only A's labels
# supply the reference points, intervals and display timestamps.
_BASE = "play occlusion light cut flash pan lines zoom roll fade repeat side".split()
_SOURCES = {**{name: name for name in _BASE}, "noise": "play", "vfr": "flash", "rot90": "flash"}
_POINTS = ("cut", "lines", "zoom", "roll")
_SPANS = ("pan", "fade", "occlusion")
_KINDS = (*_POINTS, *_SPANS, "unknown", "none")
_COUNT = 24
_TICKS_PER_MINUTE = 60_000 * 60


def _require(ok, label):
    if not ok:
        raise ValueError(label)


def _rows(value, width):
    _require(type(value) is list and all(type(row) is list and len(row) == width for row in value),
             "row shape")
    return value


def _interval(start, stop):
    _require(type(start) is type(stop) is int and 0 <= start < stop <= _COUNT, "span")
    return range(start, stop)


def _truth(name, plan):
    _require(type(plan) is dict and type(plan.get("source")) is str and plan["source"] == _SOURCES[name],
             "sample source")
    pts = plan.get("pts")
    _require(type(pts) is list and len(pts) == _COUNT, "display frame count")
    axis = pts + [plan.get("stop")]
    _require(all(type(t) is int and -(1 << 63) < t < 1 << 63 for t in axis)
             and all(a < b for a, b in pairwise(axis)), "display timestamps")
    points = set()
    for kind in _POINTS:
        values = plan.get("cuts" if kind == "cut" else kind)
        _require(type(values) is list and all(type(i) is int and 0 < i < _COUNT for i in values)
                 and values == sorted(set(values)), "truth points")
        points.update((kind, i) for i in values)
    spans = {kind: set() for kind in _SPANS}
    for kind in _SPANS:
        for start, stop in _rows(plan.get(kind), 2):
            spans[kind].update(_interval(start, stop))
    return axis, points, spans


def _observations(result):
    _require(type(result) is dict and result.keys() == {"visited", "points", "spans", "gaps"}, "result")
    ids = result["visited"]
    _require(type(ids) is list and all(type(i) is int and 0 <= i < _COUNT for i in ids)
             and len(ids) >= 2 and ids == sorted(set(ids)), "access order")
    edges = {b for a, b in pairwise(ids) if b == a+1}
    expected = {(a, b) for a, b in pairwise(ids) if b > a+1}
    gaps = {}
    for a, b, kind in _rows(result["gaps"], 3):
        _require(type(a) is type(b) is int and (a, b) in expected and (a, b) not in gaps
                 and type(kind) is str and kind in _KINDS, "gap")
        gaps[a, b] = kind
    _require(gaps.keys() == expected, "missing gap")
    points = Counter()
    for kind, index in _rows(result["points"], 2):
        _require(type(kind) is str and kind in _POINTS and type(index) is int and index in edges,
                 "unobserved or invalid boundary")
        points[kind, index] += 1
    spans = {kind: set() for kind in (*_SPANS, "unknown")}
    for kind, start, stop in _rows(result["spans"], 3):
        _require(type(kind) is str and kind in spans, "span kind")
        spans[kind].update(_interval(start, stop))
    return set(ids), edges, gaps, points, spans


def _sum(values):
    """Combine only additive integer measures, before computing rates."""
    if type(values[0]) is int:
        return sum(values)
    return {key: _sum([value[key] for value in values]) for key in values[0]}


def _point_counts(truth, found, edges):
    expected = {(kind, i) for kind, i in truth if i in edges}
    stats = {}
    for kind in _POINTS:
        actual = {p for p in found if p[0] == kind}
        wanted = {p for p in expected if p[0] == kind}
        hits = len(actual & wanted)
        reported = sum(found[p] for p in actual)
        stats[kind] = dict(truth=len(wanted), reported=reported, matched=hits,
                           missed=len(wanted)-hits, extra=reported-hits, duplicates=reported-len(actual))
    stats["all"] = _sum(list(stats.values()))
    return stats


def _errors(axis, truth, found):
    """Signed prediction minus truth, nearest of the same type. Diagnostics only."""
    errors = []
    for (kind, i), count in sorted(found.items(), key=lambda item: item[0][::-1]):
        nearest = min((j for k, j in truth if k == kind),
                      key=lambda j: (abs(axis[i]-axis[j]), j), default=None)
        for occurrence in range(count):
            if occurrence or (kind, i) not in truth:
                errors.append(dict(kind=kind, index=i, duplicate=occurrence > 0, nearest=nearest,
                                   delta_ticks=None if nearest is None else axis[i]-axis[nearest],
                                   truth_at_index=sorted(k for k, j in truth if j == i)))
    return errors


def _runs(frames):
    """Canonical half-open runs. Union before measuring ticks or counting alarms."""
    ranges = []
    for i in sorted(frames):
        if ranges and ranges[-1][1] == i:
            ranges[-1][1] = i+1
        else:
            ranges.append([i, i+1])
    return ranges


def _span_errors(axis, truth, found):
    # First overlapping pair in source order. Never create artificial endpoints
    # by clipping to a sparse visit mask. Tick scores use the complete unions.
    forecast = iter(_runs(found))
    current = next(forecast, None)
    errors = []
    for start, stop in _runs(truth):
        while current and current[1] <= start:
            current = next(forecast, None)
        if current and current[0] < stop:
            errors.append([axis[current[0]]-axis[start], axis[current[1]]-axis[stop]])
            current = next(forecast, None)
        else:
            errors.append([None, None])
    return errors


def _control_kinds(truth, labels):
    """Use the same whole-clip controls for located and unlocated alarms."""
    camera = ("cut", "zoom", "roll")
    no_camera = not (any(k in camera for k, _ in truth) or labels["pan"] or labels["fade"])
    no_lines = not any(k == "lines" for k, _ in truth)
    motion = (*camera, "pan", "fade")
    return dict(camera=motion if no_camera else (), lines=("lines",) if no_lines else (),
                unchanged=(*motion, "lines") if no_camera and no_lines else ())


def _negative(truth, labels, points, spans, frames, ticks):
    # Classification of a control clip comes from the full truth even when
    # sparse visits miss every change. Count a union run once, not once per
    # sampled fragment. Unlocated gap signals are reported separately.
    counts = Counter()
    for (kind, _), n in points.items():
        counts[kind] += n
    for kind in ("pan", "fade"):
        counts[kind] = sum(bool(frames.intersection(range(a, b))) for a, b in _runs(spans[kind]))
    return {control: dict(clips=int(bool(kinds)), ticks=ticks if kinds else 0,
                          events=sum(counts[k] for k in kinds))
            for control, kinds in _control_kinds(truth, labels).items()}


def _pending(frames, occlusion, ticks):
    return dict(ticks=ticks(frames), occluded_ticks=ticks(frames & occlusion),
                outside_ticks=ticks(frames - occlusion))


def _domain(frames, edges, truth, labels, points, spans, ticks):
    changes = {}
    for kind in _SPANS:
        wanted, actual = labels[kind] & frames, spans[kind] & frames
        changes[kind] = dict(truth_ticks=ticks(wanted), reported_ticks=ticks(actual),
                             matched_ticks=ticks(actual & wanted), missed_ticks=ticks(wanted - actual),
                             extra_ticks=ticks(actual - wanted))
    # Unknown is an abstention. An occlusion proposal can also request review.
    # Neither becomes a correct occlusion merely by overlapping the other.
    pending = (spans["unknown"] | spans["occlusion"]) & frames
    return dict(ticks=ticks(frames), boundaries=len(edges), points=_point_counts(truth, points, edges),
                spans=changes, unknown_ticks=ticks(spans["unknown"] & frames),
                pending=_pending(pending, labels["occlusion"], ticks),
                negative=_negative(truth, labels, points, spans, frames, ticks(frames)))


def _clip(name, plan, result):
    axis, truth, labels = _truth(name, plan)
    visited, edges, gaps, points, spans = _observations(result)
    frames = set(range(_COUNT))

    def ticks(indices):
        return sum(axis[i+1]-axis[i] for i in indices)

    # Only interior unvisited frames belong to a gap, not its two anchors.
    counts = dict.fromkeys(_KINDS, 0)
    durations = dict.fromkeys(_KINDS, 0)
    gap_review = set()
    for (left, right), kind in gaps.items():
        counts[kind] += 1
        durations[kind] += axis[right]-axis[left+1]
        if kind in ("unknown", "occlusion"):
            # Review only. A coarse pair cannot localize an occlusion.
            gap_review.update(range(left+1, right))
    unvisited = ticks(frames - visited)
    gap_signals = {control: sum(counts[k] for k in kinds)
                   for control, kinds in _control_kinds(truth, labels).items()}
    gap_stats = dict(counts=counts, by_kind_ticks=durations, ticks=sum(durations.values()),
                     pending=_pending(gap_review, labels["occlusion"], ticks),
                     unbracketed_ticks=unvisited-sum(durations.values()), unknown=counts["unknown"],
                     unknown_ticks=durations["unknown"], negative_signals=gap_signals,
                     unlocated_ticks=sum(durations[k] for k in (*_POINTS, *_SPANS)),
                     unlocated=len(gaps)-counts["none"]-counts["unknown"])
    metrics = dict(clips=1, frames=_COUNT, visited=len(visited), ticks=ticks(frames),
                   visited_ticks=ticks(visited), unvisited_ticks=unvisited,
                   boundaries=_COUNT-1, observed_boundaries=len(edges), gaps=gap_stats,
                   unvisited_span_ticks={k: ticks(v - visited) for k, v in spans.items()},
                   unvisited_span_union_ticks=ticks(set.union(*spans.values()) - visited),
                   pending_unvisited_ticks=ticks((spans["unknown"] | spans["occlusion"]) - visited),
                   full=_domain(frames, frames-{0}, truth, labels, points, spans, ticks),
                   observed=_domain(visited, edges, truth, labels, points, spans, ticks))
    detail = dict(source=plan["source"], group="base" if name == plan["source"] else "copies",
                  missed_points=[[k, i] for k, i in sorted(truth - points.keys(), key=lambda p: p[::-1])],
                  point_errors=_errors(axis, truth, points),
                  span_errors={k: _span_errors(axis, labels[k], spans[k]) for k in _SPANS})
    return metrics, detail


def _ratio(numerator, denominator):
    return numerator/denominator if denominator else None


def _rates(metrics):
    for domain in (metrics["full"], metrics["observed"]):
        for item in domain["points"].values():
            item["recall"] = _ratio(item["matched"], item["truth"])
            item["precision"] = _ratio(item["matched"], item["reported"])
        for item in domain["spans"].values():
            item["recall"] = _ratio(item["matched_ticks"], item["truth_ticks"])
            item["precision"] = _ratio(item["matched_ticks"], item["reported_ticks"])
        for item in domain["negative"].values():
            item["per_minute"] = _ratio(item["events"]*_TICKS_PER_MINUTE, item["ticks"])


def score(samples, results):
    """One normalized strategy. Durations and signed offsets use original 1/60000 s ticks."""
    _require(type(samples) is type(results) is dict and samples.keys() == results.keys() == _SOURCES.keys(),
             "batch identities")
    rows, details = {}, {}
    for name in _SOURCES:
        rows[name], details[name] = _clip(name, samples[name], results[name])
    groups = {group: _sum([row for name, row in rows.items()
                           if group == "total" or details[name]["group"] == group])
              for group in ("base", "copies", "total")}
    for metrics in (*rows.values(), *groups.values()):
        _rates(metrics)
    return dict(time_base=[1, 60000], samples={key: row | details[key] for key, row in rows.items()},
                groups=groups)
