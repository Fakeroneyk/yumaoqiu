"""EXP-025B. Score one sealed full scan in presentation order, without file access."""
from collections import Counter


_COUNT = 41
_FRAMES = set(range(_COUNT))
_EDGES = _FRAMES - {0}
_POINTS = ("cut", "lines", "zoom", "roll")
_SPANS = ("pan", "fade", "occlusion", "unknown")
_SCENES = ("cross", "return", "hidden", "restore", "combo", "flash")
_CODECS = ("intra", "gop")
_SOURCES = {f"{name}-{codec}": [name, codec] for name in _SCENES for codec in _CODECS}
_TICKS_PER_MINUTE = 60000 * 60


def _require(condition, label):
    if not condition:
        raise ValueError(label)


def _ints(values):
    return type(values) is list and all(type(v) is int for v in values)


def _rows(rows, width):
    _require(type(rows) is list and all(type(r) is list and len(r) == width for r in rows),
             "row shape")
    return rows


def _interval(start, stop):
    _require(type(start) is type(stop) is int and 0 <= start < stop <= _COUNT, "span")
    return range(start, stop)


def _runs(indices):
    """Canonical disjoint half-open intervals, in source order."""
    runs = []
    for i in sorted(indices):
        if runs and runs[-1][1] == i:
            runs[-1][1] = i+1
        else:
            runs.append([i, i+1])
    return runs


def _axes(plan, results):
    _require(type(plan) is dict and plan.get("protocol") == "exp025a-v1"
             and plan.get("synthetic") is True and type(plan.get("frames")) is int
             and plan["frames"] == _COUNT and _ints(plan.get("time_base"))
             and plan["time_base"] == [1, 60000] and type(plan.get("expected_stop")) is int
             and plan["expected_stop"] == 214000, "protocol")
    _require(plan.get("sources") == _SOURCES | {"tail": ["cross", "tail"]}
             and type(plan.get("scenes")) is dict and plan["scenes"].keys() == set(_SCENES)
             and type(results) is dict and results.keys() == _SOURCES.keys(), "batch identities")
    _require(type(plan.get("ticks")) is dict, "clocks")
    axes = {}
    for codec in _CODECS:
        pts = plan["ticks"].get(codec)
        _require(_ints(pts) and pts == [9000+5000*i+1000*(min(i, 36) % 2) for i in range(_COUNT)],
                 "presentation timestamps")
        axes[codec] = pts + [plan["expected_stop"]]
    return axes


def _labels(scene):
    _require(type(scene) is dict, "scene")
    for key in ("cuts", "latent", "visible_edges"):
        values = scene.get(key)
        _require(_ints(values) and values == sorted(set(values)) and set(values) <= _EDGES,
                 "reference boundaries")
    intervals = {}
    for key in ("pan", "movement", "unknown"):
        rows = _rows(scene.get(key), 2)
        indices = {i for a, b in rows for i in _interval(a, b)}
        _require(_runs(indices) == rows, "noncanonical reference ranges")
        intervals[key] = indices
    # A changing pair ending at b places the camera at its new resting position.
    _require(scene["movement"] == [[a, b+1] for a, b in scene["pan"]]
             and intervals["movement"] <= _EDGES, "movement endpoints")
    _require(scene["visible_edges"] == [j for a, b in scene["unknown"] for j in (a-1, b)],
             "mask edges")
    mask = intervals["unknown"]
    recovery = {b for _, b in scene["unknown"]}
    visible = _EDGES - mask - recovery
    cuts, latent = set(scene["cuts"]), set(scene["latent"])
    _require(cuts <= visible and all(i in mask and i-1 in mask for i in latent)
             and intervals["movement"] <= visible - cuts, "unobservable boundary")
    return cuts, latent, recovery, dict(pan=intervals["pan"], fade=set(), occlusion=mask)


def _read(result):
    _require(type(result) is dict and result.keys() == {"visited", "gaps", "points", "spans"}
             and _ints(result["visited"]) and result["visited"] == list(range(_COUNT))
             and result["gaps"] == [], "full scan required")
    points = Counter()
    for kind, i in _rows(result["points"], 2):
        _require(type(kind) is str and kind in _POINTS and type(i) is int and i in _EDGES,
                 "point candidate")
        points[kind, i] += 1
    spans = {kind: set() for kind in _SPANS}
    for kind, a, b in _rows(result["spans"], 3):
        _require(type(kind) is str and kind in spans, "span candidate")
        spans[kind].update(_interval(a, b))
    return points, spans


def _sum(rows):
    """Pool integer counts and ticks only. Compute ratios after pooling."""
    if type(rows[0]) is int:
        return sum(rows)
    return {key: _sum([row[key] for row in rows]) for key in rows[0]}


def _point_counts(cuts, latent, reports):
    # Only visible cuts can earn matches, even if a guess lands on a latent cut.
    counts = {}
    for kind in _POINTS:
        actual = {i: n for (k, i), n in reports.items() if k == kind}
        truth = len(cuts)+len(latent) if kind == "cut" else 0
        matched = len(cuts & actual.keys()) if kind == "cut" else 0
        reported = sum(actual.values())
        counts[kind] = dict(truth=truth, matched=matched, missed=truth-matched,
                            reported=reported, extra=reported-matched, duplicates=reported-len(actual))
    counts["all"] = _sum(list(counts.values()))
    return counts


def _point_errors(axis, points, cuts, latent, mask, recovery):
    """Signed same-kind offsets diagnostic only. Break ties toward the earlier PTS."""
    errors = []
    for (kind, i), count in sorted(points.items(), key=lambda item: item[0][::-1]):
        candidates = cuts | latent if kind == "cut" else set()
        key = lambda j: (abs(axis[i]-axis[j]), j)
        nearest = min(candidates, key=key, default=None)
        visible = min(candidates & cuts, key=key, default=None)
        for occurrence in range(count):
            if not occurrence and kind == "cut" and i in cuts:
                continue
            errors.append(dict(
                kind=kind, index=i, duplicate=occurrence > 0,
                masked=i in mask, recovery=i in recovery,
                coincident=kind == "cut" and i in latent and not occurrence,
                nearest=nearest, delta_ticks=None if nearest is None else axis[i]-axis[nearest],
                visible_nearest=visible, visible_delta_ticks=None if visible is None else axis[i]-axis[visible]))
    return errors


def _span_errors(axis, truth, found):
    # Pair each union run once with its first positive overlap, in source order.
    runs = iter(_runs(found))
    current = next(runs, None)
    errors = []
    for a, b in _runs(truth):
        while current and current[1] <= a:
            current = next(runs, None)
        if current and current[0] < b:
            errors.append([axis[current[0]]-axis[a], axis[current[1]]-axis[b]])
            current = next(runs, None)
        else:
            errors.append([None, None])
    return errors


def _negative(is_control, reports, spans, frames, ticks):
    # The unmasked truth determines whether a clip is a negative control.
    # No dynamic line-layout event occurs anywhere in this protocol.
    lines = sum(n for (kind, _), n in reports.items() if kind == "lines")
    motion = sum(reports.values()) - lines
    for kind in ("pan", "fade"):
        motion += sum(bool(frames.intersection(range(a, b))) for a, b in _runs(spans[kind]))

    def control(eligible, events):
        return dict(clips=int(eligible), ticks=ticks if eligible else 0, events=events if eligible else 0)

    return dict(camera=control(is_control, motion), lines=control(True, lines),
                unchanged=control(is_control, motion+lines))


def _domain(axis, frames, cuts, latent, labels, points, spans, is_control):
    edges = {i for i in frames if i-1 in frames}
    reports = {p: n for p, n in points.items() if p[1] in edges}

    def ticks(indices):
        return sum(axis[i+1]-axis[i] for i in indices)

    def overlap(wanted, actual):
        wanted, actual = wanted & frames, actual & frames
        return dict(truth_ticks=ticks(wanted), reported_ticks=ticks(actual),
                    matched_ticks=ticks(wanted & actual), union_ticks=ticks(wanted | actual),
                    missed_ticks=ticks(wanted - actual), extra_ticks=ticks(actual - wanted))

    unknown, occlusion = spans["unknown"], spans["occlusion"]
    return dict(frames=len(frames), ticks=ticks(frames), boundaries=len(edges),
                points=_point_counts(cuts & edges, latent & edges, reports),
                spans={k: overlap(truth, spans[k]) for k, truth in labels.items()},
                pending=overlap(labels["occlusion"], unknown | occlusion),
                unknown_ticks=ticks(unknown & frames),
                unknown_masked_ticks=ticks(unknown & labels["occlusion"] & frames),
                unknown_occlusion_ticks=ticks(unknown & occlusion & frames),
                negative=_negative(is_control, reports, spans, frames, ticks(frames)))


def _clip(axis, scene, result):
    cuts, latent, recovery, labels = _labels(scene)
    mask = labels["occlusion"]
    points, spans = _read(result)
    is_control = not (cuts or latent or labels["pan"])
    stats = dict(clips=1, movement_pairs=sum(b-a for a, b in scene["movement"]),
                 latent=dict(truth=len(latent), rechecks=len(recovery),
                             coincidences=sum(("cut", i) in points for i in latent),
                             masked_reports=sum(n for (_, i), n in points.items() if i in mask),
                             recovery_reports=sum(n for (_, i), n in points.items() if i in recovery)))
    for name, frames in (("full", _FRAMES), ("visible", _FRAMES-mask)):
        stats[name] = _domain(axis, frames, cuts, latent, labels, points, spans, is_control)
    errors = {k: _span_errors(axis, v, spans[k]) for k, v in labels.items()}
    errors["pending"] = _span_errors(axis, mask, spans["occlusion"] | spans["unknown"])
    detail = dict(recovery_frames=sorted(recovery), latent_frames=sorted(latent),
                  missed_points=[["cut", i] for i in sorted(cuts | latent)
                                 if i in latent or ("cut", i) not in points],
                  point_errors=_point_errors(axis, points, cuts, latent, mask, recovery),
                  span_errors=errors)
    return stats, detail


def _ratio(a, b):
    return a/b if b else None


def _rates(stats):
    for domain in (stats["full"], stats["visible"]):
        for item in domain["points"].values():
            item["recall"] = _ratio(item["matched"], item["truth"])
            item["precision"] = _ratio(item["matched"], item["reported"])
        for item in (*domain["spans"].values(), domain["pending"]):
            item["recall"] = _ratio(item["matched_ticks"], item["truth_ticks"])
            item["precision"] = _ratio(item["matched_ticks"], item["reported_ticks"])
            item["iou"] = _ratio(item["matched_ticks"], item["union_ticks"])
        for item in domain["negative"].values():
            item["per_minute"] = _ratio(item["events"]*_TICKS_PER_MINUTE, item["ticks"])


def score(plan, results):
    """One normalized scan of 12 streams. Source labels come from the verified A plan."""
    axes = _axes(plan, results)
    rows, details = {}, {}
    for name, (source, codec) in _SOURCES.items():
        rows[name], detail = _clip(axes[codec], plan["scenes"][source], results[name])
        details[name] = dict(source=source, encoding=codec, **detail)
    groups = {group: _sum([row for name, row in rows.items()
                           if group == "total" or details[name]["encoding"] == group])
              for group in (*_CODECS, "total")}
    for stats in (*rows.values(), *groups.values()):
        _rates(stats)
    return dict(time_base=[1, 60000], samples={k: row | details[k] for k, row in rows.items()},
                groups=groups)
