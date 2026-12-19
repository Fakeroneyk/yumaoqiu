"""Exact assignment for one sorted group of distinct physical events.

Each input side is bounded by MAX_EVENTS, with MAX_EDGES eligible pairs.
Times are nonnegative rational seconds with at most MAX_BITS per component.
Contacts additionally bound the common tick scale, including 1/10 second.
One video time base and manual milliseconds need at most 41 bits for it.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby
from math import gcd, lcm
from operator import itemgetter


MAX_EVENTS = 50_000
MAX_EDGES = 100_000
MAX_BITS = 128
MAX_SCALE_BITS = 256
_HALF = Fraction(1, 2)
_ZERO = Fraction(0)

Interval = tuple[Fraction, Fraction]
Pairs = tuple[tuple[int, int], ...]
Edge = tuple[int, int, Fraction]


def _check_size(rows):
    if type(rows) is not tuple or len(rows) > MAX_EVENTS:
        raise ValueError("event tuple or count")


def _check_time(t):
    if type(t) is not Fraction:
        raise ValueError("rational seconds required")
    a, b = getattr(t, "numerator", None), getattr(t, "denominator", None)
    if (type(a) is not int or type(b) is not int or a < 0 or b <= 0
            or max(a.bit_length(), b.bit_length()) > MAX_BITS or gcd(a, b) != 1):
        raise ValueError("invalid or oversized time")


def _check_intervals(rows, *, disjoint):
    _check_size(rows)
    previous = None
    for row in rows:
        if type(row) is not tuple or len(row) != 2:
            raise ValueError("interval pair required")
        start, end = row
        _check_time(start)
        _check_time(end)
        if end <= start or (previous is not None and
                            (row <= previous or (disjoint and start < previous[1]))):
            raise ValueError("empty, unordered, duplicate or overlapping interval")
        previous = row


def rally_edges(left: tuple[Interval, ...], right: tuple[Interval, ...]) -> tuple[Edge, ...]:
    """All qualifying (truth, prediction, tIoU) edges in prediction, truth order."""
    _check_intervals(left, disjoint=True)
    _check_intervals(right, disjoint=False)
    ends = [end for _, end in left]
    edges = []
    for j, (start, end) in enumerate(right):
        # Overlap must cover at least half of this prediction. The closure
        # of the truth interval therefore contains its midpoint, even at a tie.
        midpoint = (start + end) / 2
        i = bisect_left(ends, midpoint)
        while i < len(left) and left[i][0] <= midpoint:
            a, b = left[i]
            overlap = min(end, b) - max(start, a)
            union = max(end, b) - min(start, a)
            if 2 * overlap >= union:
                if len(edges) >= MAX_EDGES:
                    raise ValueError("too many rally edges")
                edges.append((i, j, overlap / union))
            i += 1
    return tuple(edges)


def rallies(left: tuple[Interval, ...], right: tuple[Interval, ...]) -> Pairs:
    """Maximize pair count, then total tIoU, then prefer the earliest pairs."""
    edges = rally_edges(left, right)
    n = len(left)
    private = [None] * n
    shared = [None] * (n + 1)
    for j, group in groupby(edges, key=itemgetter(1)):
        first, *others = group
        i, _, score = first
        if not others:
            # The first prediction wins a tie because j is increasing.
            if private[i] is None or score > private[i][0]:
                private[i] = (score, j)
        else:
            # Two disjoint overlaps of at least half must partition the
            # prediction exactly. Both truths are contained in it, so only
            # one distinct prediction can join this adjacent pair.
            if score != _HALF or others != [(i + 1, j, _HALF)] or shared[i + 1] is not None:
                raise ValueError("inconsistent shared interval")
            shared[i + 1] = j

    # At each suffix boundary the incoming shared prediction is free or
    # already used. Every optimum includes a best private edge whenever it
    # exceeds 1/2, since replacing a shared edge frees a prediction at no
    # count cost. All other chosen edges contribute exactly 1/2. Thus for
    # equal counts only the current private bonus can differ between choices.
    # Maximizing (count, score, -j) also puts any current pair before a skip.
    free = used = 0
    skip = len(right)
    choices = [None] * n
    for i in reversed(range(n)):
        best = (free, _ZERO, -skip)
        if private[i] is not None:
            score, j = private[i]
            best = (free + 1, score, -j)
        incoming, outgoing = shared[i], shared[i + 1]
        if outgoing is not None:
            best = max(best, (used + 1, _HALF, -outgoing))
        available = best
        if incoming is not None:
            available = max(best, (free + 1, _HALF, -incoming))
        choices[i] = (-available[2], -best[2])
        free, used = available[0], best[0]

    pairs = []
    blocked = False
    for i, choice in enumerate(choices):
        j = choice[blocked]
        if j != skip:
            pairs.append((i, j))
        blocked = j == shared[i + 1]
    return tuple(pairs)


@dataclass(frozen=True, slots=True, eq=False, repr=False)
class _Chain:
    # One optimal suffix is built per edge. Distinct chains differ at their
    # first pair, so a lexicographic tie needs no path-sized integer or copy.
    rank: tuple[int, int, int, int]  # negative count, error ticks, i, j
    tail: "_Chain | None"


def _prefix(tree, k):
    """Return the best chain in the first k reversed prediction ranks."""
    best = None
    while k:
        chain = tree[k]
        if chain is not None and (best is None or chain.rank < best.rank):
            best = chain
        k -= k & -k
    return best


def _insert(tree, k, chain):
    while k < len(tree):
        if tree[k] is None or chain.rank < tree[k].rank:
            tree[k] = chain
        k += k & -k


def _scale(left, right):
    scale = 10
    for rows in (left, right):
        _check_size(rows)
        previous = None
        for t in rows:
            _check_time(t)
            if previous is not None and t <= previous:
                raise ValueError("unordered or duplicate contact")
            previous = t
            scale = lcm(scale, t.denominator)
            if scale.bit_length() > MAX_SCALE_BITS:
                raise ValueError("contact time scale too large")
    return scale


def contacts(left: tuple[Fraction, ...], right: tuple[Fraction, ...]) -> Pairs:
    """Maximize count within 100 ms, then minimize total error and pair order."""
    scale = _scale(left, right)
    limit = scale // 10
    ticks = [t.numerator * (scale // t.denominator) for t in right]
    windows = []
    total = 0
    for t in left:
        point = t.numerator * (scale // t.denominator)
        lo = bisect_left(ticks, point - limit)
        hi = bisect_right(ticks, point + limit)
        total += hi - lo
        if total > MAX_EDGES:
            raise ValueError("too many contact edges")
        windows.append((point, lo, hi))

    # Uncrossing two time pairs preserves the tolerance, cannot increase
    # their absolute error sum, and wins a tie by the earlier prediction.
    # A Fenwick tree stores optimal chains starting strictly after (i, j).
    # Descending i and ascending j keep earlier inserts of this same truth
    # outside the strict prefix query. Each edge costs O(log len(right)).
    m = len(right)
    tree = [None] * (m + 1)
    for i in reversed(range(len(left))):
        point, lo, hi = windows[i]
        for j in range(lo, hi):
            tail = _prefix(tree, m - j - 1)
            count, error = (-1, abs(point - ticks[j]))
            if tail is not None:
                count += tail.rank[0]
                error += tail.rank[1]
            _insert(tree, m - j, _Chain((count, error, i, j), tail))
    head = _prefix(tree, m)
    pairs = []
    while head is not None:
        pairs.append(head.rank[2:])
        head = head.tail
    return tuple(pairs)
