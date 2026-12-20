"""Experiments only. The detector cannot supply the requested frame indices."""
from copy import deepcopy
import unittest

import sampling as s


def obs(kind="none", refine=False):
    return dict(kind=kind, confidence=400, features={"change": 14}, reason="control", refine=refine)


def packet(ids, pairs, replies):
    return dict(delivered=ids, comparisons=[[a, b, x] for (a, b), x in zip(pairs, replies)])


def coarse(changes):
    ids = [0, 3, 6, 9, 12, 15, 18, 21]
    pairs = list(zip(ids, ids[1:]))
    return packet(ids, pairs, [changes.get(b, obs()) for _, b in pairs])


def dense(changes):
    ids = list(range(24))
    return packet(ids, zip(ids, ids[1:]), [changes.get(i, obs()) for i in ids[1:]])


class Sampling(unittest.TestCase):
    def test_no_inferred_boundary_or_access(self):
        for mode in ("sparse", "adaptive"):
            result = s.normalize(mode, [coarse({})])
            self.assertEqual(result["visited"], list(range(0, 24, 3)))
            self.assertEqual(len(result["gaps"]), 7)
            self.assertIn([6, 9, "none"], result["gaps"])
            self.assertEqual(result["points"], [])
        row = coarse({9: obs("cut", True)})
        out = s.normalize("sparse", [row])
        self.assertEqual(out["points"], [])
        self.assertIn([6, 9, "cut"], out["gaps"])

    def test_only_flagged_neighborhood(self):
        first = coarse({9: obs("cut", True)})
        ids = list(range(3, 13))
        pairs = list(zip(ids, ids[1:]))
        extra = packet([i for i in ids if i % 3], pairs, [obs("cut" if b in (7, 8) else "none") for _, b in pairs])
        result = s.normalize("adaptive", [first, extra])
        self.assertEqual(result["points"], [["cut", 7], ["cut", 8]])
        self.assertEqual(result["visited"], sorted(set(ids) | set(range(0, 24, 3))))
        self.assertEqual(result["gaps"], [[0, 3, "none"], [12, 15, "none"],
                                          [15, 18, "none"], [18, 21, "none"]])
        for records in ([first], [coarse({}), extra], [first, extra, extra],
                        [first, dict(extra, delivered=ids)]):
            with self.assertRaises(ValueError):
                s.normalize("adaptive", records)

    def test_edges_and_overlap(self):
        work = s.refinement(coarse({3: obs("pan", True), 6: obs("pan", True),
                                    21: obs("unknown", True)}))
        self.assertEqual(work, [(i, i+1) for i in (*range(9), *range(15, 23))])

    def test_points_and_spans(self):
        row = dense({1: obs("lines"), 3: obs("roll"), 6: obs("pan"), 7: obs("pan"),
                     8: obs("pan"), 10: obs("fade"), 15: obs("unknown"), 23: obs("zoom")})
        result = s.normalize("full", [row])
        self.assertEqual(result["points"], [["lines", 1], ["roll", 3], ["zoom", 23]])
        self.assertEqual(result["spans"], [["pan", 6, 8], ["unknown", 10, 11], ["unknown", 15, 16]])

    def test_untrusted_receipt(self):
        batch = dense({})
        for path, value in [(("delivered", 0), False), (("delivered", 1), 0),
                            (("comparisons", 1, 0), True), (("comparisons", 2, 1), 24),
                            (("comparisons", 0, 2, "confidence"), True),
                            (("comparisons", 0, 2, "features"), {"x": 0.5}),
                            (("comparisons", 0, 2, "refine"), 0),
                            (("comparisons", 0, 2, "kind"), "stable"),
                            (("comparisons", 0, 2, "reason"), "")]:
            row = deepcopy(batch)
            obj = row
            for k in path[:-1]:
                obj = obj[k]
            obj[path[-1]] = value
            with self.assertRaises(ValueError):
                s.normalize("full", [row])
        for k in batch:
            row = deepcopy(batch)
            row[k].pop()
            with self.assertRaises(ValueError):
                s.normalize("full", [row])
        for mode in ("adaptive", "sparse", "bad"):
            with self.assertRaises(ValueError):
                s.normalize(mode, [batch])
