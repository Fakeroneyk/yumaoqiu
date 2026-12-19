"""Offline TEST-801 time accounting on preselected primary views."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise, zip_longest

from . import pairing, score, truth
from .pairing import _require


_CLASSES = ("singles", "doubles", "training")
_DECISIONS = _CLASSES + ("rest",)
_LABELS = _DECISIONS + ("pending", "candidate", "manual", "skipped", "unscanned")
_Distribution = tuple[tuple[str, Fraction], ...]
_ZERO = Fraction(0)


@dataclass(frozen=True, slots=True)
class Span:
    source: str
    start: Fraction
    end: Fraction
    truth: str
    label: str
    active: int


@dataclass(frozen=True, slots=True)
class Transition:
    source: str
    before: str
    after: str
    truth: Fraction | None
    predicted: Fraction | None
    delta: Fraction | None
    excluded: bool


@dataclass(frozen=True, slots=True)
class ClassStats:
    segments: int
    ground: Fraction
    judged: Fraction
    correct: Fraction
    wrong: Fraction
    rejected: Fraction
    reported: Fraction
    confusion: _Distribution
    coverage: Fraction | None
    accuracy: Fraction | None
    precision: Fraction | None
    recall: Fraction | None
    coverage_met: bool | None
    accuracy_met: bool | None


@dataclass(frozen=True, slots=True)
class Report:
    primary: tuple[str, ...]
    predictions: tuple[truth.Scene, ...]
    spans: tuple[Span, ...]
    singles: ClassStats
    doubles: ClassStats
    training: ClassStats
    rest: _Distribution
    dispute: _Distribution
    disputed: Fraction
    mixed: tuple[str, ...]
    shortfalls: tuple[str, ...]
    transitions: tuple[Transition, ...]
    training_intervals: tuple[tuple[str, tuple[tuple[Fraction, Fraction], ...]], ...]
    training_errors: tuple[score.TrainingError, ...]
    training_seconds: Fraction


def _primary(sources, primary, events):
    chosen = pairing._table(primary, 2048)
    _require(chosen and all(type(k) is str and k in events for k in chosen), "primary source")
    _require(len(chosen) == len(set(chosen)), "duplicate primary")
    venues, recordings, event_owner = {}, {}, {}
    by_source = {}
    for row in sources:
        _require(venues.setdefault(row.recording, row.venue) == row.venue, "recording venue")
        by_source[row.axis.source] = row.recording
    for source in chosen:
        recording = by_source[source]
        _require(recording not in recordings, "duplicate primary recording")
        recordings[recording] = source
        for event in events[source]:
            _require(event not in event_owner, "duplicate primary event")
            event_owner[event] = source

    # Do not infer a primary for an unregistered recording through another
    # secondary. Resolve each axis against the fixed list, in any input order.
    associations = {}
    for source, names in events.items():
        recording = by_source[source]
        owners = {event_owner.get(name) for name in names}
        if recording in recordings:
            owners.add(recordings[recording])
        _require(len(owners) == 1 and None not in owners, "missing or ambiguous primary")
        owner = owners.pop()
        _require(associations.setdefault(recording, owner) == owner, "split recording")
    return tuple(sorted(chosen))


def _changes(axes, rows):
    changes = {key: defaultdict(list) for key in axes}
    for row in rows:
        _require(type(row) is truth.Scene and type(row.label) is str and row.label in _LABELS,
                 "predicted scene")
        start, end = truth._span(axes, row)
        shifts = changes[row.source]
        shifts[start].append((row.label, 1))
        shifts[end].append((row.label, -1))
    return changes


def _sweep(source, timeline, changes):
    cuts = sorted({a for a, _, _ in timeline}.union(changes, (timeline[-1][1],)))
    labels = Counter()
    index = 0
    for start, end in pairwise(cuts):
        if timeline[index][1] == start:
            index += 1
        for name, delta in changes.get(start, ()):
            labels[name] += delta
            if not labels[name]:
                del labels[name]
        if len(labels) == 1:
            label = next(iter(labels))
        else:
            label = "conflict" if labels else "unscanned"
        yield Span(source, start, end, timeline[index][2], label, labels.total())


def _transitions(source, spans):
    # Match the nth prediction to the nth reference for the same direction
    # within a continuous block. Do not bridge a disputed reference interval.
    block = 0
    edges = defaultdict(lambda: ([], []))
    results = []
    for left, right in pairwise(spans):
        t = right.start
        excluded = "dispute" in (left.truth, right.truth)
        if left.truth == "dispute" and right.truth != "dispute":
            block += 1
        if not excluded and left.truth != right.truth:
            edges[block, left.truth, right.truth][0].append(t)
        if (left.label != right.label and left.label in _DECISIONS
                and right.label in _DECISIONS):
            if excluded:
                results.append(Transition(source, left.label, right.label, None, t, None, True))
            else:
                edges[block, left.label, right.label][1].append(t)
    for (_, before, after), (actual, found) in edges.items():
        for a, b in zip_longest(actual, found):
            delta = None if a is None or b is None else b - a
            results.append(Transition(source, before, after, a, b, delta, False))
    results.sort(key=lambda row: (row.truth if row.truth is not None else row.predicted,
                                  row.before, row.after, row.truth is None))
    return results


def _distribution(row):
    return tuple(sorted(row.items()))


def _stats(label, count, matrix):
    row = matrix[label]
    ground = sum(row.values(), _ZERO)
    judged = sum((row[name] for name in _CLASSES), _ZERO)
    correct = row.get(label, _ZERO)
    reported = sum((matrix[name][label] for name in _DECISIONS), _ZERO)
    coverage = judged / ground if ground else None
    accuracy = correct / judged if judged else None
    return ClassStats(count, ground, judged, correct, judged - correct, ground - judged,
                      reported, _distribution(row), coverage, accuracy,
                      correct / reported if reported else None,
                      correct / ground if ground else None,
                      coverage >= Fraction(4, 5) if ground else None,
                      accuracy >= Fraction(9, 10) if judged else None)


def _report(axes, selected, timelines, training, rows, points):
    changes = _changes(axes, rows)
    pairing._normalize(axes, points, pairing.Rally, reference=False)
    matrix = defaultdict(Counter)
    counts = Counter()
    mixed, spans, transitions = [], [], []
    primary = set(selected)
    seconds = _ZERO
    for source in sorted(axes):
        timeline = timelines[source]
        seconds += sum((end - start for start, end in training[source]), _ZERO)
        source_spans = tuple(_sweep(source, timeline, changes[source]))
        spans.extend(source_spans)
        if source not in primary:
            continue
        observed = Counter(name for _, _, name in timeline)
        counts.update(observed)
        if sum(name in observed for name in _CLASSES) >= 2:
            mixed.append(source)
        local = Counter()
        for s in source_spans:
            local[s.truth, s.label] += s.end - s.start
        for (ref, label), total in local.items():
            matrix[ref][label] += total
        transitions.extend(_transitions(source, source_spans))

    parts = {name: _stats(name, counts[name], matrix) for name in _CLASSES}
    missing = [name for name in _CLASSES if counts[name] < 20]
    if not mixed:
        missing.append("mixed")
    errors = score._overlaps(axes.values(), training, points)
    return Report(primary=selected, predictions=rows, spans=tuple(spans), **parts,
                  rest=_distribution(matrix["rest"]), dispute=_distribution(matrix["dispute"]),
                  disputed=sum(matrix["dispute"].values(), _ZERO), mixed=tuple(mixed),
                  shortfalls=tuple(missing), transitions=tuple(transitions),
                  training_intervals=tuple(sorted(training.items())),
                  training_errors=tuple(errors), training_seconds=seconds)


def evaluate(sources, primary, scenes, predictions, scores):
    """Score primary axes and check automatic training scores on all validation axes."""
    try:
        sources = pairing._table(sources, 2048)
        axes, events = truth._partition(sources)
        selected = _primary(sources, primary, events)
        timelines, training, _ = truth._scenes(axes, scenes)
        rows = pairing._table(predictions, 50000)
        points = pairing._table(scores, 50000)
        return _report(axes, selected, timelines, training, rows, points)
    except AttributeError:
        raise ValueError("missing record field") from None
