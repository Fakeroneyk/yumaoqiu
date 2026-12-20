"""EXP-023A. Check the synthetic input in memory before encoding."""
from fractions import Fraction
from math import floor
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scene import render


CASES = ("play", "occlusion", "light", "cut", "flash", "pan", "lines",
         "zoom", "roll", "fade", "repeat", "side")


def picture(case, frame):
    raw = render(case, frame)
    if type(raw) is not bytes:
        raise TypeError("RGB24 bytes required")
    return np.frombuffer(raw, dtype=np.uint8).reshape(180, 320, 3)


class SceneTests(unittest.TestCase):
    def test_inputs(self):
        for case in (None, True, [], "play ", "unknown", "vfr", "noise", "rot90", "PLAY"):
            self.assertRaises(ValueError, render, case, 0)
        for frame in (None, False, True, -1, 24, 3.0, np.int64(1), "2"):
            self.assertRaises(ValueError, render, "play", frame)

    def test_repeatability_and_static_areas(self):
        for case in CASES:
            first = [render(case, i) for i in range(24)]
            self.assertTrue(all(type(data) is bytes and len(data) == 172800 for data in first))
            self.assertEqual(first[::-1], [render(case, i) for i in reversed(range(24))])
            self.assertEqual(len(set(first)), 1 if case == "repeat" else 24)
        base = picture("play", 0)
        for i in range(24):
            frame = picture("play", i)
            np.testing.assert_array_equal(frame[:35], base[:35])
            np.testing.assert_array_equal(frame[:, :40], base[:, :40])
            np.testing.assert_array_equal(picture("repeat", i), base)
        for x in (19, 77, 157, 221, 293):
            self.assertGreater(np.ptp(base[4:31, x-13:x+14, 1]), 70)
        # Track the two shirts before and after their crossing.
        last = picture("play", 23)
        self.assertFalse(np.array_equal(base[106, 102], base[116, 218]))
        np.testing.assert_array_equal(base[106, 102], last[106, 217])
        np.testing.assert_array_equal(base[116, 218], last[116, 103])

    def test_local_changes(self):
        for case, start, stop, x0, x1, y0, y1 in (
                ("occlusion", 8, 16, 84, 236, 54, 156),
                ("lines", 12, 24, 44, 277, 43, 161), ("side", 0, 24, 282, 320, 64, 156)):
            for i in range(24):
                mask = np.any(picture("play", i) != picture(case, i), axis=2)
                self.assertEqual(bool(mask.any()), start <= i < stop, (case, i))
                mask[y0:y1, x0:x1] = False
                self.assertFalse(mask.any(), (case, i))
        for i in range(24):
            play = picture("play", i).astype(int)
            expected = play if i < 12 else np.minimum((3*play + 1)//2, 255)
            np.testing.assert_array_equal(picture("light", i), expected)

    def test_pan_preserves_the_whole_overlap(self):
        offsets = [0]*6 + list(range(2, 22, 2)) + [22]*8
        for i, dx in enumerate(offsets):
            play = picture("play", i)
            moved = picture("pan", i)
            np.testing.assert_array_equal(moved[:, dx:], play[:, :320-dx])
            if dx:
                self.assertGreater(np.ptp(moved[:, :dx]), 60)
                self.assertFalse(np.array_equal(moved[:, :dx], play[:, -dx:]))

    def test_cut_flash_and_fade(self):
        for i in range(24):
            a = picture("play", i)
            cut = picture("cut", i)
            flash = picture("flash", i)
            fade = picture("fade", i)
            self.assertEqual(np.array_equal(a, cut), i < 12)
            self.assertEqual(np.array_equal(a, flash), i != 7)
            self.assertEqual(np.array_equal(a, fade), i < 6)
            if i >= 16:
                np.testing.assert_array_equal(fade, cut)
            if i == 7 or i >= 12:
                b = (flash if i == 7 else cut).astype(int)
                self.assertGreater((np.abs(a.astype(int) - b) > 16).mean(), 0.2)
                k = min(i-5, 11)
                np.testing.assert_array_equal(fade, ((11-k)*a.astype(int) + k*b + 5)//11)

    def test_projection_by_reference_points(self):
        half = Fraction(1, 2)
        for i in (5, 6, 7, 10, 11, 12, 15, 16, 23):
            play = picture("play", i).astype(int)
            for case in ("cut", "flash", "fade", "zoom", "roll"):
                image = picture(case, i)
                if case in ("zoom", "roll") and i < 12:
                    np.testing.assert_array_equal(image, play)
                    continue
                k = max(0, min(i-5, 11)) if case == "fade" else 11
                if (case == "cut" and i < 12) or (case == "flash" and i != 7):
                    k = 0
                for x, y in ((19, 10), (157, 20), (285, 49), (105, 43), (84, 81),
                             (160, 90), (125, 107), (184, 122), (43, 158), (266, 149)):
                    u, v = x-160, y-90
                    if case == "zoom":
                        a, b = Fraction(4*u, 5), Fraction(4*v, 5)
                    elif case == "roll":
                        a, b = Fraction(60*u+11*v, 61), Fraction(60*v-11*u, 61)
                    else:
                        a = Fraction(960*u+320*v+34560, 960+u)
                        b = Fraction(900*v-120*u-9600, 960+u)
                    sx, sy = 160 + floor(a+half), 90 + floor(b+half)
                    if 0 <= sx < 320 and 0 <= sy < 180:
                        expected = ((11-k)*play[y, x] + k*play[sy, sx] + 5)//11
                        np.testing.assert_array_equal(image[y, x], expected, err_msg=str((case, i, x, y)))
