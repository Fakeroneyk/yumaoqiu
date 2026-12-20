"""Tests with no access to either encoded collection or its annotations."""
import sys
from pathlib import Path
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "exp023b"))
import detector
import photometry as model


def court(seed=104):
    rng = np.random.default_rng(seed)
    # Features at several scales. Reserve headroom for exposure changes.
    a = rng.integers(30, 176, (36, 64, 3), dtype=np.uint8)
    a = a.repeat(5, 0).repeat(5, 1)
    for _ in range(42):
        y, x = rng.integers((145, 285))
        a[y:y+22, x:x+22] = rng.integers(10, 161, 3)
    return a


def bright(a, axis=1):
    x = np.minimum(a.astype(np.float32) * 1.6 + 4, 255)
    pad = [(0, 0)] * 3
    pad[axis] = (4, 4)
    z = np.lib.stride_tricks.sliding_window_view(np.pad(x, pad, "edge"), 9, axis)
    return z.mean(-1).round().astype(np.uint8)


class Compare(unittest.TestCase):
    def test_conflict_requires_review_in_both_directions(self):
        a = court()
        for axis in (0, 1):
            b = bright(a, axis)
            for x, y in ((a, b), (b, a), (np.rot90(a), np.rot90(b))):
                with self.subTest(axis=axis, shape=x.shape):
                    result = model.compare(x, y)
                    self.assertEqual(result["kind"], "unknown", result)
                    self.assertTrue(result["refine"])
                    self.assertEqual(result["confidence"], 0)
                    self.assertEqual(result["reason"], "photometric_conflict")
                    f = result["features"]
                    for k in ("forward_support", "backward_support", "fine_corr", "coarse_corr",
                              "forward_residual", "backward_residual"):
                        self.assertIs(type(f[k]), int)

    def test_different_geometry_never_dismissed_as_exposure(self):
        a = court()
        for b in (np.roll(a, 6, axis=1), np.roll(a, 3, axis=0), court(109)):
            for x, y in ((a, bright(b)), (bright(b, 0), a)):
                r = model.compare(x, y)
                self.assertNotIn(r["kind"], ("none",))
                self.assertNotEqual(r["reason"], "photometric_conflict", r)

    def test_shared_small_patch_cannot_establish_background(self):
        a, b = court(), court(122)
        b[60:113, 132:191] = a[60:113, 132:191]
        for x, y in ((a, b), (b, a)):
            self.assertEqual(model.compare(x, bright(y))["kind"], "cut")

    def test_low_signal_and_non_cut_proposals(self):
        a = court()
        flat = np.full_like(a, 33)
        for x, y in ((a, a), (flat, flat), (a, flat), (flat, a), (a, np.roll(a, 5, 1))):
            self.assertEqual(model.compare(x, y), detector.compare(x, y))
        self.assertEqual(model.compare(flat, flat)["kind"], "unknown")

    def test_no_single_veto(self):
        # Ablate each required family. A small residual alone is insufficient.
        a = court()
        r = model.compare(a, bright(a))
        f = r["features"]
        self.assertTrue(model.conflict(f))
        for k in ("forward_support", "backward_support", "forward_inliers", "backward_inliers",
                  "fine_corr", "coarse_corr", "forward_tiles", "backward_tiles"):
            self.assertFalse(model.conflict(f | {k: 0}), k)
        for k in ("forward_motion", "backward_motion", "forward_residual", "backward_residual"):
            limit = model.CONFIG["max_"+k.split("_")[-1]]
            self.assertTrue(model.conflict(f | {k: limit}), k)
            self.assertFalse(model.conflict(f | {k: limit+1}), k)

    def test_inputs_unmodified_and_invalid(self):
        a = court()
        a.setflags(write=False)
        model.compare(a, bright(a))
        self.assertTrue(np.array_equal(a, court()))
        for bad in (a.astype(float), a[:100], a[..., :2], None):
            with self.assertRaises((ValueError, TypeError)):
                model.compare(a, bad)
