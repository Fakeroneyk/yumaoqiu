"""Regressions reproduced by the first independent photometric controls."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "exp023b"))
import controls
import photometry as model
from test_photometry import court
import numpy as np


class Recovery(unittest.TestCase):
    def test_mixed_motion_and_saturation(self):
        counts = {}
        for k, x, y, label in controls.cases():
            if k.split("-")[0] not in ("saturation", "move_exposure", "move_saturation", "move_combo",
                                      "view_light", "lines"):
                continue
            r = model.compare(x, y)
            counts[label] = counts.get(label, 0) + 1
            with self.subTest(case=k):
                predicted = dict(motion="pan", appearance="unknown").get(label, label)
                self.assertEqual(r["kind"], predicted)
                self.assertTrue(r["refine"])
        self.assertEqual(counts, dict(motion=12, appearance=4, lines=4, cut=4))

    def test_saturation_with_new_markings(self):
        a = court()
        b = np.minimum(a.astype(float)*1.8, 255).astype(np.uint8)
        b[115:119, 8:299] = 255
        for x, y in ((a, b), (b, a)):
            r = model.compare(x, y)
            self.assertEqual(r["kind"], "lines", r)

    def test_parallel_support_and_true_improvement_required(self):
        a = court()
        b = np.roll(np.minimum(a.astype(float)*1.65, 255).astype(np.uint8), 9, 1)
        f = model.evidence(a, b)
        self.assertTrue(model.translation(f))
        for k in ("forward_fitted", "backward_fitted", "forward_support", "backward_support",
                  "aligned_fine", "aligned_coarse"):
            self.assertFalse(model.translation(f | {k: 0}), k)
        self.assertFalse(model.translation(f | {"reverse_error": 10000}))
        self.assertFalse(model.translation(f | {"fine_corr": f["aligned_fine"]}))
