"""TEST-803 pre-review counts for a fixed cohort of single-player drill groups."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise

from . import pairing, scene, truth
from .pairing import Time, _name, _require, _table


_VALID = ("ok", "fail", "miss")
_EXCLUDED = ("bad_feed", "wait", "retrieve", "occluded", "refeed", "no_ball",
             "rotation", "rest", "replay", "feeder")
_MAX_ATTEMPTS = 100000
_Matrix = tuple[tuple[str, str, int], ...]


@dataclass(frozen=True, slots=True)
class Attempt:
    id: str
    label: str


@dataclass(frozen=True, slots=True)
class Group:
    id: str
    source: str
    player: str
    start: Time
    end: Time
    attempts: tuple[Attempt, ...]


@dataclass(frozen=True, slots=True)
class Estimate:
    id: str
    source: str
    group: str
    player: str
    count: int | None
    attempts: tuple[Attempt, ...] | None = None


@dataclass(frozen=True, slots=True)
class Result:
    group: Group
    valid: int
    success_rate: Fraction
    status: str
    rows: tuple[int, ...]
    wrong_rows: tuple[int, ...]
    error: int | None
    within_one: bool
    confusion: _Matrix | None
    missing_attempts: tuple[str, ...] | None
    extra_attempts: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class Report:
    groups: tuple[Result, ...]
    predictions: tuple[Estimate, ...]
    attempts: tuple[tuple[str, int], ...]
    within_one: int
    missed: int
    ambiguous: int
    rejected: int
    counted: int
    wrong_player: int
    extra: tuple[int, ...]
    shortfall: int
    quota_met: bool | None
    confusion: _Matrix
    unassessed: tuple[str, ...]


def _attempts(rows, remaining):
    _require(type(rows) is tuple and len(rows) <= remaining, "attempt list")
    seen = set()
    labels = Counter()
    for row in rows:
        _require(type(row) is Attempt, "attempt record")
        _name(row.id)
        _require(row.id not in seen, "duplicate opportunity")
        seen.add(row.id)
        _require(type(row.label) is str and row.label in _VALID + _EXCLUDED, "attempt label")
        labels[row.label] += 1
    return labels, sum(labels[label] for label in _VALID)


def _cohort(axes, selected, training, groups):
    # Compare real endpoints, not rounded display milliseconds. Each group
    # must be contained in a single reference training interval.
    spans = defaultdict(list)
    starts = {}
    counts = {}
    reasons = Counter()
    remaining = _MAX_ATTEMPTS
    for row in groups:
        _require(type(row) is Group, "reference group")
        _name(row.id)
        _name(row.player)
        _require(row.id not in counts, "duplicate group")
        start, end = truth._span(axes, row)
        _require(row.source in selected, "secondary view")
        periods = training[row.source]
        if row.source not in starts:
            starts[row.source] = tuple(a for a, _ in periods)
        pos = bisect_right(starts[row.source], start) - 1
        _require(pos >= 0 and end <= periods[pos][1], "outside training")
        spans[row.source, row.player].append((start, end))
        labels, valid = _attempts(row.attempts, remaining)
        _require(valid > 0, "no rateable opportunity")
        remaining -= len(row.attempts)
        reasons.update(labels)
        counts[row.id] = (valid, Fraction(labels["ok"], valid))
    for intervals in spans.values():
        _require(all(b <= c for (_, b), (c, _) in pairwise(sorted(intervals))), "overlapping groups")
    return counts, reasons


def _predictions(axes, rows):
    remaining = _MAX_ATTEMPTS
    seen = {}
    by_group = defaultdict(list)
    for i, row in enumerate(rows):
        _require(type(row) is Estimate, "estimate record")
        _name(row.id)
        _name(row.group)
        _name(row.player)
        _require(type(row.source) is str and row.source in axes, "unknown validation source")
        _require(row.count is None or (type(row.count) is int and 0 <= row.count < 1 << 31), "count")
        if row.attempts is not None:
            _, valid = _attempts(row.attempts, remaining)
            remaining -= len(row.attempts)
            _require(row.count == valid, "detail count mismatch")
        # Every transmission is validated independently before comparing IDs.
        _require(seen.setdefault(row.id, row) == row, "inconsistent transmission")
        by_group[row.source, row.group].append(i)
    return by_group


def _matrix(values):
    return tuple((a, b, n) for (a, b), n in sorted(values.items()))


def _compare(group, valid, rate, ids, predictions, total):
    matched = tuple(i for i in ids if predictions[i].player == group.player)
    wrong = tuple(i for i in ids if predictions[i].player != group.player)
    error = confusion = missing = extra = None
    if not matched:
        status = "missed"
    elif len(matched) > 1:
        status = "ambiguous"
    else:
        row = predictions[matched[0]]
        if row.count is None:
            status = "rejected"
        else:
            status = "counted"
            error = row.count - valid
            if row.attempts is not None:
                ref = {x.id: x.label for x in group.attempts}
                out = {x.id: x.label for x in row.attempts}
                pairs = Counter((label, out[k]) for k, label in ref.items() if k in out)
                total.update(pairs)
                confusion = _matrix(pairs)
                missing = tuple(k for k in ref if k not in out)
                extra = tuple(k for k in out if k not in ref)
    return Result(group, valid, rate, status, matched, wrong, error,
                  error is not None and abs(error) <= 1, confusion, missing, extra)


def evaluate(sources, primary, scenes, groups, predictions):
    """Keep each preselected group in the denominator, including ambiguous estimates."""
    try:
        sources = _table(sources, 2048)
        axes, events = truth._partition(sources)
        selected = scene._primary(sources, primary, events)
        _, training, _ = truth._scenes(axes, scenes)
        groups = _table(groups, 20)
        counts, reasons = _cohort(axes, selected, training, groups)
        rows = _table(predictions, 50000)
        by_group = _predictions(axes, rows)
    except AttributeError:
        raise ValueError("missing record field") from None
    total = Counter()
    results = tuple(_compare(g, *counts[g.id], by_group[g.source, g.id], rows, total) for g in groups)
    states = Counter(r.status for r in results)
    used = {r.rows[0] for r in results if len(r.rows) == 1}
    good = sum(r.within_one for r in results)
    return Report(groups=results, predictions=rows, attempts=tuple(sorted(reasons.items())),
                  within_one=good, missed=states["missed"], ambiguous=states["ambiguous"],
                  rejected=states["rejected"], counted=states["counted"],
                  wrong_player=sum(len(r.wrong_rows) for r in results),
                  extra=tuple(i for i in range(len(rows)) if i not in used),
                  shortfall=20 - len(groups), quota_met=good >= 18 if len(groups) == 20 else None,
                  confusion=_matrix(total),
                  unassessed=tuple(r.group.id for r in results if r.confusion is None))
