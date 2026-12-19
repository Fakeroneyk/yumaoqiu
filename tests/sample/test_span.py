"""109B3b. Check exact video coordinates independently of encoding or file I/O."""
from dataclasses import FrozenInstanceError
from fractions import Fraction as F
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "components"))
from rl_timeline.index import Timeline
from rl_sample import SampleSpan


def timeline(pts, tail, tb=F(1, 60000)):
    return Timeline("a" * 64, 1, tb, [(p, i % 17 == 0, tail) for i, p in enumerate(pts)])


class SpanTests(unittest.TestCase):
    def test_cut_inside_final_frame(self):
        for tail, end in ((600, 608999), (601, 609000), (602, 609000)):
            source = timeline([9000, 30000, 608399], tail)
            span = SampleSpan(source, F(0))
            self.assertEqual((span.start, span.stop), (F(0), F(end - 9000, 60000)))
            self.assertEqual((span.frames, span.first.pts, span.last.pts, span.end_pts), (3, 9000, 608399, end))
            self.assertEqual(span.duration, span.stop)
            span.validate(source, span.first, span.last)
            with self.assertRaises(FrozenInstanceError):
                span.stop = F(12)

    def test_held_and_exact_end(self):
        source = timeline([-3000, 27000, 36000, 626999, 627000, 1212000], 1800)
        span = SampleSpan(source, F(11, 20))
        self.assertEqual((span.start, span.stop), (F(1, 2), F(21, 2)))
        self.assertEqual((span.frames, span.first.pts, span.last.pts, span.end_pts), (3, 27000, 626999, 627000))
        last = SampleSpan(source, source.duration)
        self.assertEqual((last.first.pts, last.duration, last.frames), (1212000, F(3, 100), 1))
        self.assertEqual(last.stop, source.duration)
        self.assertEqual(SampleSpan(source, F(21, 2)).first.pts, 627000)

    def test_single_frame_is_never_duplicated(self):
        source = timeline([9000], 890000)
        span = SampleSpan(source, F(2))
        self.assertEqual((span.frames, span.duration, span.end_pts), (1, F(10), 609000))

    def test_counter_limits_and_types(self):
        for n in (1024, 1025):
            source = timeline(range(n), 1)
            if n == 1024:
                self.assertEqual(SampleSpan(source, F()).frames, 1024)
            else:
                with self.assertRaises(ValueError):
                    SampleSpan(source, F())
                self.assertEqual(SampleSpan(source, F(1, 60000)).frames, 1024)
        for pos in (-1, True, None, 0.0, F(-1, 60000), source.duration + F(1, 60000)):
            with self.assertRaises(ValueError):
                SampleSpan(source, pos)
        with self.assertRaises(ValueError):
            SampleSpan(None, F(0))
        with self.assertRaises(ValueError):
            SampleSpan(timeline([2**63 - 2], 2), F())
        with self.assertRaises(ValueError):
            SampleSpan(timeline([0], 400, F(1001, 30000)), F())

    def test_no_substitution(self):
        a, b = (timeline([0, 20, 30, 600100], 5) for _ in range(2))
        span = SampleSpan(a, F())
        for src, first, last in [(b, span.first, span.last), (a, a.key_at(1), span.last),
                                 (a, span.first, a.key_at(3)), (a, span.first, None)]:
            with self.assertRaises(ValueError):
                span.validate(src, first, last)
        with self.assertRaises(ValueError):
            object.__new__(SampleSpan).validate(a, span.first, span.last)
        object.__setattr__(span, "end_pts", span.end_pts - 1)
        with self.assertRaises(ValueError):
            span.validate(a, span.first, span.last)

    def test_linear_oracle(self):
        rng = random.Random(10903)
        for ticks in (1000, 30000, 60000, 90000):
            for _ in range(40):
                pts = [rng.randrange(-ticks, ticks)]
                for _ in range(rng.randrange(1, 80)):
                    pts.append(pts[-1] + rng.randrange(1, ticks * 2))
                tail = rng.randrange(1, ticks * 2)
                src = timeline(pts, tail, F(1, ticks))
                pos = F(rng.randrange(0, (pts[-1] + tail - pts[0]) * 3 + 1), ticks * 3)
                anchor = max(p for p in pts if F(p - pts[0], ticks) <= pos)
                stop = min(pts[-1] + tail, anchor + 10 * ticks)
                chosen = [p for p in pts if anchor <= p < stop]
                sample = SampleSpan(src, pos)
                self.assertEqual((sample.first.pts, sample.last.pts, sample.frames, sample.end_pts,
                                  sample.duration), (anchor, chosen[-1], len(chosen), stop, F(stop-anchor, ticks)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
