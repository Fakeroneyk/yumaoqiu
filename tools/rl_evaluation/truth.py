"""Validate the complete TEST-802 reference population before scoring predictions."""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from operator import itemgetter

from . import pairing
from .pairing import Axis, Rally, Time, _require


@dataclass(frozen=True, slots=True)
class Source:
    axis: Axis
    recording: str
    venue: str
    split: str
    events: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Scene:
    source: str
    start: Time
    end: Time
    label: str


@dataclass(frozen=True, slots=True)
class Game:
    source: str
    event: str
    game: str
    start: Time
    end: Time
    target: int
    final: tuple[int, int]
    complete: bool
    initial: tuple[int, int]


@dataclass(frozen=True, slots=True)
class Prepared:
    axes: tuple[Axis, ...]
    labels: dict[tuple[str, str, str], str]
    training: dict[str, tuple[tuple[Fraction, Fraction], ...]]
    disputed: Fraction
    rallies: tuple[Rally, ...]


def _partition(sources):
    rows = pairing._table(sources, 2048)
    _require(all(type(s) is Source for s in rows), "source record")
    # Check unique source fingerprints across both partitions before filtering.
    pairing._axes(tuple(s.axis for s in rows))
    recordings, venues, event_venues = {}, {}, {}
    axes, events = {}, {}
    references = 0
    for row in rows:
        pairing._name(row.recording)
        pairing._name(row.venue)
        _require(type(row.split) is str and row.split in ("tune", "validation"), "partition")
        _require(recordings.setdefault(row.recording, row.split) == row.split, "recording leakage")
        _require(venues.setdefault(row.venue, row.split) == row.split, "venue leakage")
        _require(type(row.events) is tuple, "event list")
        references += len(row.events)
        _require(references <= 10000, "event references")
        seen = set()
        for event in row.events:
            pairing._name(event)
            _require(event not in seen, "duplicate event on source")
            seen.add(event)
            # A single venue per event also gives the event a single partition.
            _require(event_venues.setdefault(event, row.venue) == row.venue, "event venue")
        if row.split == "validation":
            axes[row.axis.source] = row.axis
            events[row.axis.source] = seen
    _require(axes, "no validation sources")
    return axes, events


def _span(axes, row):
    _require(type(row.source) is str and row.source in axes, "unknown validation source")
    axis = axes[row.source]
    start = pairing._time(row.start, axis)
    end = pairing._time(row.end, axis, end=True)
    _require(start < end, "empty or reversed span")
    return start, end


def _scenes(axes, scenes):
    timelines = {source: [] for source in axes}
    for scene in pairing._table(scenes, 50000):
        _require(type(scene) is Scene, "scene record")
        _require(type(scene.label) is str and scene.label in
                 ("singles", "doubles", "training", "rest", "dispute"), "scene label")
        start, end = _span(axes, scene)
        timelines[scene.source].append((start, end, scene.label))

    training = {}
    disputed = Fraction(0)
    for source, axis in axes.items():
        spans = timelines[source]
        spans.sort()
        cursor, previous = Fraction(0), None
        drills = []
        # Sum each axis first so unrelated frame rates only mix once per source.
        unresolved = Fraction(0)
        for start, end, label in spans:
            _require(start == cursor and label != previous, "gap, overlap or split scene")
            if label == "training":
                drills.append((start, end))
            elif label == "dispute":
                unresolved += end - start
            cursor, previous = end, label
        _require(cursor == (axis.stop - axis.origin) * axis.base, "incomplete scenes")
        training[source] = tuple(drills)
        disputed += unresolved
    return timelines, training, disputed


def _games(axes, events, timelines, games):
    primary, labels, bounds = {}, {}, {}
    by_source = defaultdict(list)
    for row in pairing._table(games, 10000):
        _require(type(row) is Game, "game record")
        start, end = _span(axes, row)
        pairing._name(row.event)
        pairing._name(row.game)
        _require(row.event in events[row.source], "unregistered event")
        _require(primary.setdefault(row.event, row.source) == row.source, "multiple primary views")
        key = row.source, row.event, row.game
        _require(key not in bounds, "duplicate game")
        _require(row.complete is True and type(row.target) is int and row.target in (15, 21),
                 "complete preset game required")
        for score in (row.initial, row.final):
            _require(type(score) is tuple and len(score) == 2 and
                     all(type(v) is int and 0 <= v <= 30 for v in score), "score")
        _require(row.initial == (0, 0), "nonzero opening score")
        spans = timelines[row.source]
        # The validated scene partition starts at zero and covers this source.
        i = bisect_right(spans, start, key=itemgetter(0)) - 1
        _, stop, label = spans[i]
        _require(end <= stop and label in ("singles", "doubles"), "game outside match scene")
        labels[key] = label
        bounds[key] = start, end, row
        by_source[row.source].append((start, end))
    for spans in by_source.values():
        cursor = Fraction(0)
        for start, end in sorted(spans):
            _require(start >= cursor, "overlapping games on source")
            cursor = end
    return labels, bounds


def _reconcile(axes, bounds, rallies):
    groups = pairing._normalize(axes, rallies, Rally, reference=True)
    _require(groups.keys() == bounds.keys(), "missing game or unassigned reference")
    for key, rows in groups.items():
        cursor, stop, game = bounds[key]
        cap = 21 if game.target == 15 else 30
        score = [0, 0]
        over = False
        for (start, end), _, winner, let in sorted(rows):
            _require(not over, "rally after game end")
            _require(cursor <= start and end <= stop, "overlap or rally outside game")
            cursor = end
            if let:
                continue
            score[0 if winner == "A" else 1] += 1
            high = max(score)
            over = high == cap or (high >= game.target and abs(score[0] - score[1]) >= 2)
        _require(over and tuple(score) == game.final, "missing points or inconsistent final")


def prepare(sources, scenes, games, rallies):
    """Build a call-local reference snapshot. No input table is sorted in place."""
    try:
        axes, events = _partition(sources)
        timelines, training, disputed = _scenes(axes, scenes)
        labels, bounds = _games(axes, events, timelines, games)
        rows = pairing._table(rallies, 10000)
        _reconcile(axes, bounds, rows)
    except AttributeError:
        # An uninitialized slotted record may pass an exact type check.
        raise ValueError("missing record field") from None
    return Prepared(tuple(axes[s] for s in sorted(axes)), labels, training, disputed, rows)
