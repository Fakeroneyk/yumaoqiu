"""EXP-008. Offline contract tests, independent of codecs and source material."""

import unittest
from fractions import Fraction as F

from timebase import Clip, ExcessiveSkew, Invalid, align, check_index, choose, intersect, pick_video


class Timing(unittest.TestCase):
    def setUp(self):
        self.a = Clip((F(0), F(1, 25), F(2, 25)), F(3, 25), F(1, 25))
        self.b = Clip((F(0), F(1, 50), F(1, 25)), F(3, 50), F(1, 50))

    def test_cover_never_selected(self):
        cover = dict(index=0, codec_type="video", disposition={"attached_pic": 1})
        stream = dict(index=5, codec_type="video", disposition={"attached_pic": 0})
        self.assertEqual(pick_video([cover, stream])["index"], 5)
        for streams in ([cover], [stream, dict(stream, index=1)], []):
            with self.assertRaises(Invalid):
                pick_video(streams)

    def test_monotone_exact_reversible(self):
        original = [F(2), F(3), F(7)]
        pairs = [(F(2), F(0)), (F(3), F(1)), (F(7), F(5))]
        decoded = [F(0), F(1), F(5)]
        self.assertEqual(check_index(original, pairs, decoded)[F(1)], F(3))
        for wrong in ([0, 1], [0, 1, 1], [0, 5, 1], [0, 1, F(5) + F(1, 60000)]):
            with self.assertRaises(Invalid):
                check_index(original, pairs, wrong)
        with self.assertRaises(Invalid):
            check_index(original, pairs[::-1], decoded)
        with self.assertRaises(Invalid):
            check_index([2, 3, 7], [(2, 0), (3, 1), (7, 2)], [0, 1, 2])

    def test_half_open_intersection_and_tie(self):
        self.assertEqual(intersect(self.a, self.b), (-F(1, 50), F(1, 25)))
        self.assertEqual(align(self.a, self.b, F(0)), (F(1, 25), F(1, 50)))
        with self.assertRaises(Invalid):
            align(self.a, self.b, F(1, 25))
        with self.assertRaises(Invalid):
            align(self.a, self.b, -F(1, 50)-F(1, 1000))
        self.assertEqual(choose((F(0), F(1, 25)), F(1, 50)), F(0))
        with self.assertRaises(Invalid):
            choose((F(0), F(1, 20)), F(21, 1000))

    def test_adjust_one_side_and_disjoint(self):
        self.assertEqual(intersect(self.a, self.b, F(1, 50)), (-F(1, 25), F(1, 50)))
        self.assertEqual(align(self.a, self.b, -F(1, 25), F(1, 50)), (F(0), F(0)))
        for adjustment in (F(2, 25), F(3, 25), -F(1, 10)):
            with self.assertRaises(Invalid):
                intersect(self.a, self.b, adjustment)

    def test_intersection_can_exclude_the_closest_frame(self):
        a = Clip((F(0), F(1, 30)), F(2, 30), F(1, 30))
        b = Clip((F(0), F(1, 25)), F(2, 25), F(1, 25))
        with self.assertRaises(ExcessiveSkew):
            align(a, b, -F(1, 30))
        self.assertEqual(align(a, b, F(0)), (F(1, 30), F(1, 25)))

    def test_invalid_input_or_no_real_frame(self):
        for pts, end, pivot in (((), 1, 0), ((0, 1), 1, 0), ((1, 0), 2, 0),
                                ((0, 0), 2, 0), ((0, 1), 2, 2), ((0, 1), 2, F(1, 2))):
            with self.assertRaises(Invalid):
                Clip(pts, end, pivot)
        with self.assertRaises(Invalid):
            align(self.a, self.b, -F(1, 50))
        with self.assertRaises(Invalid):
            align(self.a, self.b, F(1, 100))


if __name__ == "__main__":
    unittest.main()
