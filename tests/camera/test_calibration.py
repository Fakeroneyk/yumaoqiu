"""TEST-109B3e d11a. Whole-action eligibility and grounded point projection."""
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "components"))
from rl_camera.calibration import Binding, Calibration, project, refusals
from rl_camera.intervals import Evidence, Level, Risk
from rl_camera.plane import Plane
from test_intervals import ALL, FULL, key, plan, span, vote


ZERO, HALF, ONE = F(0), F(1, 2), F(1)
CORNERS = ((ZERO, ZERO), (ONE, ZERO), (ONE, ONE), (ZERO, ONE))
MATRIX = ((ONE, ZERO, ZERO), (ZERO, ONE, ZERO), (ZERO, ZERO, ONE))
POINT = (F(1, 3), F(1, 4))
PLANE = Plane(CORNERS, MATRIX, ((ZERO, HALF), (ONE, HALF)), ((POINT, POINT),), ZERO)
ACTIVE = Binding("cam-01", "court-01", "left", "baseline-a", 90, "map-01")
OLD = Calibration(ACTIVE, ALL, ALL, (key(1),), PLANE)


class CalibrationTests(unittest.TestCase):
    def test_a01_a02_time_and_coverage(self):
        self.assertEqual(refusals(plan(), ALL, OLD, ACTIVE), ())
        self.assertEqual(refusals(plan(), span(5, 6), None, ACTIVE), ("no-calibration",))
        chart = plan(vote(3))
        valid = replace(OLD, verified=span(0, 3), extent=span(0, 3))
        self.assertEqual(refusals(chart, span(2, 3), valid, ACTIVE), ())
        self.assertIn("outside", refusals(chart, span(3, 4), valid, ACTIVE))
        self.assertIn("boundary", refusals(chart, span(2, 4), valid, ACTIVE))
        self.assertIsNone(project(chart, key(3), valid, ACTIVE, "foot", POINT))

    def test_a03_a04_a05_gap_breaks_anchor_continuity(self):
        for chart in (plan(risks=(Risk(span(2, 4), "uncertain"),)),
                      plan(risks=(Risk(span(2, 3), "motion"), Risk(span(2, 5), "occlusion"))),
                      plan(base=replace(FULL, scans=(span(0, 2), span(3, 6)))),
                      plan(base=replace(FULL, stable=(span(0, 2), span(3, 6))))):
            later = replace(OLD, verified=chart.at(key(5)).span)
            self.assertIn("anchor", refusals(chart, span(5, 6), later, ACTIVE))
            self.assertTrue(refusals(chart, span(2, 3), OLD, ACTIVE))
            self.assertIn("boundary", refusals(chart, span(1, 6), OLD, ACTIVE))
            self.assertIsNone(project(chart, key(5), later, ACTIVE, "foot", POINT))
        for evidence in (Evidence(), Evidence((ALL,)), Evidence(stable=(ALL,))):
            self.assertTrue(refusals(plan(base=evidence), ALL, OLD, ACTIVE))

    def test_a07_a10_malformed_anchors_and_extents(self):
        chart = plan()
        wrong = replace(key(3), fingerprint="3" * 64)
        for bad in ((key(0), wrong), (key(0), None), (6,), (True,), [key(1)]):
            with self.assertRaises(ValueError):
                refusals(chart, ALL, replace(OLD, anchors=bad), ACTIVE)
        self.assertIn("anchor", refusals(chart, ALL, replace(OLD, anchors=()), ACTIVE))
        for bad in (replace(OLD, extent=replace(ALL, start=wrong)),
                    replace(OLD, verified=replace(ALL, stop=wrong))):
            with self.assertRaises(ValueError):
                refusals(chart, ALL, bad, ACTIVE)
        with self.assertRaises(ValueError):
            project(chart, wrong, OLD, ACTIVE, "foot", POINT)

    def test_a08_binding_and_revocation(self):
        chart = plan()
        for field, value in zip(("camera", "court", "target", "direction", "rotation", "revision"),
                                ("cam-02", "court-02", "right", "sideline-a", 180, "map-02")):
            stale = replace(ACTIVE, **{field: value})
            self.assertIn("binding", refusals(chart, ALL, OLD, stale))
            self.assertIsNone(project(chart, key(0), OLD, stale, "landing", POINT))
        self.assertIn("inactive", refusals(chart, ALL, OLD, None))
        for field, value in (("rotation", False), ("rotation", 45), ("direction", "unknown"),
                             ("target", ""), ("camera", 1), ("revision", " ")):
            invalid = replace(ACTIVE, **{field: value})
            with self.assertRaises(ValueError):
                refusals(chart, ALL, replace(OLD, binding=invalid), invalid)
        local = replace(OLD, extent=span(1, 4))
        self.assertIn("outside", refusals(chart, span(1, 5), local, ACTIVE))
        self.assertEqual(refusals(chart, span(1, 4), local, ACTIVE), ())
        self.assertIn("anchor", refusals(chart, span(2, 3), replace(OLD, extent=span(2, 4)), ACTIVE))

    def test_a08_geometry_and_point_semantics(self):
        chart = plan(vote(None, level=Level.MANUAL, reason="dismiss"))
        a, b, c, d = CORNERS
        for plane in (replace(PLANE, corners=(a, c, b, d)),
                      replace(PLANE, matrix=(MATRIX[0], MATRIX[0], MATRIX[2])),
                      replace(PLANE, holdout=((POINT, (HALF, HALF)),)),
                      replace(PLANE, net=()), None):
            invalid = replace(OLD, plane=plane)
            self.assertIn("geometry", refusals(chart, ALL, invalid, ACTIVE))
            self.assertIsNone(project(chart, key(3), invalid, ACTIVE, "foot", POINT))
        for kind in ("missing", "airborne", "high", "", None, True):
            self.assertIsNone(project(chart, key(3), OLD, ACTIVE, kind, POINT))
        for kind in ("foot", "landing"):
            self.assertEqual(project(chart, key(5), OLD, ACTIVE, kind, POINT), POINT)
            self.assertIsNone(project(chart, key(5), OLD, ACTIVE, kind, None))

    def test_a09_reverify_side_with_all_evidence(self):
        chart = plan(vote(3))
        pre, post = span(0, 3), span(3, 6)
        self.assertIn("recheck", refusals(chart, pre, OLD, ACTIVE))
        before = replace(OLD, verified=pre)
        later = replace(ACTIVE, camera="cam-02", revision="map-02")
        after = replace(OLD, verified=post, anchors=(key(4),), binding=later)
        self.assertEqual(refusals(chart, pre, before, ACTIVE), ())
        self.assertEqual(refusals(chart, post, after, later), ())
        self.assertIn("anchor", refusals(chart, post, replace(before, verified=post), ACTIVE))
        for item in (before, after):
            both = replace(item, anchors=(key(1), key(4)))
            self.assertIn("anchor", refusals(chart, item.verified, both, item.binding))
            for a in range(6):
                for b in range(a + 1, 7):
                    allowed = not refusals(chart, span(a, b), item, item.binding)
                    self.assertEqual(allowed, b <= 3 if item == before else a >= 3)

    def test_cannot_substitute_a_derived_chart(self):
        empty = plan(base=Evidence())
        valid = plan()
        with self.assertRaises((ValueError, TypeError)):
            replace(empty, sections=valid.sections)
        with self.assertRaises((ValueError, TypeError)):
            type(empty)(empty.video, empty.evidence, list(valid.sections), 0)
        self.assertTrue(refusals(replace(valid, evidence=Evidence()), ALL, OLD, ACTIVE))

    def test_a11_conflict_cannot_be_overridden_by_other_event(self):
        unresolved = plan(vote(2), vote(3), vote(None, "other", Level.MANUAL, "dismiss"))
        self.assertIn("conflict", refusals(unresolved, ALL, OLD, ACTIVE))
        self.assertIsNone(project(unresolved, key(0), OLD, ACTIVE, "foot", POINT))
