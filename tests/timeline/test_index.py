"""TEST-017B t01-t03. No tools or media required."""
from dataclasses import replace
from fractions import Fraction
import unittest
from unittest.mock import patch

from rl_timeline.index import FrameKey, Timeline


FP = "abc01234" * 8
TB = Fraction(1, 60_000)
ZERO = Fraction(0)


class IndexTests(unittest.TestCase):
    def test_segment_boundary_and_display(self):
        for first in (0, 120_120, -14_000_000):
            with self.subTest(first=first):
                rows = ((first + d, d == 0, 1001)
                        for d in (0, 11_999_988, 12_000_000, 12_480_000))
                video = Timeline(FP, 0, TB, rows)
                a, b = video.key_at(1), video.key_at(2)
                self.assertEqual(video.elapsed(a), Fraction(999_999, 5000))
                self.assertEqual(video.elapsed(b), Fraction(200))
                self.assertEqual((video.segment(a), video.segment(b)), (24, 25))
                self.assertEqual((video.display_ms(a), video.display_ms(b)), (199_999, 200_000))
                self.assertEqual(video.window(Fraction(192), Fraction(200)), range(1, 2))
                self.assertEqual(video.window(Fraction(200), Fraction(208)), range(2, 3))
                self.assertEqual(video.seek(Fraction(200) - TB / 3)[1], a)
                self.assertEqual(video.seek(Fraction(200))[1], b)
                self.assertEqual(video.window(ZERO, video.duration), range(4))

    def test_invalid_metadata(self):
        rows = [(1, True, 1)]
        for fp in (None, 0, b"f" * 64, FP[:-1], FP + "a", FP.upper(), "z" * 64, FP + "\n"):
            with self.subTest(fp=fp):
                self.assertRaises(ValueError, Timeline, fp, 0, TB, rows)
                self.assertRaises(ValueError, FrameKey, fp, 0, 1, TB)
        for stream in (None, True, False, 0.0, "0", -1, 32):
            with self.subTest(stream=stream):
                self.assertRaises(ValueError, Timeline, FP, stream, TB, rows)
                self.assertRaises(ValueError, FrameKey, FP, stream, 1, TB)
        for tb in (None, True, 1, 1.0, "1/2", ZERO, -TB, Fraction(2**31), Fraction(1, 2**31)):
            with self.subTest(tb=tb):
                self.assertRaises(ValueError, Timeline, FP, 0, tb, rows)
                self.assertRaises(ValueError, FrameKey, FP, 0, 1, tb)

    def test_invalid_rows(self):
        for pts in (None, True, 0.0, "0", -(2**63), -(2**63) - 1, 2**63):
            with self.subTest(pts=pts):
                self.assertRaises(ValueError, Timeline, FP, 0, TB, [(pts, True, 1)])
                self.assertRaises(ValueError, FrameKey, FP, 0, pts, TB)
        good = (7, True, 1)
        for rows in (None, [], [None], [()], [(7, True)], [(7, True, 1, 2)],
                     [(7, False, 1)], [(7, 1, 1)], [good, (8, 0, 1)],
                     [good, good], [good, (6, True, 1)], [good, (8, False, None)]):
            with self.subTest(rows=rows):
                self.assertRaises(ValueError, Timeline, FP, 0, TB, rows)
        for duration in (False, True, 0, -1, 1.0, 2**63):
            with self.subTest(duration=duration):
                bad = (8, False, duration)
                self.assertRaises(ValueError, Timeline, FP, 0, TB, [good, bad])
                self.assertRaises(ValueError, Timeline, FP, 0, TB, [good, bad, (9, True, 1)])

    def test_limit_stops_at_first_excess_row(self):
        def rows():
            for pts in range(3):
                yield pts, True, 1
            self.fail("read past the row limit")

        with patch("rl_timeline.index._MAX_FRAMES", 2):
            self.assertEqual(len(Timeline(FP, 0, TB, [(0, True, 1), (1, True, 1)])), 2)
            self.assertRaises(ValueError, Timeline, FP, 0, TB, rows())

    def test_wrong_identity_and_bounds(self):
        video = Timeline(FP, 3, TB, [(10, True, None), (15, False, 1)])
        key = video.key_at(0)
        for other in (None, 0, (FP, 3, 10, TB), replace(key, fingerprint="0" * 64),
                      replace(key, stream=4), replace(key, time_base=TB * 2),
                      replace(key, pts=9), replace(key, pts=11), replace(key, pts=16)):
            with self.subTest(other=other):
                for fn in (video.ordinal, video.elapsed, video.display_ms, video.segment):
                    self.assertRaises(ValueError, fn, other)
        for ordinal in (False, True, None, 0.0, "1", -1, 2):
            self.assertRaises(ValueError, video.key_at, ordinal)
        for time in (False, 0, 0.0, "0", None, -TB, video.duration + TB / 99):
            with self.subTest(time=time):
                self.assertRaises(ValueError, video.seek, time)
                self.assertRaises(ValueError, video.window, time, video.duration)
                self.assertRaises(ValueError, video.window, ZERO, time)
        self.assertRaises(ValueError, video.window, 4 * TB, 3 * TB)

    def test_vfr_keys_and_sub_tick_windows(self):
        first = 2**61 + 7
        offsets = (0, 1, 4, 8, 9, 11, 1001, 2500)
        keys = (0, 2, 5, 7)
        rows = [[first + d, i in keys, None] for i, d in enumerate(offsets)]
        rows[-1][-1] = 13
        video = Timeline(FP, 31, TB, rows)
        rows[0][0] = 5
        self.assertEqual(len(video), len(offsets))
        self.assertEqual(video.duration, 2513 * TB)
        for i, d in enumerate(offsets):
            expected = FrameKey(FP, 31, first + d, TB)
            start = TB * d
            stop = TB * offsets[i + 1] if i + 1 < len(video) else video.duration
            anchor = video.key_at(max(k for k in keys if k <= i))
            self.assertEqual(video.key_at(i), expected)
            self.assertEqual(video.ordinal(expected), i)
            self.assertEqual(video.elapsed(expected), start)
            self.assertEqual(video.window(start, stop), range(i, i + 1))
            self.assertEqual(video.window(start + TB / 3, stop), range(0))
            self.assertEqual(video.seek(start), (anchor, expected))
            self.assertEqual(video.seek(stop - TB / 3), (anchor, expected))
        self.assertEqual(video.display_ms(video.key_at(4)), 0)
        self.assertNotEqual(video.key_at(0), video.key_at(4))
        self.assertEqual(video.seek(video.duration), (video.key_at(7), video.key_at(7)))

    def test_non_unit_base_against_linear_reference(self):
        tb = Fraction(1001, 30_000)
        offsets = (0, 1, 2, 5, 8, 11, 23)
        keys = (0, 3, 4)
        starts = [x * tb for x in offsets]
        rows = ((x - 7, i in keys, 2) for i, x in enumerate(offsets))
        video = Timeline(FP, 2, tb, rows)
        self.assertEqual(video.duration, 25 * tb)
        for tick in range(76):
            t = tick * tb / 3
            target = max(i for i, start in enumerate(starts) if start <= t)
            anchor = max(k for k in keys if k <= target)
            actual = video.seek(t)
            self.assertEqual(tuple(key.pts + 7 for key in actual),
                             (offsets[anchor], offsets[target]))
            stop = min(t + tb * 7 / 3, video.duration)
            self.assertEqual(list(video.window(t, stop)),
                             [i for i, start in enumerate(starts) if t <= start < stop])

    def test_single_frame_and_immutable_identity(self):
        for first in (-(2**63) + 1, 2**63 - 1):
            with self.subTest(first=first):
                video = Timeline(FP, 1, TB, [(first, True, 3)])
                key = FrameKey(FP, 1, first, TB)
                self.assertEqual(video.duration, 3 * TB)
                self.assertEqual(video.window(ZERO, ZERO), range(0))
                self.assertEqual(video.window(video.duration, video.duration), range(0))
                self.assertEqual(video.window(ZERO, video.duration), range(1))
                self.assertEqual(video.seek(ZERO), (key, key))
                self.assertEqual(video.seek(video.duration), (key, key))
                with self.assertRaises(AttributeError):
                    key.pts = 1
                with self.assertRaises(AttributeError):
                    video.duration = TB


if __name__ == "__main__":
    unittest.main()
