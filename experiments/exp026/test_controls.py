"""EXP-026. Verify only the synthetic control generator, without a detector."""
from collections import Counter
import unittest
from unittest.mock import patch

import numpy as np

import controls


_APPEARANCE = ("exposure", "horizontal", "vertical", "saturation", "local", "combo")
_LABELS = {stem: "appearance" for stem in _APPEARANCE}
_LABELS.update({"move_" + stem: "motion" for stem in _APPEARANCE})
_LABELS.update(move="motion", view="cut", view_light="cut", lines="lines",
               occlusion="occlusion", textureless="textureless")


def _box(image, axis, width):
    padded = np.swapaxes(image, axis, 0).astype(np.int32)
    offsets = np.arange(len(padded))
    r = width // 2
    total = sum(padded[(offsets+k).clip(0, len(padded)-1)] for k in range(-r, r+1))
    return np.swapaxes(((total+r)//width).astype(np.uint8), axis, 0)


def _light(image):
    return np.minimum(255, (3*image.astype(np.int32)+1)//2).astype(np.uint8)


class ControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(controls.cases())
        cls.frames = {key: (a, b) for key, a, b, _ in cls.rows}

    def test_identity_labels_order_rotation_and_shape(self):
        self.assertEqual(len(self.rows), 72)
        self.assertEqual(len(self.frames), 72)
        self.assertEqual(Counter(t for _, _, _, t in self.rows),
                         Counter(appearance=24, motion=28, cut=8, lines=4, occlusion=4, textureless=4))
        for key, a, b, label in self.rows:
            with self.subTest(key=key):
                stem, direction, order = key.split("-")
                self.assertEqual(label, _LABELS[stem])
                self.assertIn(direction, ("native", "rot90"))
                self.assertIn(order, ("forward", "reverse"))
                x, y = self.frames[stem+"-native-forward"]
                if direction == "rot90":
                    x, y = x[::-1].transpose(1, 0, 2), y[::-1].transpose(1, 0, 2)
                if order == "reverse":
                    x, y = y, x
                for actual, expected in ((a, x), (b, y)):
                    self.assertEqual(actual.shape, (180, 320, 3) if direction == "native" else (320, 180, 3))
                    self.assertEqual(actual.dtype, np.uint8)
                    self.assertTrue(actual.flags.c_contiguous)
                    self.assertTrue(np.array_equal(actual, expected))
                self.assertFalse(np.array_equal(a, b))
                self.assertFalse(np.shares_memory(a, b))

    def test_geometry_and_foreground(self):
        a, moved = self.frames["move-native-forward"]
        self.assertTrue(np.array_equal(a[7:, :-19], moved[:-7, 19:]))
        self.assertTrue(moved[:, :19].all() and moved[-7:].all())
        for prefix, original in (("", a), ("move_", moved)):
            after = {name: self.frames[prefix+name+"-native-forward"][1] for name in _APPEARANCE}
            self.assertTrue(np.array_equal(after["exposure"], (original.astype(np.int32)*3+2)//4))
            self.assertTrue(np.array_equal(after["saturation"],
                                           np.minimum(255, (original.astype(np.int32)*7+2)//4)))
            self.assertTrue((after["saturation"] == 255).any())
            self.assertTrue(np.array_equal(after["horizontal"], _box(original, 1, 11)))
            self.assertTrue(np.array_equal(after["vertical"], _box(original, 0, 7)))
            self.assertTrue(np.array_equal(after["combo"], _box(_light(original), 1, 9)))
            different = np.any(after["local"] != original, axis=2)
            self.assertGreater(different.sum(), 200)
            self.assertLess(different.sum(), 2500)
        local = self.frames["local-native-forward"][1]
        local_move = self.frames["move_local-native-forward"][1]
        self.assertTrue(np.array_equal(local[7:, :-19], local_move[:-7, 19:]))

    def test_similar_courts_layout_only_occlusion_and_flat(self):
        a, b = self.frames["view-native-forward"]
        self.assertTrue(np.array_equal(self.frames["view_light-native-forward"][1], _light(b)))
        self.assertGreater(np.any(a[:35] != b[:35], axis=2).mean(), 0.5)
        self.assertFalse(np.array_equal(a[40:160], b[40:160]))
        lines = self.frames["lines-native-forward"][1]
        self.assertTrue(np.array_equal(a[:40], lines[:40]))
        self.assertTrue(np.array_equal(a[160:], lines[160:]))
        self.assertGreater(np.count_nonzero(np.any(lines != a, axis=2)), 500)
        mask = self.frames["occlusion-native-forward"][1]
        reference = a.copy()
        reference[28:132, 42:218] = (48, 54, 60)
        self.assertTrue(np.array_equal(mask, reference))
        for flat in self.frames["textureless-native-forward"]:
            self.assertTrue((flat == flat[0, 0]).all())

    def test_no_shared_state_and_repeatable_bytes(self):
        trial = controls.cases()
        key, a, b, _ = next(trial)
        a[:] = 0
        b[:] = 0
        for name, before, after, _ in trial:
            self.assertTrue(np.array_equal(before, self.frames[name][0]))
            self.assertTrue(np.array_equal(after, self.frames[name][1]))
        name, before, after, _ = next(controls.cases())
        self.assertEqual(key, name)
        self.assertTrue(np.array_equal(before, self.frames[key][0]))
        self.assertTrue(np.array_equal(after, self.frames[key][1]))

    def test_truth_rechecked_before_every_yield(self):
        with patch.object(controls, "_verify", wraps=controls._verify) as check:
            for i, _ in enumerate(controls.cases(), 1):
                self.assertEqual(check.call_count, i)
        for key, a, b, label in self.rows:
            with self.subTest(key=key):
                wrong = b.copy()
                wrong[0, 0, 0] ^= 1
                with self.assertRaises(ValueError):
                    controls.verify(key, a, wrong, label)
                with self.assertRaises(ValueError):
                    controls.verify(key, a, b, "motion" if label != "motion" else "appearance")
        key, a, b, label = self.rows[0]
        for args in (("invalid", a, b, label), (key, b, a, label), (key, a[:-1], b, label),
                     (key, a, b.astype(np.int16), label), (key, a, b, None)):
            with self.assertRaises(ValueError):
                controls.verify(*args)
