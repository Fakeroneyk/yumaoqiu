"""Exact source clocks, inclusive spans and strict pairing boundaries."""
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "components"))
from rl_compare.alignment import Alignment, NoOverlap, Pair, SkewError, Span
from rl_timeline.index import FrameKey, Timeline


def clock(name, ticks, *, unit=1000, tail=10, stream=0, sync=(0,)):
    return Timeline(name * 64, stream, F(1, unit),
                    [(t, i in sync, tail if i == len(ticks) - 1 else None)
                     for i, t in enumerate(ticks)])


def span(index, anchor=0, first=0, last=None):
    return Span(index, index.key_at(first), index.key_at(len(index) - 1 if last is None else last),
                index.key_at(anchor))


class TestAlignment(unittest.TestCase):
    def test_same_recording_two_submillisecond_spans(self):
        # The UI displays the same millisecond, while all keys are distinct.
        idx = clock("a", range(-61, -49), unit=60000, tail=3, stream=4)
        left, right = span(idx, 1, 0, 2), span(idx, 7, 6, 8)
        view = Alignment(left, right)
        self.assertEqual((view.lower, view.upper), (F(-1, 60000), F(2, 60000)))
        self.assertEqual((view.left_range, view.right_range), (range(3), range(6, 9)))
        for i in view.left_range:
            pair = view.match(idx.key_at(i))
            self.assertEqual(pair, Pair(idx.key_at(i), idx.key_at(i + 6), F(i - 1, 60000), F(0)))
            self.assertEqual(idx.display_ms(pair.left), idx.display_ms(pair.right))
        with self.assertRaises(ValueError):
            view.match(idx.key_at(3))

    def test_nonzero_origin_mixed_clocks_and_final_duration(self):
        # Even very large absolute source PTS must not round away small differences.
        start = 2 ** 60 + 1
        a = clock("a", [start, start + 1001, start + 3003], unit=60000, tail=4004)
        b = clock("b", [-9999, -6996, -990], unit=180000, tail=12012, stream=31)
        view = Alignment(span(a, 1), span(b, 1))
        self.assertEqual((view.lower, view.upper), (F(-1001, 60000), F(6006, 60000)))
        self.assertEqual(view.match(a.key_at(1)).relative, 0)
        self.assertEqual([view.match(a.key_at(i)).skew for i in range(3)], [0] * 3)
        single = Alignment(span(a, 2, 2), span(b, 2, 2))
        self.assertEqual((single.lower, single.upper), (0, F(4004, 60000)))
        self.assertEqual(single.match(a.key_at(2)).right, b.key_at(2))

    def test_reuse_equal_distances_and_signed_limit(self):
        a = clock("a", [0, 1, 1200, 1201, 3600, 3601, 3602], unit=60000, tail=2000)
        b = clock("b", [0, 2400, 4802], unit=60000, tail=2000)
        view = Alignment(span(a), span(b))
        self.assertEqual([b.ordinal(view.match(a.key_at(i)).right) for i in (0, 1, 2, 3, 4, 6)],
                         [0, 0, 0, 1, 1, 2])
        self.assertEqual(view.match(a.key_at(2)).skew, F(-1, 50))
        self.assertEqual(view.match(a.key_at(6)).skew, F(1, 50))
        for tick, sign in ((4802, -1), (4803, 1)):
            other = clock("b", [0, 2400, tick], unit=60000)
            frame = 5 if sign < 0 else 6
            with self.assertRaises(SkewError) as denied:
                Alignment(span(a), span(other)).match(a.key_at(frame))
            self.assertEqual(denied.exception.skew, F(sign * 1201, 60000))
            self.assertEqual(denied.exception.relative, F(3601 if sign < 0 else 3602, 60000))
            self.assertFalse(hasattr(denied.exception, "right"))

    def test_empty_touching_and_unpopulated_intervals(self):
        a, b = span(clock("a", [1])), span(clock("b", [1000]))
        for ms in (-11, -10, -9, 9, 10, 11):
            with self.subTest(ms=ms), self.assertRaises(NoOverlap):
                Alignment(a, b, F(ms, 1000))
        view = Alignment(a, b)
        self.assertEqual(view.match(a.anchor), Pair(a.anchor, b.anchor, F(0), F(0)))

    def test_ineligible_neighbors_and_exclusive_end(self):
        a = clock("a", [0, 8, 19, 28, 39], tail=1)
        b = clock("b", [0, 11, 35, 42])
        view = Alignment(span(a), span(b), F(2, 1000))
        self.assertEqual(view.right_range, range(1, 3))
        self.assertEqual(view.match(a.key_at(0)).right, b.key_at(1))
        self.assertEqual(view.match(a.key_at(4)).right, b.key_at(2))
        self.assertEqual(view.upper, F(40, 1000))
        self.assertEqual(view.right.pivot, 0)
        with self.assertRaises(ValueError):
            Alignment(view.right, view.left, F(-2, 1000)).match(b.key_at(3))

    def test_identity_and_bad_arguments(self):
        index = clock("a", [10, 20, 30])
        valid = span(index)
        view = Alignment(valid, valid)
        k = index.key_at(1)
        for bad in (None, False, F(1), replace(k, fingerprint="b" * 64),
                    replace(k, time_base=F(1, 90000)), replace(k, stream=1), replace(k, pts=21)):
            with self.subTest(key=bad):
                with self.assertRaises(ValueError):
                    view.match(bad)
                for field in ("first", "last", "anchor"):
                    with self.assertRaises(ValueError):
                        replace(valid, **{field: bad})
        for i, j, a in ((1, 2, 0), (0, 1, 2), (2, 1, 1)):
            with self.assertRaises(ValueError):
                span(index, a, i, j)
        for bad in (None, 1, 0.0, False, "0"):
            with self.assertRaises(ValueError):
                Alignment(valid, valid, bad)
        for sides in ((None, valid), (valid, k)):
            with self.assertRaises(ValueError):
                Alignment(*sides)
        with self.assertRaises(ValueError):
            Span(None, k, k, k)
        self.assertIs(type(view.match(k).right), FrameKey)

    def test_separate_indices_must_agree_for_same_source_and_track(self):
        a = span(clock("a", [0, 10, 20]), 1, 1, 1)
        copy = span(clock("a", [0, 10, 20]), 1, 1, 1)
        self.assertEqual(Alignment(a, copy).match(a.anchor).skew, 0)
        for changes in (dict(ticks=[1, 10, 20]), dict(sync=(0, 2)), dict(unit=90000),
                        dict(tail=9), dict(ticks=[0, 10, 20, 30])):
            values = dict(ticks=[0, 10, 20]) | changes
            with self.subTest(change=changes), self.assertRaises(ValueError):
                Alignment(a, span(clock("a", **values), 1, 1, 1))
        b = span(clock("a", [123, 125], stream=1))
        self.assertEqual(Alignment(a, b).match(a.anchor).right.stream, 1)

    def test_immutable_inputs_and_outputs(self):
        a = span(clock("a", [0, 10]))
        b = span(clock("b", [20, 30]))
        view = Alignment(a, b)
        pair = view.match(a.first)
        for obj, field in ((view, "offset"), (view, "right_range"), (a, "anchor"), (pair, "skew")):
            with self.assertRaises(FrozenInstanceError):
                setattr(obj, field, None)
        self.assertEqual(Alignment(a, b, F(1, 100)).match(a.first).right, b.last)
        self.assertEqual(view.match(a.first), pair)
        self.assertEqual(b.anchor, b.first)

    def test_rate_pair_reference_and_micro_adjustment(self):
        a = clock("a", [2002 * n for n in range(120)], unit=60000, tail=2002)
        b = clock("b", [1200 * n for n in range(200) if n % 5 != 2], unit=60000, tail=1200)
        left, right = span(a, 38), span(b, 72)
        for ms, stop, begin, count, maximum, probes in (
                (0, 104, 22, 103, F(29, 1875), [(1, 22), (52, 90), (103, 158)]),
                (20, 104, 22, 104, F(53, 6000), [(0, 22), (52, 91), (103, 159)]),
                (-20, 105, 21, 105, F(437, 30000), [(0, 21), (52, 90), (104, 159)])):
            view = Alignment(left, right, F(ms, 1000))
            self.assertEqual(view.lower, F(-19019, 15000))
            self.assertEqual(view.upper, F(11, 5) - F(ms, 1000))
            self.assertEqual((view.left_range, view.right_range), (range(stop), range(begin, 160)))
            good, denied, errors = [], [], []
            for i in view.left_range:
                try:
                    pair = view.match(a.key_at(i))
                except SkewError as exc:
                    denied.append((i, exc.skew))
                else:
                    good.append((i, b.ordinal(pair.right)))
                    errors.append(abs(pair.skew))
            self.assertEqual(denied, [] if ms else [(0, F(419, 15000))])
            self.assertEqual(len(good), count)
            self.assertEqual(max(errors), maximum)
            self.assertEqual([good[0], good[len(good) // 2], good[-1]], probes)
        with self.assertRaises(NoOverlap):
            Alignment(left, right, F(10))


if __name__ == "__main__":
    unittest.main(verbosity=2)
