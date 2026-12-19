"""Offline evaluation of pre-review events. No model or release decision here."""
from collections import defaultdict
from dataclasses import dataclass, fields
from fractions import Fraction
from math import gcd
import re

from . import assign


@dataclass(frozen=True, slots=True)
class Axis:
    source: str
    stream: int
    origin: int
    base: Fraction
    stop: int


@dataclass(frozen=True, slots=True)
class Time:
    """Supply original source ticks OR an independently recorded manual time."""

    pts: int | None = None
    ms: int | None = None


@dataclass(frozen=True, slots=True)
class Rally:
    id: str
    source: str
    event: str
    game: str
    start: Time
    end: Time
    winner: str | None


@dataclass(frozen=True, slots=True)
class Contact:
    id: str
    source: str
    player: str
    at: Time
    kind: str
    visible: bool = True


@dataclass(frozen=True, slots=True)
class Pair:
    truth: str
    pred: str
    transmissions: tuple[str, ...]
    value: Fraction
    conflict: bool
    decided: bool
    correct: bool


@dataclass(frozen=True, slots=True)
class Counts:
    mode: str
    truth: int
    excluded: int
    predictions: int
    matched: int
    outputs: int
    decided: int
    correct: int
    conflicts: int
    wrong_kind: int

    @property
    def missed(self):
        return self.truth - self.matched

    @property
    def extra(self):
        return self.predictions - self.matched

    @property
    def recall(self):
        return Fraction(self.matched, self.truth) if self.truth else None

    @property
    def coverage(self):
        if self.mode == "rally" and self.truth:
            return Fraction(self.decided, self.truth)
        return None

    @property
    def winner_accuracy(self):
        return Fraction(self.correct, self.outputs) if self.outputs else None


@dataclass(frozen=True, slots=True)
class Group:
    key: tuple[str, ...]
    counts: Counts
    pairs: tuple[Pair, ...]
    missed: tuple[str, ...]
    excluded: tuple[str, ...]
    extra: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Report:
    total: Counts
    groups: tuple[Group, ...]


def _require(ok, label):
    if not ok:
        raise ValueError(label)


def _table(rows, limit):
    _require((type(rows) is list or type(rows) is tuple) and len(rows) <= limit, "table size or type")
    return tuple(rows)


def _name(value):
    _require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value), "identifier")


def _tick(value):
    _require(type(value) is int and -(1 << 63) < value < (1 << 63), "timestamp")


def _axes(items):
    result = {}
    for a in _table(items, 2048):
        _require(type(a) is Axis, "axis")
        _require(type(a.source) is str and re.fullmatch("[a-f0-9]{64}", a.source)
                 and a.source not in result, "source")
        _require(type(a.stream) is int and 0 <= a.stream < 32, "stream index")
        _tick(a.origin)
        _tick(a.stop)
        _require(a.origin < a.stop and type(a.base) is Fraction, "timeline")
        n, d = a.base.numerator, a.base.denominator
        _require(type(n) is int and type(d) is int and 0 < n < 1 << 31
                 and 0 < d < 1 << 31 and gcd(n, d) == 1, "time base")
        result[a.source] = a
    return result


def _time(t, a, *, end=False):
    _require(type(t) is Time and (t.pts is None) != (t.ms is None), "time representation")
    if t.pts is not None:
        _tick(t.pts)
        seconds = (t.pts - a.origin) * a.base
    else:
        _tick(t.ms)
        seconds = Fraction(t.ms, 1000)
    duration = (a.stop - a.origin) * a.base
    _require(0 <= seconds < duration or (end and seconds == duration), "time outside source")
    return seconds


def _normalize(axes, rows, kind, *, reference):
    # All rows are validated before equality is used. Python equates 0 and False.
    by_key = defaultdict(list)
    identities = {}
    contacts = set()
    for r in _table(rows, 10000 if reference else 50000):
        _require(type(r) is kind, "event type")
        _name(r.id)
        _require(type(r.source) is str and r.source in axes, "unknown source")
        axis = axes[r.source]
        if kind is Rally:
            _name(r.event)
            _name(r.game)
            group = (r.source, r.event, r.game)
            clock = (_time(r.start, axis), _time(r.end, axis, end=True))
            _require(clock[0] < clock[1], "empty or reversed rally")
            label = r.winner
            winners = ("A", "B", "let") if reference else ("A", "B")
            _require((type(label) is str and label in winners)
                     or (not reference and label is None), "winner")
            excluded = label == "let"
        else:
            _name(r.player)
            _name(r.kind)
            _require(type(r.visible) is bool and (reference or r.visible), "visibility")
            _require(not reference or r.kind != "unknown", "unknown reference kind")
            group = (r.source, r.player)
            clock = _time(r.at, axis)
            label, excluded = r.kind, not r.visible
            if reference:
                _require((r.source, clock) not in contacts, "simultaneous reference contacts")
                contacts.add((r.source, clock))
        if r.id in identities:
            _require(not reference and r == identities[r.id], "duplicate or inconsistent identifier")
        identities[r.id] = r
        by_key[group].append((clock, r.id, label, excluded))
    return by_key


@dataclass(frozen=True, slots=True)
class _Node:
    ids: tuple[str, ...]
    claims: frozenset[str]


def _nodes(predictions):
    copies = defaultdict(list)
    for clock, name, label, _ in predictions:
        copies[clock].append((name, label))
    return {clock: _Node(tuple(sorted(name for name, _ in copies[clock])),
                         frozenset(label for _, label in copies[clock] if label is not None))
            for clock in sorted(copies)}


def _pair(group, refs, predictions, kind):
    # Only exact clocks and stable truth IDs affect the ordering.
    ordered = sorted(refs, key=lambda r: (r[0], r[1]))
    if kind is Rally:
        for i in range(1, len(ordered)):
            _require(ordered[i - 1][0][1] <= ordered[i][0][0], "overlapping reference rallies")
    truth = [r for r in ordered if not r[3]]
    excluded = tuple(r[1] for r in ordered if r[3])
    left = tuple(r[0] for r in truth)
    candidates = _nodes(predictions)
    right = tuple(candidates)
    nodes = tuple(candidates.values())
    chosen = (assign.rallies if kind is Rally else assign.contacts)(left, right)
    consumed = {j for _, j in chosen}
    used = {i for i, _ in chosen}
    _require(len(consumed) == len(used) == len(chosen), "reused event")
    veto = defaultdict(set)
    weights = {}
    if kind is Rally:
        for i, j, weight in assign.rally_edges(left, right):
            if j in consumed:
                weights[i, j] = weight
            else:
                veto[i].update(nodes[j].claims)
    pairs = []
    for i, j in chosen:
        node = nodes[j]
        target = truth[i][2]
        if kind is Rally:
            _require((i, j) in weights, "ineligible rally")
            value = weights[i, j]
            # Unused claims can veto a score but cannot supply it.
            conflict = len(node.claims | veto[i]) > 1
            decided = len(node.claims) == 1 and not conflict
            correct = decided and target in node.claims
        else:
            value = right[j] - left[i]
            _require(abs(value) <= Fraction(1, 10), "ineligible contact")
            conflict = len(node.claims) > 1
            decided = False
            correct = node.claims == {target}
        pairs.append(Pair(truth[i][1], node.ids[0], node.ids, value, conflict, decided, correct))
    missed = tuple(row[1] for i, row in enumerate(truth) if i not in used)
    extra = tuple(name for j, node in enumerate(nodes) for name in node.ids[int(j in consumed):])
    counts = Counts("rally" if kind is Rally else "contact", len(truth), len(excluded),
                    len(predictions), len(pairs),
                    sum(r[2] is not None for r in predictions) if kind is Rally else 0,
                    sum(p.decided for p in pairs), sum(p.correct for p in pairs),
                    sum(p.conflict for p in pairs),
                    sum(not p.correct for p in pairs) if kind is Contact else 0)
    _require((len(missed), len(extra)) == (counts.missed, counts.extra), "incorrect denominator")
    return Group(group, counts, tuple(pairs), missed, excluded, extra)


def _match(axes, truth, predictions, kind):
    try:
        sources = _axes(axes)
        left = _normalize(sources, truth, kind, reference=True)
        right = _normalize(sources, predictions, kind, reference=False)
    except AttributeError:
        # A slotted record created without its initializer can have the exact
        # type we expect yet still lack a field. Reject it before matching.
        raise ValueError("missing record field") from None
    groups = tuple(_pair(key, left[key], right[key], kind)
                   for key in sorted(left.keys() | right.keys()))
    totals = {field.name: sum(getattr(g.counts, field.name) for g in groups)
              for field in fields(Counts) if field.name != "mode"}
    return Report(Counts("rally" if kind is Rally else "contact", **totals), groups)


def match_rallies(axes, truth, predictions):
    """Count every raw scoring claim, including extra claims in other games."""
    return _match(axes, truth, predictions, Rally)


def match_contacts(axes, truth, predictions):
    """Match visible contacts on the same source and player before inspecting types."""
    return _match(axes, truth, predictions, Contact)
