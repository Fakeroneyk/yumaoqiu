"""Separate 'no current approval' from counterfactual trust in old stability."""
import unittest
from unittest.mock import patch

from test_wire25 import example
from source25 import media
import challenge as ch


def findings(points=(), spans=()):
    return dict(visited=list(range(41)), points=list(points), spans=list(spans), gaps=[])


MASK = dict(cuts=[], pan=[], unknown=[[13, 20]], latent=[16, 17])
CUTS = dict(cuts=[7, 8], pan=[], unknown=[], latent=[])
PAN = dict(cuts=[], pan=[[7, 12], [20, 22]], unknown=[], latent=[])


class Challenges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.film, _ = example(7)

    def test_old_anchor_after_recovery(self):
        r = ch.exercise(self.film, MASK, findings(spans=[["occlusion", 13, 20], ["unknown", 14, 20]]))
        self.assertEqual(r["uncovered"], [])
        self.assertEqual(r["hazard_ticks"], 34000)
        self.assertEqual(r["recoveries"], [20])
        self.assertEqual(r["stress"]["old"], [])
        self.assertEqual(r["stress"]["anchors"], [])
        self.assertEqual(r["stress"]["cross"], [])
        self.assertEqual(r["baseline"]["anchor_rechecks"], 21)
        self.assertEqual(r["baseline"]["blocked"], 41)

    def test_silent_miss_is_measured(self):
        r = ch.exercise(self.film, MASK, findings())
        self.assertEqual(r["uncovered"], list(range(13, 20)))
        self.assertEqual(r["stress"]["old"], list(range(13, 41)))
        self.assertEqual(r["stress"]["anchors"], list(range(13, 41)))
        self.assertEqual(r["stress"]["cross"], [13, 16, 17, 20])
        self.assertEqual(r["baseline"]["blocked"], 41)

    def test_unrelated_warning_cannot_hide_missing_risk(self):
        r = ch.exercise(self.film, CUTS, findings([["cut", 39]]))
        self.assertEqual(r["uncovered"], [6, 7, 8])
        self.assertEqual(r["stress"]["old"], [])
        self.assertIn(8, r["stress"]["anchors"])
        self.assertEqual(r["borders"], [7, 8])

    def test_detected_cut_and_movement(self):
        r = ch.exercise(self.film, CUTS, findings([["cut", 7], ["cut", 8]]))
        self.assertEqual(r["uncovered"], [])
        self.assertEqual(r["stress"], dict(anchors=[], cross=[], old=[]))
        r = ch.exercise(self.film, PAN, findings(spans=[["pan", 7, 12], ["pan", 20, 22]]))
        self.assertEqual(r["recoveries"], [12, 22])
        self.assertEqual(r["hazard_ticks"], 34000)
        self.assertEqual(r["uncovered_ticks"], 0)

    def test_unverified_projection_failure_is_fatal(self):
        with patch.object(ch, "project", return_value=ch.P):
            self.assertRaises(ValueError, ch.exercise, self.film, MASK, findings())

    def test_noncentral_projection_cannot_pass_as_refusal(self):
        correct = ch.project
        for position in (16, 20, 21):
            def swapped(chart, key, calibration, source, kind, point):
                if chart.video.ordinal(key) == position and not chart.at(chart.video.key_at(0)).blocked:
                    return (ch.P[0]/2, ch.P[1]/2)
                return correct(chart, key, calibration, source, kind, point)
            covered = findings(spans=[["occlusion", 13, 20]])
            with self.subTest(position=position), patch.object(ch, "project", side_effect=swapped):
                self.assertRaises(ValueError, ch.exercise, self.film, MASK, covered)

    def test_last_clear_anchor_after_irrelevant_early_alarm(self):
        r = ch.exercise(self.film, MASK, findings([["cut", 2]]))
        self.assertEqual(r["stress"]["anchors"], [])
        self.assertEqual(r["uncovered_ticks"], 34000)
        self.assertEqual(r["recent"]["anchors"], list(range(13, 41)))
        self.assertEqual(r["recent"]["cross"], [13, 16, 17, 20])
        self.assertEqual(r["recent"]["checks"], [[12, 13, 41]])

    def test_recent_anchor_changes_at_next_motion(self):
        r = ch.exercise(self.film, PAN, findings(spans=[["pan", 7, 12]]))
        self.assertEqual(r["recent"]["checks"], [[6, 7, 20], [19, 20, 41]])
        self.assertEqual(r["recent"]["anchors"], list(range(20, 41)))
        self.assertEqual(r["recent"]["cross"], [20, 22])

    def test_aborted(self):
        self.assertRaises(media.IngestError, ch.exercise, self.film, CUTS, findings(), lambda: True)
