"""Self-contained tests for the second, sealed EXP-026 control set."""
from collections import Counter
import unittest
from unittest.mock import patch

import numpy as np

import holdout


class HoldoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(holdout.cases())

    def test_unique_keys_balanced_labels_and_swaps(self):
        self.assertEqual(len(self.rows), 32)
        self.assertEqual(len(set(key for key, *_ in self.rows)), 32)
        self.assertEqual(Counter(label for *_, label in self.rows),
                         Counter(appearance=8, lines=8, motion=8, cut=8))
        for key, a, b, label in self.rows:
            with self.subTest(key=key):
                self.assertIs(type(key), str)
                self.assertNotIn(label, key)
                for rgb in (a, b):
                    self.assertEqual(rgb.dtype, np.uint8)
                    self.assertEqual(rgb.shape, (180, 320, 3))
                    self.assertTrue(rgb.flags.c_contiguous)
                self.assertFalse(np.shares_memory(a, b))
                self.assertFalse(np.array_equal(a, b))
                swaps = sum(other == label and np.array_equal(a, y) and np.array_equal(b, x)
                            for _, x, y, other in self.rows)
                self.assertEqual(swaps, 1)

    def test_light_clipping_and_independent_paint_changes(self):
        by_class = {}
        for _, source, target, label in self.rows:
            if (target == 255).any() and not (source == 255).any():
                by_class.setdefault(label, []).append((source, target))
        self.assertEqual(set(by_class), {"appearance", "lines", "cut", "motion"})
        for label in ("appearance", "lines", "cut"):
            self.assertGreaterEqual(len(by_class[label]), 2)
        original = by_class["appearance"][0][0]
        bright = np.minimum(255, (original.astype(np.int32)*13+4)//8)
        self.assertTrue(any(np.array_equal(y, bright) for _, y in by_class["appearance"]))
        repaint = next(y for _, y in by_class["lines"] if np.array_equal(y[:40], bright[:40]))
        changed = np.any(bright != repaint, axis=2)
        self.assertGreater(changed.sum(), 500)
        self.assertFalse(changed[:45].any())
        self.assertFalse(changed[165:].any())
        self.assertTrue(any(np.any(y[:40] != bright[:40], axis=2).mean() > 0.5
                            for _, y in by_class["cut"]))

    def test_motion_changes_both_geometry_and_light(self):
        # Check the common crop without consulting the generator's transform helpers.
        samples = [(x, y) for _, x, y, label in self.rows if label == "motion"]
        for dx, dy, n, d, radius, axis in (
                (9, 4, 13, 8, 0, 1), (-17, 11, 5, 8, 0, 1),
                (4, -16, 5, 4, 2, 1), (-23, -7, 3, 4, 1, 0)):
            found = 0
            for x, y in samples:
                lit = np.minimum(255, (x.astype(np.int32)*n+d//2)//d)
                if radius:
                    lit = (sum(np.roll(lit, k, axis=axis) for k in range(-radius, radius+1))
                           + radius)//(2*radius+1)
                left, right = max(0, dx)+radius, min(320, 320+dx)-radius
                top, bottom = max(0, dy)+radius, min(180, 180+dy)-radius
                if np.array_equal(lit[top-dy:bottom-dy, left-dx:right-dx], y[top:bottom, left:right]):
                    found += 1
                    self.assertTrue(y.all())
                    self.assertEqual(y.mean() > x.mean(), n > d)
            self.assertEqual(found, 1)

    def test_each_pair_checked_and_corruption_rejected(self):
        with patch.object(holdout, "_verify", wraps=holdout._verify) as check:
            for n, _ in enumerate(holdout.cases(), 1):
                self.assertEqual(check.call_count, n)
        for key, a, b, label in self.rows:
            with self.subTest(key=key):
                wrong = a.copy()
                wrong[-1, -1, 2] ^= 1
                with self.assertRaises(ValueError):
                    holdout.verify(key, wrong, b, label)
                with self.assertRaises(ValueError):
                    holdout.verify(key, b, a, label)
                with self.assertRaises(ValueError):
                    holdout.verify(key, a, b, "cut" if label != "cut" else "motion")
        key, a, b, label = self.rows[0]
        for args in (("?", a, b, label), (key, a, b[:-1], label), (key, a.astype(int), b, label)):
            with self.assertRaises(ValueError):
                holdout.verify(*args)

    def test_repeated_batches_and_caller_mutation(self):
        for first, second in zip(self.rows, holdout.cases(), strict=True):
            key, a, b, label = second
            self.assertEqual((first[0], first[-1]), (key, label))
            self.assertTrue(np.array_equal(first[1], a))
            self.assertTrue(np.array_equal(first[2], b))
            a[:] = 0
            b[:] = 0
