"""TEST-802 pre-review counts. No blind-test, model or release verdict."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, fields
from fractions import Fraction

from . import pairing, truth


@dataclass(frozen=True, slots=True)
class Breakdown:
    games: int
    counts: pairing.Counts
    f1: Fraction | None
    recall_met: bool | None
    coverage_met: bool | None
    accuracy_met: bool | None


@dataclass(frozen=True, slots=True)
class TrainingError:
    row: int
    id: str
    source: str
    start: Fraction
    end: Fraction
    first: int
    stop: int


@dataclass(frozen=True, slots=True)
class Report:
    events: pairing.Report
    singles: Breakdown
    doubles: Breakdown
    unassigned: Breakdown
    total: Breakdown
    training: tuple[tuple[str, tuple[tuple[Fraction, Fraction], ...]], ...]
    training_seconds: Fraction
    training_errors: tuple[TrainingError, ...]
    disputed: Fraction
    shortfalls: tuple[str, ...]


def _met(ratio, threshold):
    return None if ratio is None else ratio >= threshold


def _summary(games, counts):
    size = counts.truth + counts.predictions
    f1 = Fraction(2 * counts.matched, size) if size else None
    return Breakdown(games, counts, f1, _met(counts.recall, Fraction(9, 10)),
                     _met(counts.coverage, Fraction(7, 10)),
                     _met(counts.winner_accuracy, Fraction(49, 50)))


def _total(rows):
    values = {field.name: sum(getattr(c, field.name) for c in rows)
              for field in fields(pairing.Counts) if field.name != "mode"}
    return pairing.Counts("rally", **values)


def _breakdowns(events, labels):
    groups = {"singles": [], "doubles": [], "unassigned": []}
    for group in events.groups:
        # Even a valid game ID on a different source is an extra prediction.
        groups[labels.get(group.key, "unassigned")].append(group.counts)
    out = {}
    for name, rows in groups.items():
        count = sum(v == name for v in labels.values())
        pairing._require(name == "unassigned" or count == len(rows), "missing game")
        out[name] = _summary(count, _total(rows))
    pairing._require(_total([part.counts for part in out.values()]) == events.total, "lost rows")
    return out


def _overlaps(axes, training, rows):
    # Intervals are disjoint and sorted. A single bisect on each boundary suffices
    # even for an erroneous prediction spanning tens of thousands of segments.
    search = {}
    for axis in axes:
        spans = training[axis.source]
        search[axis.source] = axis, tuple(s for s, _ in spans), tuple(e for _, e in spans)
    for i, row in enumerate(rows):
        if row.winner is None:
            continue
        axis, starts, ends = search[row.source]
        start = pairing._time(row.start, axis)
        end = pairing._time(row.end, axis, end=True)
        first = bisect_right(ends, start)
        stop = bisect_left(starts, end)
        if first < stop:
            yield TrainingError(i, row.id, row.source, start, end, first, stop)


def evaluate(sources, scenes, games, rallies, predictions):
    """Validate the entire reference population before considering any prediction."""
    ref = truth.prepare(sources, scenes, games, rallies)
    rows = pairing._table(predictions, 50000)
    events = pairing.match_rallies(ref.axes, ref.rallies, rows)
    parts = _breakdowns(events, ref.labels)
    total = _summary(len(ref.labels), events.total)
    training = tuple(sorted(ref.training.items()))
    # Combine intervals on a shared source clock before mixing time bases.
    seconds = Fraction(0)
    for _, spans in training:
        seconds += sum((end - start for start, end in spans), Fraction(0))
    missing = []
    if total.games < 10:
        missing.append("games")
    for label in ("singles", "doubles"):
        if not parts[label].games:
            missing.append(label)
    if not any(ref.training.values()):
        missing.append("training")
    return Report(events=events, **parts, total=total, training=training, training_seconds=seconds,
                  disputed=ref.disputed,
                  training_errors=tuple(_overlaps(ref.axes, ref.training, rows)), shortfalls=tuple(missing))
