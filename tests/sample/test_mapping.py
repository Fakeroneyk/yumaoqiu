"""109B3b d08.1–3, d08.5. Exact sample correspondence without media I/O."""
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "components"))
from rl_preview.mapping import PreviewMap
from rl_sample import SampleSpan
from rl_timeline.index import Timeline


SOURCE, OUTPUT = "a" * 64, "b" * 64
TICK = F(1, 60000)
STATS = (b"0 0 9000 1/180000 1/60000\n"
         b"1 63000 30000 1/180000 1/60000\n"
         b"2 1798197 608399 1/180000 1/60000\n")


def source(pts=(9000, 30000, 608399), tail=602):
    return Timeline(SOURCE, 2, TICK, ((p, i == 0, tail) for i, p in enumerate(pts)))


def preview(pts=(0, 42000, 1198798), tail=1202, stream=0):
    return Timeline(OUTPUT, stream, TICK / 2, ((p, i == 0, tail) for i, p in enumerate(pts)))


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.source = source()
        self.span = SampleSpan(self.source, F(0))
        self.args = dict(source=self.source, preview=preview(), first=self.span.first,
                         last=self.span.last, preview_id=OUTPUT, stats=STATS)

    def test_short_exact_and_one_tick_over(self):
        for tail, expected in ((600, 599999), (601, 600000), (602, 600000)):
            with self.subTest(tail=tail):
                src = source(tail=tail)
                span = SampleSpan(src, F(0))
                clip = preview(tail=2 * (expected - 599399))
                mapping = PreviewMap(src, clip, src.key_at(0), src.key_at(2),
                                     OUTPUT, STATS, sample=span)
                self.assertEqual(len(mapping), 3)
                self.assertEqual(mapping.preview.duration, expected * TICK)
                for i, pts in enumerate((9000, 30000, 608399)):
                    key = src.key_at(i)
                    self.assertEqual(mapping.to_source(clip.key_at(i)), key)
                    self.assertEqual(mapping.to_preview(key), clip.key_at(i))
                    self.assertEqual(mapping.at((pts - 9000) * TICK).pts, pts)
                self.assertEqual(mapping.at(expected * TICK).pts, 608399)
                self.assertRaises(ValueError, mapping.at, expected * TICK + TICK / 2)

    def test_ordinary_window_still_needs_the_whole_frame(self):
        self.assertRaises(ValueError, PreviewMap, **self.args)
        self.assertRaises(ValueError, PreviewMap, **self.args, sample=None)
        full = PreviewMap(**(self.args | {"preview": preview(tail=1204)}))
        self.assertEqual(full.preview.duration, 600001 * TICK)
        self.assertRaises(TypeError, PreviewMap, *self.args.values(), self.span)

    def test_held_start_and_exclusive_stop(self):
        src = source((-3000, 9000, 30000, 608399, 609000, 1300000))
        span = SampleSpan(src, F(1, 2))
        args = self.args | {"source": src}
        mapping = PreviewMap(**args, sample=span)
        self.assertEqual(mapping.at(F(0)), src.key_at(1))
        self.assertEqual(mapping.at(F(10)), src.key_at(3))
        for index in (0, 4, 5):
            self.assertRaises(ValueError, mapping.to_preview, src.key_at(index))

    def test_single_frame_at_video_end(self):
        src = source()
        span = SampleSpan(src, src.duration)
        mapping = PreviewMap(src, preview((0,), 1204), src.key_at(2), src.key_at(2),
                             OUTPUT, b"0 0 608399 1/180000 1/60000\n", sample=span)
        self.assertEqual(len(mapping), 1)
        self.assertEqual(mapping.at(602 * TICK), src.key_at(2))

    def test_ten_seconds_inside_one_held_frame(self):
        src = source((-9000, 9000, 700000, 1500000))
        span = SampleSpan(src, F(4))
        key = src.key_at(1)
        args = (src, preview((0,), 1200000), key, key, OUTPUT, STATS.splitlines(keepends=True)[0])
        mapping = PreviewMap(*args, sample=span)
        self.assertEqual(mapping.at(F(10)), key)
        self.assertEqual(mapping.to_source(mapping.to_preview(key)), key)
        self.assertRaises(ValueError, mapping.to_preview, src.key_at(2))
        self.assertRaises(ValueError, PreviewMap, *args)

    def test_wrong_end_frame_count_clock_and_stream(self):
        for clip in (preview(tail=1200), preview(tail=1204), preview(tail=1201),
                     preview(tail=1203), preview((0, 1198798)), preview((0, 42000, 42001, 1198798)),
                     preview((0, 400000, 800000), 400000), preview(stream=1)):
            with self.subTest(frames=len(clip), duration=clip.duration, stream=clip.stream):
                with self.assertRaises(ValueError):
                    PreviewMap(**(self.args | {"preview": clip}), sample=self.span)

    def test_encoder_rows_still_checked_for_every_frame(self):
        for before, after in ((b"9000", b"9001"), (b"63000", b"63001"),
                              (b"608399", b"608400"), (b"1/180000", b"1/90000"),
                              (b"2 1798197", b"1 1798197"), (b"\n", b"")):
            with self.subTest(field=before), self.assertRaises(ValueError):
                PreviewMap(**(self.args | {"stats": STATS.replace(before, after)}), sample=self.span)

    def test_wrong_binding_or_forged_cut(self):
        class Unchecked(SampleSpan):
            def validate(self, *args):
                pass

        for bad in (False, object(), object.__new__(SampleSpan), Unchecked(self.source, F()),
                    SampleSpan(source(), F()), SampleSpan(self.source, F(1))):
            self.assertRaises(ValueError, PreviewMap, **self.args, sample=bad)
            # Invalid samples must fail even when ordinary full-frame mapping would pass.
            full = self.args | {"preview": preview(tail=1204)}
            self.assertRaises(ValueError, PreviewMap, **full, sample=bad)
        for change in (dict(source=source()), dict(first=self.source.key_at(1)),
                       dict(last=self.source.key_at(1)), dict(first=replace(self.span.first, stream=1)),
                       dict(last=replace(self.span.last, fingerprint=OUTPUT)), dict(preview_id=SOURCE)):
            self.assertRaises(ValueError, PreviewMap, **(self.args | change), sample=self.span)
        for delta in (-1, 1):
            span = SampleSpan(self.source, F())
            object.__setattr__(span, "stop", F(10) + delta * TICK)
            object.__setattr__(span, "end_pts", 609000 + delta)
            args = self.args | {"preview": preview(tail=1202 + 2 * delta)}
            self.assertRaises(ValueError, PreviewMap, **args, sample=span)

    def test_sample_frame_limit(self):
        src = source(range(1025), 1)
        self.assertRaises(ValueError, SampleSpan, src, F())
        span = SampleSpan(src, TICK)
        stats = b"".join(f"{i} {i} {i + 1} 1/60000 1/60000\n".encode() for i in range(1024))
        mapping = PreviewMap(src, preview(range(0, 2048, 2), 2), src.key_at(1), src.key_at(1024),
                             OUTPUT, stats, sample=span)
        self.assertEqual(len(mapping), 1024)
        self.assertEqual(mapping.at(1024 * TICK), src.key_at(1024))


if __name__ == "__main__":
    unittest.main(verbosity=2)
