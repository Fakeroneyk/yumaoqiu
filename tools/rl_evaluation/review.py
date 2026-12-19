"""Compare human-reviewed score sheets with TEST-802 references, point by point."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import zip_longest

from . import pairing, scene, truth
from .pairing import _require


_Key = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class Point:
    id: str
    winner: str | None


@dataclass(frozen=True, slots=True)
class Review:
    source: str
    event: str
    game: str
    points: tuple[Point, ...]
    swaps: int
    elapsed_ms: int


@dataclass(frozen=True, slots=True)
class Difference:
    position: int
    expected: Point | None
    actual: Point | None


@dataclass(frozen=True, slots=True)
class Result:
    game: truth.Game
    label: str
    expected: tuple[Point, ...]
    lets: tuple[str, ...]
    review: Review | None
    actual_score: tuple[int, int] | None
    differences: tuple[Difference, ...]
    balanced: bool


@dataclass(frozen=True, slots=True)
class Totals:
    games: int
    submitted: int
    balanced: int
    swaps: int | None
    elapsed_ms: int | None


@dataclass(frozen=True, slots=True)
class Report:
    axes: tuple[pairing.Axis, ...]
    primary: tuple[str, ...]
    rallies: tuple[pairing.Rally, ...]
    games: tuple[Result, ...]
    missing: tuple[_Key, ...]
    singles: Totals
    doubles: Totals
    total: Totals
    all_balanced: bool | None
    shortfalls: tuple[str, ...]


def _key(row):
    return row.source, row.event, row.game


def _submissions(reviews, labels):
    entries = {}
    count = 0
    for row in pairing._table(reviews, 10000):
        _require(type(row) is Review, "review record")
        _require(type(row.source) is str, "review source")
        pairing._name(row.event)
        pairing._name(row.game)
        key = _key(row)
        _require(key in labels and key not in entries, "unknown or duplicate review")
        _require(all(type(v) is int and 0 <= v < 1 << 63 for v in (row.swaps, row.elapsed_ms)),
                 "review observations")
        _require(type(row.points) is tuple, "point sequence")
        count += len(row.points)
        _require(count <= 50000, "too many points")
        # Repeated and foreign IDs are discrepancies. Retain each occurrence.
        for point in row.points:
            _require(type(point) is Point, "point record")
            pairing._name(point.id)
            _require(point.winner is None or
                     (type(point.winner) is str and point.winner in ("A", "B")), "review winner")
        entries[key] = row
    return entries


def _compare(game, label, ordered, row):
    expected = tuple(Point(r.id, r.winner) for r in ordered if r.winner != "let")
    lets = tuple(r.id for r in ordered if r.winner == "let")
    actual = () if row is None else row.points
    # A pending Point occupies its own place. Only absence uses the fill value None.
    differences = tuple(Difference(position, left, right)
                        for position, (left, right) in enumerate(zip_longest(expected, actual), 1)
                        if left != right)
    score = None if row is None else (sum(p.winner == "A" for p in actual),
                                      sum(p.winner == "B" for p in actual))
    return Result(game, label, expected, lets, row, score, differences,
                  row is not None and not differences)


def _totals(results):
    submitted = [r.review for r in results if r.review is not None]
    return Totals(len(results), len(submitted), sum(r.balanced for r in results),
                  sum(row.swaps for row in submitted) if submitted else None,
                  sum(row.elapsed_ms for row in submitted) if submitted else None)


def evaluate(sources, primary, scenes, games, rallies, reviews):
    """Audit only the final human decisions. Never infer correspondence or sort a review."""
    try:
        sources = pairing._table(sources, 2048)
        games = pairing._table(games, 10000)
        axes, events = truth._partition(sources)
        chosen = scene._primary(sources, primary, events)
        reference = truth.prepare(sources, scenes, games, rallies)
        selected = set(chosen)
        _require(all(g.source in selected for g in games), "game outside primary view")
        entries = _submissions(reviews, reference.labels)
    except AttributeError:
        raise ValueError("missing record field") from None

    groups = defaultdict(list)
    for rally in reference.rallies:
        groups[_key(rally)].append(rally)
    results, missing = [], []
    for game in sorted(games, key=_key):
        key = _key(game)
        axis = axes[game.source]
        ordered = sorted(groups[key], key=lambda r: pairing._time(r.start, axis))
        row = entries.get(key)
        if row is None:
            missing.append(key)
        results.append(_compare(game, reference.labels[key], ordered, row))

    singles = _totals([r for r in results if r.label == "singles"])
    doubles = _totals([r for r in results if r.label == "doubles"])
    total = _totals(results)
    shortfalls = tuple(tag for tag, insufficient in (("games", total.games < 10),
                       ("singles", not singles.games), ("doubles", not doubles.games)) if insufficient)
    return Report(reference.axes, chosen, reference.rallies, tuple(results), tuple(missing),
                  singles, doubles, total, total.balanced == total.games if results else None,
                  shortfalls)
