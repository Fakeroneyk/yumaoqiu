"""TEST-018A p01, p02, p05–p07. Exhaustive matching and exact-time limits."""
from fractions import Fraction as F
from itertools import combinations, permutations
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.rl_evaluation import assign


def spans(*intervals):
    return tuple((F(a), F(b)) for a, b in intervals)


def ms(*values):
    return tuple(F(v, 1000) for v in values)


def subsets(values):
    return [s for k in range(len(values) + 1) for s in combinations(values, k)]


def brute(n, m, costs):
    """Enumerate all injections, including crossing ones. No time-order pruning."""
    for size in reversed(range(min(n, m) + 1)):
        best = None
        for a in combinations(range(n), size):
            for b in permutations(range(m), size):
                pairs = tuple(zip(a, b))
                if all(pair in costs for pair in pairs):
                    candidate = (sum(costs[pair] for pair in pairs), pairs)
                    if best is None or candidate < best:
                        best = candidate
        if best is not None:
            return best[1]
    raise AssertionError("missing empty assignment")


class AssignTests(unittest.TestCase):
    def check_rallies(self, left, right):
        costs = {}
        edges = []
        for j, (a, b) in enumerate(right):
            for i, (start, end) in enumerate(left):
                overlap = max(F(0), min(end, b) - max(start, a))
                ratio = overlap / ((b - a) + (end - start) - overlap)
                if ratio >= F(1, 2):
                    costs[i, j] = -ratio
                    edges.append((i, j, ratio))
        self.assertEqual(assign.rally_edges(left, right), tuple(edges), (left, right))
        self.assertEqual(assign.rallies(left, right), brute(len(left), len(right), costs),
                         (left, right))

    def check_contacts(self, left, right):
        costs = {(i, j): abs(a - b) for i, a in enumerate(left) for j, b in enumerate(right)
                 if 10 * abs(a - b) <= 1}
        self.assertEqual(assign.contacts(left, right), brute(len(left), len(right), costs),
                         (left, right))

    def test_crossing_rallies(self):
        truth = spans((20, 30), (30, 120))
        outputs = spans((0, 120), (25, 30))
        self.assertEqual(assign.rallies(truth, outputs), ((0, 1), (1, 0)))
        self.check_rallies(truth, outputs)

    def test_shared_boundaries(self):
        truth = spans((0, 1), (1, 2))
        bridge = spans((0, 2))
        self.assertEqual(assign.rallies(truth, bridge), ((0, 0),))
        self.assertEqual(assign.rally_edges(truth, bridge), ((0, 0, F(1, 2)), (1, 0, F(1, 2))))
        # The earlier prediction is needed by the later truth.
        opts = bridge + spans((F(1, 2), 1))
        self.assertEqual(assign.rallies(truth, opts), ((0, 1), (1, 0)))
        self.assertEqual(assign.rallies(truth, spans((2, 3), (3, 4))), ())

    def test_rally_weight_then_order(self):
        truth = spans((0, 2), (2, 4))
        outputs = spans((0, 1), (0, 2), (0, 4), (2, 3))
        self.assertEqual(assign.rallies(truth, outputs), ((0, 1), (1, 2)))
        self.check_rallies(truth, outputs)
        n = 10**30
        close = spans((0, F(n - 1, n)), (0, 1))
        self.assertEqual(assign.rallies(spans((0, 1)), close), ((0, 1),))
        for extra in (-1, 0, 1):
            result = assign.rallies(spans((0, 2)), spans((0, F(n + extra, n))))
            self.assertEqual(result, () if extra < 0 else ((0, 0),))

    def test_contact_traps(self):
        for a, b in [(ms(0, 110), ms(100, 200)), (ms(100, 200), ms(10, 110)),
                     (ms(0, 5), ms(10, 30))]:
            self.assertEqual(assign.contacts(a, b), ((0, 0), (1, 1)))
            self.check_contacts(a, b)
        self.assertEqual(assign.contacts(ms(0, 200), ms(100)), ((0, 0),))
        self.assertEqual(assign.contacts(ms(100), ms(0, 200)), ((0, 0),))
        self.assertEqual(assign.contacts(ms(1, 2), ms(200, 210)), ())
        n = 10**30
        near = (1 - F(1, n - 1), 1 + F(1, n))
        self.assertEqual(assign.contacts((F(1),), near), ((0, 1),))

    def test_source_ticks(self):
        for tick in (5999, 6000, 6001):
            a, b = (F(0),), (F(tick, 60000),)
            expected = ((0, 0),) if tick <= 6000 else ()
            self.assertEqual(assign.contacts(a, b), expected)
            self.assertEqual(assign.contacts(b, a), expected)
        times = (F(1, 10), F(6001, 60000))
        self.assertEqual(assign.contacts(times, times), ((0, 0), (1, 1)))

    def test_exhaustive_rallies(self):
        # All disjoint truth sets and all output sets on a four-tick grid.
        sets = subsets(spans(*combinations(range(4), 2)))
        for left in sets:
            if all(a[1] <= b[0] for a, b in zip(left, left[1:])):
                for right in sets:
                    self.check_rallies(left, right)

    def test_exhaustive_contacts(self):
        sets = subsets(ms(0, 50, 100, 150))
        for left in sets:
            for right in sets:
                self.check_contacts(left, right)

    def test_seeded_small(self):
        rng = random.Random(180207)
        for _ in range(120):
            ticks = sorted(rng.sample(range(14), 8))
            left = tuple((F(a, 7), F(b, 7)) for a, b in zip(ticks[::2], ticks[1::2]))
            right = tuple(sorted((F(a, 7), F(b, 7))
                                 for a, b in rng.sample(list(combinations(range(14), 2)), 4)))
            self.check_rallies(left, right)
            x = tuple(sorted(F(t, 60) for t in rng.sample(range(20), 4)))
            y = tuple(sorted(F(t, 61) for t in rng.sample(range(20), 4)))
            self.check_contacts(x, y)

    def test_invalid_inputs(self):
        for value in [True, 0, 1.0, None, F(-1), F(1 << 128), F(1, 1 << 128)]:
            for side in (0, 1):
                with self.subTest(value=value, side=side):
                    args = [(), ()]
                    args[side] = (value,)
                    with self.assertRaises(ValueError):
                        assign.contacts(*args)
                    args[side] = ((value, F(1)),)
                    with self.assertRaises(ValueError):
                        assign.rallies(*args)
        for bad in [[], None, (F(1), F(0)), (F(0), F(0))]:
            with self.assertRaises(ValueError):
                assign.contacts((), bad)
        for bad in [[], None, (F(1),), ((F(0),),), ([F(0), F(1)],), spans((2, 2)),
                    spans((2, 1)), spans((0, 2), (0, 2)), spans((1, 3), (0, 2))]:
            with self.assertRaises(ValueError):
                assign.rally_edges((), bad)
        overlapping = spans((0, 2), (1, 3))
        with self.assertRaises(ValueError):
            assign.rallies(overlapping, ())
        self.assertEqual(assign.rallies((), overlapping), ())

    def test_scale_boundaries(self):
        maximum = F((1 << 128) - 1)
        self.assertEqual(assign.contacts((maximum,), (maximum,)), ((0, 0),))
        self.assertEqual(assign.rallies(spans((0, maximum)), spans((0, maximum))), ((0, 0),))
        denominators = tuple(F(1, (1 << bits) - 1) for bits in (127, 126, 125))
        with self.assertRaisesRegex(ValueError, "scale"):
            assign.contacts(denominators, ())


class ScaleTests(unittest.TestCase):
    """Run in the serial measurement stage with the other p07 stress cases."""

    def test_thousand_rallies(self):
        left = spans(*((i, i + 1) for i in range(1000)))
        joined = spans(*((i, i + 2) for i in range(999)))
        expected = tuple((i, i) for i in range(1000))
        self.assertEqual(len(assign.rally_edges(left, joined)), 1998)
        for _ in range(2):
            self.assertEqual(assign.rallies(left, joined), expected[:-1])
            self.assertEqual(assign.rallies(left, spans((0, 1)) + joined), expected)
            self.assertEqual(assign.rallies(left, joined + spans((999, 1000))), expected)

    def test_dense_contacts(self):
        left = ms(*range(100))
        expected = tuple((i, i) for i in range(100))
        for _ in range(2):
            self.assertEqual(assign.contacts(left, left), expected)

    def test_edge_limit(self):
        left = tuple(F(t, 10000) for t in range(100))
        right = tuple(F(t, 10000) for t in range(1001))
        self.assertEqual(assign.contacts(left, right[:-1]), tuple((i, i) for i in range(100)))
        with self.assertRaisesRegex(ValueError, "edges"):
            assign.contacts(left, right)

    def test_event_limit(self):
        times = tuple(F(t) for t in range(50001))
        self.assertEqual(assign.contacts(times[:-1], ()), ())
        for rows in [(times, ()), ((), times)]:
            with self.assertRaisesRegex(ValueError, "count"):
                assign.contacts(*rows)
        spans_over = ((F(0), F(1)),) * 50001
        with self.assertRaisesRegex(ValueError, "count"):
            assign.rallies((), spans_over)


if __name__ == "__main__":
    unittest.main()
