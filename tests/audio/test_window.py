"""TEST-017F f01-f04. Run in isolated mode from the repository root."""
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "components"))
from rl_audio.window import Track, plan
from rl_timeline.index import Timeline


SRC, OUT = "0a" * 32, "c" * 64
AUDIO = Track(SRC, 2, 48000, 2, 0, 150000)
VIDEO = Timeline(SRC, 0, Fraction(1, 60000),
                 [(-3, True, None), (60000, False, 1), (62750, False, None),
                  (180120, True, 601)])


def select(track=AUDIO, first=1, last=2, video=VIDEO):
    return plan(video, video.key_at(first), video.key_at(last), track)


class Intervals(unittest.TestCase):
    def test_vfr_and_real_last_duration(self):
        middle = select()
        self.assertEqual((middle.start, middle.stop, middle.count), (48000, 144096, 96096))
        self.assertEqual((middle.skip, middle.offset), (48000, 0))
        self.assertEqual((middle.first, middle.last), (VIDEO.key_at(1), VIDEO.key_at(2)))
        tail = select(replace(AUDIO, rate=44100), 1, 3)
        self.assertEqual((tail.start, tail.stop, tail.count), (44100, 132830, 88730))
        with self.assertRaises(FrozenInstanceError):
            tail.count = 1

    def test_ties_including_before_zero(self):
        source = Timeline(SRC, 0, Fraction(1, 96000),
                          [(i, True, 2) for i in (-5, -3, -1, 1, 3)])
        for i in range(5):
            window = select(replace(AUDIO, start=-4), i, i, source)
            self.assertEqual((window.start, window.stop, window.count), (i - 2, i - 1, 1))

    def test_subsample_and_large_absolute_pts(self):
        x = 2**60
        source = Timeline(SRC, 0, Fraction(1, 192000),
                          [(x, True, 1), (x+1, False, 1), (x+2, False, 4)])
        audio = replace(AUDIO, start=x // 4)
        child = [select(audio, i, i, source) for i in range(3)]
        self.assertEqual([w.count for w in child], [0, 1, 1])
        self.assertEqual(child[0].status, "empty")
        self.assertEqual(child[2].stop, x // 4 + 2)

    def test_adjacent_slices_with_partial_intersections(self):
        for rate in (44100, 48000):
            for start in (-5000, 0, 47998, 48001, 50200, 145000):
                for samples in (1, 1999, 72123, 190000):
                    audio = replace(AUDIO, start=start, samples=samples, rate=rate)
                    spans = [select(audio, i, i) for i in range(len(VIDEO))]
                    self.assertEqual(sum(w.count for w in spans), select(audio, 0, 3).count)
                    for left, right in zip(spans, spans[1:]):
                        self.assertEqual(left.stop, right.start)
                        self.assertEqual(left.skip + left.count, right.skip)
                    for span in spans:
                        expected = range(max(span.start, start), min(span.stop, start + samples))
                        self.assertEqual(span.count, len(expected))
                        self.assertEqual(span.status, "present" if expected else "empty")
                        if expected:
                            self.assertEqual(span.start + span.offset, expected.start)
                            self.assertEqual(start + span.skip, expected.start)
                        self.assertLessEqual(span.offset + span.count, span.stop - span.start)

    def test_late_start_and_early_end(self):
        window = select(replace(AUDIO, start=48096, samples=86016))
        self.assertEqual((window.skip, window.offset, window.count), (0, 96, 86016))
        self.assertEqual(window.stop - window.start - window.offset - window.count, 9984)

    def test_no_sound(self):
        missing = select(None)
        self.assertEqual(missing.status, "absent")
        self.assertEqual((missing.start, missing.stop, missing.skip, missing.offset, missing.count),
                         (None,) * 5)
        before = select(replace(AUDIO, samples=48000))
        after = select(replace(AUDIO, start=144096))
        self.assertEqual((before.skip, before.offset, before.count), (48000, 0, 0))
        self.assertEqual((after.skip, after.offset, after.count), (0, 96096, 0))
        for window in (missing, before, after):
            with self.assertRaises(ValueError):
                window.trim(OUT, 0, AUDIO, [], b"")

    def test_strict_source(self):
        first, last = VIDEO.key_at(1), VIDEO.key_at(2)
        for key in (None, 1, replace(first, pts=9), replace(first, fingerprint=OUT),
                    replace(first, stream=1), replace(first, time_base=Fraction(1, 500))):
            with self.assertRaises(ValueError):
                plan(VIDEO, key, last, None)
            with self.assertRaises(ValueError):
                plan(VIDEO, first, key, AUDIO)
        for track in (0, False, (), replace(AUDIO, fingerprint=OUT), replace(AUDIO, stream=0)):
            with self.assertRaises(ValueError):
                select(track)
        with self.assertRaises(ValueError):
            plan(None, first, last, AUDIO)
        with self.assertRaises(ValueError):
            plan(VIDEO, last, first, None)

    def test_track_and_limits(self):
        for name, values in {
                "fingerprint": [None, "0"*63, "G"*64, SRC.upper(), SRC+"\\n"],
                "stream": [-1, 32, True, 0.0],
                "rate": [0, True, "48000", 48000.0, 32000],
                "channels": [0, 3, True, 1.0],
                "start": [False, 1.0, -(2**63), 2**63 - AUDIO.samples],
                "samples": [False, 1.0, 0, -1, 2**63]}.items():
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    replace(AUDIO, **{name: value})
        for first, duration in ((2**62, 1), (0, 2**62), (-(2**62), 1)):
            video = Timeline(SRC, 0, Fraction(1), [(first, True, duration)])
            with self.assertRaises(ValueError):
                select(AUDIO, 0, 0, video)
        video = Timeline(SRC, 0, Fraction(1, 48000),
                         [(-2**62, True, None), (2**62, True, 2)])
        with self.assertRaises(ValueError):
            select(AUDIO, 0, 1, video)


class Trim(unittest.TestCase):
    def setUp(self):
        self.window = select(replace(AUDIO, start=48000, samples=1025))
        self.decoded = Track(OUT, 0, 48000, 2, 0, 1025)
        self.frames = [(0, 1024), (1024, 1024)]
        self.pcm = bytes(range(256)) * 32

    def test_prefix_keeps_both_channels(self):
        for channels in (1, 2):
            width = channels * 2
            for n in (1, 150, 1024, 1025, 2048):
                window = select(replace(AUDIO, channels=channels, samples=n, start=48003))
                decoded = replace(self.decoded, channels=channels, samples=n)
                for length in {n, ((n+1023) // 1024) * 1024}:
                    frames = ((i, min(1024, length - i)) for i in range(0, length, 1024))
                    data = window.trim(OUT, 0, decoded, frames, self.pcm[:length*width])
                    self.assertEqual(data, self.pcm[:n*width])

    def test_output_mismatch(self):
        wrong = [replace(self.decoded, **{name: value}) for name, value in (
            ("channels", 1), ("samples", 1024), ("samples", 1026), ("start", -1),
            ("rate", 44100), ("stream", 1), ("fingerprint", SRC))]
        for track in wrong + [None, 1]:
            with self.assertRaises(ValueError):
                self.window.trim(OUT, 0, track, self.frames, self.pcm)
        for key, stream in ((OUT, False), (OUT, 0.0), (OUT, 1), (OUT.upper(), 0), (SRC, 0)):
            with self.assertRaises(ValueError):
                self.window.trim(key, stream, self.decoded, self.frames, self.pcm)
        with self.assertRaises(ValueError):
            self.window.trim(SRC, 0, replace(self.decoded, fingerprint=SRC), self.frames, self.pcm)

    def test_discontinuity_and_wrong_units(self):
        for frames in (None, 0, [], [(0, 1024)], [(0, 2048)], [(0, 1024, 0)],
                       [(False, 1024), (1024, 1024)], [(0, 1024.0), (1024, 1024)],
                       [(0, 1024), (1023, 1024)], [(0, 1024), (1025, 1024)],
                       [(-1, 1024), (1023, 1024)], self.frames + [(2048, 1)],
                       self.frames + [(2048, 0)], [None], [(0, True)], [(0, -1)]):
            with self.assertRaises(ValueError):
                self.window.trim(OUT, 0, self.decoded, frames, self.pcm)

    def test_padding_cannot_hide_a_whole_frame(self):
        for count, frames in ((1, [(0, 1), (1, 1)]), (1, [(0, 1), (1, 1023)]),
                              (1025, [(0, 1024), (1024, 2), (1026, 1)])):
            window = select(replace(AUDIO, samples=count, start=48000))
            decoded = replace(self.decoded, samples=count)
            length = sum(size for _, size in frames)
            pcm = self.pcm[:length * 4]
            with self.subTest(count=count, total=length), self.assertRaises(ValueError):
                window.trim(OUT, 0, decoded, frames, pcm)
            valid = [(i, min(1024, length - i)) for i in range(0, length, 1024)]
            self.assertEqual(window.trim(OUT, 0, decoded, valid, pcm), pcm[:count * 4])

    def test_pcm_length_and_maximum_padding(self):
        for data in (None, memoryview(self.pcm), bytearray(self.pcm), b"", self.pcm[:-1],
                     self.pcm[:-4], self.pcm[:4096], self.pcm + b"\\0"*4):
            with self.assertRaises(ValueError):
                self.window.trim(OUT, 0, self.decoded, self.frames, data)
        with self.assertRaises(ValueError):
            self.window.trim(OUT, 0, self.decoded, self.frames[:1], self.pcm[:4096])
        with self.assertRaises(ValueError):
            self.window.trim(OUT, 0, self.decoded, self.frames + [(2048, 1)],
                             self.pcm + b"\\0"*4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
