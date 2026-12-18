"""REVIEW-020. Synthetic-only QA checks of event identity versus transport ID."""
from hashlib import sha256
import unittest

from contract import freeze, lock
from metrics import evaluate
from synthetic import build


class PhysicalEvents(unittest.TestCase):
    """Each test scores sealed inputs through the evaluator's public entry point."""

    def setUp(self):
        self.truth, self.auto, self.review = build()
        # Remove two unrelated false let scores. Substituting one merged point
        # for the first two points now crosses both 90/100 and 70/100.
        lets = {"p" + a["id"] for a in self.truth["rallies"] if a["winner"] == "let"}
        self.auto["rallies"] = [r for r in self.auto["rallies"] if r["id"] not in lets]
        # A single contact at 10300 ms is 100 ms from each of two true contacts.
        self.truth["hits"][1]["at"] = 10400
        self.manifest = lock(self.truth)

    def measure(self):
        sealed = freeze(self.truth, self.manifest, self.auto)
        report = evaluate(sealed, sha256(sealed).hexdigest(), self.review)
        self.assertEqual(report["release"], "NOT_EVALUATED")
        return report["802"], report["804"]

    def replace_two(self, table, variants):
        event = dict(self.auto[table][0])
        if table == "rallies":
            event["end"] = 400
        self.auto[table][:2] = [dict(event, **change) for change in variants]

    def test_alias_rally(self):
        self.replace_two("rallies", [{}, {"id": "retry"}])
        games, _ = self.measure()
        s = games["singles"]
        self.assertEqual((s["matched"], s["decided"], s["correct"], s["outputs"],
                         s["extra"], s["rates_met"]), (89, 69, 69, 70, 1, False))

    def test_alias_hit(self):
        self.replace_two("hits", [{}, {"id": "retry"}])
        _, h = self.measure()
        self.assertEqual((h["matched"], h["missed"], h["extra"], h["quota_met"]),
                         (89, 11, 6, False))

    def test_opposite_winners(self):
        self.replace_two("rallies", [{"id": "aa"}, {"id": "zz", "winner": "B"}])
        for _ in range(2):
            games, _ = self.measure()
            s = games["singles"]
            self.assertEqual((s["matched"], s["decided"], s["correct"], s["outputs"],
                              s["conflicts"], s["extra"]), (89, 68, 68, 70, 1, 1))
            self.auto["rallies"].reverse()

    def test_incompatible_kinds(self):
        # The nearest two truths are drop, drive. Predicting both labels on
        # one contact must not earn two hits or a correct type by ID ordering.
        self.replace_two("hits", [{"id": "aa"}, {"id": "zz", "kind": "drive"}])
        for _ in range(2):
            _, h = self.measure()
            self.assertEqual((h["matched"], h["extra"], h["quota_met"]), (89, 6, False))
            first = h["types"]["drop"]
            self.assertTrue(first.get("wrong_kind", 0) or first.get("conflicts", 0))
            self.auto["hits"].reverse()

    def test_mixed_alias_and_transport_repeat(self):
        for table in ("hits", "rallies"):
            self.replace_two(table, [{}, {}, {"id": "x"}, {"id": "x"}, {"id": "y"}])
        games, h = self.measure()
        s = games["singles"]
        self.assertEqual((s["matched"], s["correct"], s["outputs"], s["extra"]),
                         (89, 69, 73, 4))
        self.assertEqual((h["matched"], h["extra"]), (89, 9))

    def test_distinct_source_equal_times(self):
        # First points on different sources are at exactly the same time.
        for table in ("hits", "rallies"):
            self.auto[table] = [next(r for r in self.auto[table] if r["src"] == src)
                                for src in ("s00", "s01")]
        games, h = self.measure()
        self.assertEqual((games["singles"]["matched"], h["matched"]), (2, 2))

    def test_adjacent_events_preserved(self):
        self.auto["rallies"] = self.auto["rallies"][:2]
        self.auto["hits"] = [dict(r, at=t) for r, t in zip(self.auto["hits"], (10299, 10301))]
        games, h = self.measure()
        self.assertEqual((games["singles"]["matched"], h["matched"]), (2, 2))

    def test_other_player_cannot_mask_original(self):
        p = self.auto["hits"]
        p[:] = [dict(p[0], id="aa", player="other"), dict(p[0], id="zz")]
        _, h = self.measure()
        self.assertEqual((h["matched"], h["extra"], h["pairs"][0]["pred"]), (1, 1, "zz"))

    def test_reused_id_changed_payload_rejected(self):
        for table in ("hits", "rallies"):
            p = self.auto[table]
            p.append(dict(p[1], id=p[0]["id"]))
            with self.assertRaises(ValueError):
                self.measure()
            p.pop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
