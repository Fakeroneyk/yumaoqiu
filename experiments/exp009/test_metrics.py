"""Synthetic acceptance cases for EXP-009. No video, human labels or model."""

import copy
from fractions import Fraction
from itertools import combinations, product
import unittest

import metrics as m
from matching import assign
from synthetic import build


def measure(t, p, reviews=None):
    frozen = m.freeze(t, m.lock(t), p)
    return m.evaluate(frozen, m.sha(frozen), reviews or [])


class Metrics(unittest.TestCase):
    def setUp(self):
        self.t, self.p, self.r = build()

    def run_case(self):
        return measure(self.t, self.p, self.r)

    def test_reference_801(self):
        report = self.run_case()["801"]
        self.assertTrue(report["mixed"])
        for k in m.CLASSES:
            s = report[k]
            self.assertEqual([s["segments"], s["G"], s["A"], s["C"]], [20, 100000, 80000, 72000])
            self.assertEqual(s["rejected"], 20000)
            self.assertTrue(s["rates_met"])
        self.assertEqual(report["excluded_ms"], 2000)

    def test_scene_overlap_and_unscanned(self):
        p = self.p["scenes"]
        p.append(p[0].copy())  # same automatic label cannot double the duration
        self.assertEqual(self.run_case()["801"]["singles"]["C"], 72000)
        p.append(dict(p[0], label="training", end=1))
        s = self.run_case()["801"]["singles"]
        self.assertEqual(s["G"], 100000)
        self.assertEqual(s["A"], 79999)
        self.assertFalse(s["rates_met"])
        self.assertEqual(s["confusion"]["conflict"], 1)
        p.clear()
        s = self.run_case()["801"]["singles"]
        self.assertEqual(s["A"], 0)
        self.assertIsNone(s["rates_met"])
        self.assertIsNone(s["accuracy"])
        self.assertEqual(s["confusion"]["unscanned"], 100000)

    def test_scene_rejections(self):
        p = self.p["scenes"]
        p.clear()
        for i, label in enumerate(("pending", "candidate", "skipped", "manual", "rest")):
            p.append(dict(src="s00", start=1000*i, end=1000*(i+1), label=label))
        s = self.run_case()["801"]["singles"]
        self.assertEqual((s["G"], s["A"]), (100000, 0))
        self.assertEqual(s["confusion"]["rest"], 1000)

    def test_scene_quota_and_accuracy_edge(self):
        self.t["scenes"][0]["end"] = 3000
        self.t["scenes"].append(dict(self.t["scenes"][0], start=3000, end=5000))
        with self.assertRaises(ValueError):
            m.lock(self.t)  # cannot split one continuous segment for quota
        self.t, self.p, self.r = build()
        self.p["scenes"][0]["end"] -= 1
        self.p["scenes"][1]["start"] -= 1
        s = self.run_case()["801"]["singles"]
        self.assertEqual((s["A"], s["C"], s["rates_met"]), (80000, 71999, False))

    def test_reference_802_and_post_review(self):
        r = self.run_case()["802"]
        self.assertEqual(r["games"], 10)
        s = r["singles"]
        self.assertEqual([s[x] for x in ("truth", "matched", "decided", "correct", "outputs")],
                         [100, 90, 70, 70, 72])
        self.assertFalse(s["rates_met"])
        self.assertTrue(r["doubles"]["rates_met"])
        self.assertTrue(r["review"]["all_balanced"])
        self.r[0]["winners"].reverse()  # same final tally, different points
        other = self.run_case()["802"]
        self.assertFalse(other["review"]["all_balanced"])
        self.assertEqual(other["singles"], s)
        self.assertFalse(measure(self.t, self.p)["802"]["review"]["all_balanced"])

    def test_repeated_outputs_and_conflict(self):
        p = self.p["rallies"]
        p.append(dict(p[0], id="zz1"))
        s = self.run_case()["802"]["singles"]
        self.assertEqual((s["correct"], s["outputs"], s["decided"]), (70, 73, 70))
        p.append(dict(p[0], id="zz2", winner="B"))
        s = self.run_case()["802"]["singles"]
        self.assertEqual((s["correct"], s["outputs"], s["decided"]), (69, 74, 69))

    def test_same_payload_repeated(self):
        p = self.p["rallies"]
        p.append(p[0].copy())
        s = self.run_case()["802"]["singles"]
        self.assertEqual((s["correct"], s["outputs"], s["decided"]), (70, 73, 70))
        p[-1]["winner"] = "B"
        with self.assertRaises(ValueError):
            self.run_case()

    def test_multiple_copies_one_prediction_node_per_id(self):
        # Each candidate has an edge to two truths. Extra transmissions remain
        # in the error counts, never in the number of matchable predictions.
        self.t["hits"][1]["at"] = 10400
        for field in ("rallies", "hits"):
            event = self.p[field][0].copy()
            if field == "rallies":
                event["end"] = 400
            self.p[field] = [event.copy() for _ in range(3)]
        result = self.run_case()
        single, hits = result["802"]["singles"], result["804"]
        self.assertEqual((single["matched"],single["outputs"],single["extra"]),(1,3,2))
        self.assertEqual((hits["matched"],hits["extra"]),(1,2))
        self.assertEqual(len(result["802"]["pairs"]),1)
        self.assertEqual(len(hits["pairs"]),1)

    def test_aliases_share_one_physical_event_across_truth_order(self):
        self.t["hits"][1]["at"] = 10400
        rally = dict(self.p["rallies"][0], end=400)
        hit = self.p["hits"][0]
        for reverse, n in product((False, True), (1, 2, 3, 7, 64)):
            with self.subTest(reverse=reverse, n=n):
                for field, event in (("rallies", rally), ("hits", hit)):
                    self.t[field].sort(key=lambda r: r["id"], reverse=reverse)
                    self.p[field] = [dict(event, id=f"alias{k:02}") for k in reversed(range(n))]
                result = self.run_case()
                game, hits = result["802"], result["804"]
                s = game["singles"]
                self.assertEqual((s["matched"], s["outputs"], s["extra"]), (1, n, n-1))
                self.assertEqual((hits["matched"], hits["extra"]), (1, n-1))
                for group, first in ((game, "r00_00"), (hits, "h00_0")):
                    self.assertEqual([(p["truth"], p["pred"]) for p in group["pairs"]],
                                     [(first, "alias00")])

    def test_alias_consensus_ignores_id_order(self):
        # An abstention supplies no side. Reordering or renaming the transport
        # IDs cannot select a favourable winner or stroke type.
        rally, hit = self.p["rallies"][0], self.p["hits"][0]
        for first, last in (("a", "z"), ("z", "a")):
            self.p["rallies"] = [dict(rally, id=first, winner=None), dict(rally, id=last)]
            self.p["hits"] = [dict(hit, id=first), dict(hit, id=last, kind="drive")]
            result = self.run_case()
            s = result["802"]["singles"]
            self.assertEqual((s["matched"], s["decided"], s["correct"], s["outputs"]),
                             (1, 1, 1, 1))
            h = result["804"]
            self.assertEqual((h["matched"], h["extra"], h["types"]["drop"]["wrong_kind"]),
                             (1, 1, 1))
            self.p["rallies"][0]["winner"] = "B"
            s = self.run_case()["802"]["singles"]
            self.assertEqual((s["decided"], s["correct"], s["outputs"], s["conflicts"]),
                             (0, 0, 2, 1))

    def test_alternate_unmatched_conflicting_group(self):
        r = self.p["rallies"][0]
        for first, last in (("a", "z"), ("z", "a")):
            self.p["rallies"] = [dict(r, end=100, id=first), r,
                                 dict(r, end=100, id=last, winner="B")]
            s = self.run_case()["802"]["singles"]
            self.assertEqual((s["matched"], s["extra"], s["decided"], s["conflicts"]),
                             (1, 2, 0, 1))
            self.p["rallies"][-1]["end"] = 99  # iou below threshold: no veto
            s = self.run_case()["802"]["singles"]
            self.assertEqual((s["matched"], s["extra"], s["decided"], s["conflicts"]),
                             (1, 2, 1, 0))

    def test_tie_between_events_uses_time_before_transport_id(self):
        rally, hit = self.p["rallies"][0], self.p["hits"][0]
        for first, last in (("a", "z"), ("z", "a")):
            self.p["rallies"] = [dict(rally, id=first, end=100),
                                 dict(rally, id=last, start=100, winner=None)]
            self.p["hits"] = [dict(hit, id=first, at=10100),
                              dict(hit, id=last, at=10300, kind="drive")]
            result = self.run_case()
            self.assertEqual(result["802"]["pairs"][0]["pred"], first)
            self.assertEqual(result["802"]["singles"]["correct"], 1)
            self.assertEqual(result["804"]["pairs"][0]["delta_ms"], -100)
            self.assertEqual(result["804"]["types"]["drop"]["wrong_kind"], 0)

    def test_review_cannot_replace_a_point_with_same_side(self):
        self.r[0]["points"][0] = self.r[0]["points"][1]
        self.assertFalse(self.run_case()["802"]["review"]["all_balanced"])

    def test_tiny_graphs_against_enumeration(self):
        # Differential oracle enumerates every possible injective subset.
        edges = list(product(range(3), repeat=2))
        for mask in range(1 << len(edges)):
            subset = [e for i, e in enumerate(edges) if mask >> i & 1]
            candidates = [c for size in range(4) for c in combinations(subset, size)
                          if len({a for a, b in c}) == len({b for a, b in c}) == size]
            for scale in (1, 0, -1):
                weights = {e: scale*Fraction(3 + (sum(e) % 3), 5) for e in subset}
                best = min(candidates, key=lambda c: (-len(c), -sum(weights[e] for e in c), c))
                self.assertEqual(assign(weights), list(best))

    def test_score_threshold_and_zero(self):
        p = self.p["rallies"]
        p[:] = [dict(r, id="p"+r["id"]) for r in self.t["rallies"] if r["winner"] != "let"]
        for i in (0, 1):
            p[i]["winner"] = "B"
        self.assertTrue(self.run_case()["802"]["singles"]["rates_met"])
        p[2]["winner"] = "B"
        self.assertFalse(self.run_case()["802"]["singles"]["rates_met"])
        p.clear()
        s = self.run_case()["802"]["all"]
        self.assertEqual((s["truth"], s["matched"], s["decided"]), (200, 0, 0))
        self.assertIsNone(s["winner_accuracy"])
        self.assertIsNone(s["rates_met"])

    def test_half_open_and_training_leak(self):
        p = self.p["rallies"]
        p.append(dict(p[0], id="z", start=9999, end=10000))
        self.assertEqual(self.run_case()["801"]["training_scores"], 0)
        p[-1]["end"] += 1
        r = self.run_case()
        self.assertEqual(r["801"]["training_scores"], 1)
        self.assertEqual(r["802"]["all"]["outputs"], 143)

    def test_same_game_and_source_only(self):
        p = self.p["rallies"]
        p[:] = [dict(p[0], game="g01"), dict(p[1], src="s01")]
        s = self.run_case()["802"]["all"]
        self.assertEqual((s["matched"], s["outputs"]), (0, 2))

    def test_iou_and_tie_invariant(self):
        p = self.p["rallies"]
        p[:] = [dict(p[0], end=100, id="z"), dict(p[0], end=100, id="a")]
        r = self.run_case()["802"]["pairs"]
        self.assertEqual((len(r), r[0]["pred"], r[0]["iou"]), (1, "a", "1/2"))
        p.reverse()
        self.assertEqual(self.run_case()["802"]["pairs"], r)
        for row in p:
            row["end"] -= 1
        self.assertEqual(self.run_case()["802"]["pairs"], [])

    def test_maximum_count_then_overlap(self):
        p = self.p["rallies"]
        p[:] = [dict(p[0], end=400, id="a"), dict(p[0], end=100, id="b")]
        r = self.run_case()["802"]["pairs"]
        self.assertEqual([pair["pred"] for pair in r], ["b", "a"])
        p.append(dict(p[0], id="z", end=200))
        r = self.run_case()["802"]["pairs"]
        self.assertEqual([pair["pred"] for pair in r], ["z", "a"])

    def test_group_missing_wrong_person_and_duplicate(self):
        r = self.run_case()["803"]
        self.assertEqual((r["groups"], r["within_one"], r["missed"]), (20, 18, 1))
        self.assertTrue(r["quota_met"])
        p = self.p["groups"]
        p[0]["player"] = "other"
        p.append(dict(p[1], id="extra"))
        r = self.run_case()["803"]
        self.assertEqual((r["within_one"], r["wrong_player"], r["ambiguous"]), (16, 1, 1))
        self.assertFalse(r["quota_met"])

    def test_hit_tolerance_false_positives_and_missing(self):
        r = self.run_case()["804"]
        self.assertEqual((r["visible"], r["matched"], r["occluded"]), (100, 90, 20))
        self.assertTrue(r["quota_met"])
        p = self.p["hits"]
        p.append(dict(p[0], id="extra"))
        self.assertEqual(self.run_case()["804"]["extra"], r["extra"]+1)
        p[1]["player"] = "other"
        r = self.run_case()["804"]
        self.assertEqual(r["matched"], 89)
        self.assertFalse(r["quota_met"])
        p.clear()
        self.assertEqual(self.run_case()["804"]["missed"], 100)

    def test_hit_direction_proximity_and_type(self):
        p = self.p["hits"]
        p[:] = [dict(p[0], id="z", at=10100, kind="drive"),
                dict(p[0], id="b", at=10099, kind="drop")]
        r = self.run_case()["804"]
        self.assertEqual((r["matched"], r["extra"], r["pairs"][0]["delta_ms"]), (1, 1, -100))
        self.assertEqual(r["types"]["drop"]["wrong_rate"], 1)
        p.append(dict(p[0], id="zz", at=10201))
        self.assertEqual(self.run_case()["804"]["pairs"][0]["pred"], "zz")

    def test_group_rejection_and_cohort_overflow(self):
        self.p["groups"][1]["count"] = None
        r = self.run_case()["803"]
        self.assertEqual((r["groups"], r["rejected"], r["within_one"]), (20, 1, 17))
        self.t["groups"].append(dict(self.t["groups"][0], id="more", player="other"))
        with self.assertRaises(ValueError):
            m.lock(self.t)
        self.t["groups"].pop()
        self.t["hits"][5]["visible"] = True
        with self.assertRaises(ValueError):
            m.lock(self.t)

    def test_zero_scene_truth_and_mixed(self):
        self.t["groups"].clear()
        self.t["hits"].clear()
        self.t["games"].clear()
        self.t["rallies"].clear()
        self.t["scenes"] = [dict(s, end=15000) if s["label"] == "singles" else s
                            for s in self.t["scenes"] if s["label"] not in ("training", "doubles")]
        report = measure(self.t, self.p)
        self.assertIsNone(report["801"]["training"]["coverage"])
        self.assertEqual(report["shortfalls"]["training"], 20)
        self.assertEqual(report["shortfalls"]["mixed"], 1)

    def test_underfilled_or_empty(self):
        self.t["games"].clear()
        self.t["rallies"].clear()
        self.t["groups"].pop()
        self.t["hits"].pop(0)
        r = measure(self.t, self.p)
        self.assertIsNone(r["802"]["all"]["recall"])
        self.assertIsNone(r["803"]["quota_met"])
        self.assertIsNone(r["804"]["quota_met"])
        self.assertEqual(r["shortfalls"], {"games": 10, "groups": 1, "visible": 1})

    def test_invalid_or_missing_truth_rejected(self):
        for table, fields in [
            ("manifest", {"venue": ""}), ("manifest", {"event": " "}),
            ("scenes", {"label": "unknown"}), ("scenes", {"start": 1}),
            ("scenes", {"start": -1}), ("scenes", {"end": 5001}),
            ("games", {"complete": False}), ("games", {"final": [14, 5]}),
            ("rallies", {"end": 0}), ("rallies", {"winner": None}),
            ("rallies", {"game": "g01"}), ("groups", {"attempts": ["occluded"]}),
            ("groups", {"attempts": ["unknown"]}), ("groups", {"start": 100}),
            ("hits", {"at": True}), ("hits", {"visible": None}),
        ]:
            with self.subTest(table=table, fields=fields), self.assertRaises(ValueError):
                t = copy.deepcopy(self.t)
                t[table][0].update(fields)
                m.lock(t)
        for table in self.t:
            with self.subTest(missing=table), self.assertRaises(ValueError):
                m.lock({k: v for k, v in self.t.items() if k != table})
        self.t["rallies"].pop(0)
        with self.assertRaises(ValueError):
            m.lock(self.t)

    def test_leakage_and_duplicates(self):
        for key in ("id", "event", "venue", "origin"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                t = copy.deepcopy(self.t)
                t["manifest"][-1][key] = t["manifest"][0][key]
                m.lock(t)
        for table in ("scenes", "rallies", "games", "groups", "hits"):
            with self.subTest(table=table), self.assertRaises(ValueError):
                t = copy.deepcopy(self.t)
                t[table].append(dict(t[table][0], id="dup"))
                m.lock(t)

    def test_freeze_and_prediction_validation(self):
        digest = m.lock(self.t)
        frozen = m.freeze(self.t, digest, self.p)
        self.t["manifest"][0]["venue"] = "changed"
        with self.assertRaises(ValueError):
            m.freeze(self.t, digest, self.p)
        with self.assertRaises(ValueError):
            m.evaluate(frozen+b" ", m.sha(frozen), self.r)
        for table, fields in [
            ("scenes", {"label": "bad"}), ("rallies", {"winner": "let"}),
            ("hits", {"src": "dev"}), ("hits", {"at": 16100}),
            ("groups", {"count": True}), ("groups", {"count": -1}),
        ]:
            with self.subTest(table=table, fields=fields), self.assertRaises(ValueError):
                p = copy.deepcopy(self.p)
                p[table][0].update(fields)
                m.freeze(self.t, m.lock(self.t), p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
