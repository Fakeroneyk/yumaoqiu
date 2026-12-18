"""Exact maximum cardinality then maximum total utility bipartite matching."""

from fractions import Fraction


def assign(weights):
    """keys are (truth ordinal, output ordinal), values are Fraction or int.

    Successive shortest augmenting paths in the alternating residual graph.
    Ties prefer the lexicographically first sorted edge list: each earlier edge
    has a bit worth more than all later bits. No epsilon, no winner labels.
    Intended for small per-game or per-player probes.
    """
    edges = sorted(weights)
    costs = {pair: (-weights[pair], -(1 << (len(edges) - i - 1)))
             for i, pair in enumerate(edges)}
    left = {(0, a) for a, _ in edges}
    right = {(1, b) for _, b in edges}
    chosen = set()
    while True:
        # Free left vertices have zero distance from the implicit source.
        dist = {v: (0, 0) for v in left - {(0, a) for a, _ in chosen}}
        prev = {}
        for _ in range(len(left) + len(right) - 1):
            changed = False
            for pair, (weight, bit) in costs.items():
                a, b = pair
                u, v = (0, a), (1, b)
                if pair in chosen:
                    u, v = v, u
                    weight, bit = -weight, -bit
                if u not in dist:
                    continue
                cost = dist[u][0] + weight, dist[u][1] + bit
                if v not in dist or cost < dist[v]:
                    dist[v], prev[v] = cost, (u, pair)
                    changed = True
            if not changed:
                break
        ends = (right & dist.keys()) - {(1, b) for _, b in chosen}
        if not ends:
            return sorted(chosen)
        node = min(ends, key=dist.get)
        while node in prev:
            node, pair = prev[node]
            chosen.symmetric_difference_update([pair])


def iou(a, b):
    overlap = max(0, min(a["end"], b["end"]) - max(a["start"], b["start"]))
    return Fraction(overlap, max(a["end"], b["end"]) - min(a["start"], b["start"]))
