"""109B3b d08.1–5. Audio coordinates and output limits without running media tools."""
from dataclasses import fields, replace
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("src/core", "components")]
from rl_audio.window import Track, Window, plan
from rl_clip import sound
from rl_media import IngestError
from rl_sample import SampleSpan
from rl_timeline.index import FrameKey, Timeline


SOURCE, OUTPUT = "a" * 64, "b" * 64


def _span(tail=602):
    video = Timeline(SOURCE, 0, F(1, 60000),
                     [(9000, True, None), (30000, False, None), (608399, False, tail)])
    return SampleSpan(video, F())


def _plan(span, track):
    return plan(span.source, span.first, span.last, track, sample=span)


def _verify(window, samples):
    # Supply decoded rows and PCM in memory. Actual codecs and waveforms are
    # checked separately. No file handle or external process is involved here.
    output = None
    if samples is not None:
        track = window.track or Track(SOURCE, 1, 48000, 1, 0, samples)
        output = Track(OUTPUT, 1, track.rate, track.channels, 0, samples)

    def run(tool, args, handle, read, cancelled):
        if args is sound._ROWS:
            return [(i, 1024) for i in range(0, samples, 1024)]
        if args is sound._PCM:
            return bytes((samples + 1023) // 1024 * 1024 * output.channels * 2)
        raise AssertionError("unexpected media query")

    with patch.object(sound, "_probe", return_value=output):
        sound._verify(None, OUTPUT, window, lambda: False, run)


class AudioTests(unittest.TestCase):
    def denied(self, window, samples):
        with self.assertRaises(IngestError) as error:
            _verify(window, samples)
        self.assertEqual((error.exception.code, error.exception.hint), ("INVALID", "format"))

    def invalid_plan(self, window):
        # Both the encoder's preflight and the readback must reject a broken
        # plan before trusting it to decide whether to inspect an audio track.
        for check in (sound._verify_sample, lambda w: sound.verify(None, OUTPUT, w, lambda: False)):
            with self.subTest(check=check.__name__), patch.object(sound, "_probe", return_value=None) as probe:
                with self.assertRaises(IngestError) as error:
                    check(window)
                self.assertEqual((error.exception.code, error.exception.hint), ("INVALID", "format"))
                probe.assert_not_called()

    def test_absolute_edges_and_last_tick(self):
        for rate, start in ((44100, 6615), (48000, 7200)):
            track = Track(SOURCE, 1, rate, 2, 0, 11 * rate)
            for tail in (600, 601, 602):
                with self.subTest(rate=rate, tail=tail):
                    span = _span(tail)
                    audio = _plan(span, track)
                    self.assertIs(audio.sample, span)
                    count = 10 * rate - (1 if tail == 600 else 0)
                    self.assertEqual((audio.start, audio.stop), (start, start + count))
                    self.assertEqual((audio.skip, audio.offset, audio.count), (start, 0, count))
                    _verify(audio, count)
                    for wrong in (count - 1, count + 1, count + 1024):
                        self.denied(audio, wrong)

    def test_held_frame_and_tail(self):
        source = Timeline(SOURCE, 0, F(1, 60000), [
            (9000, True, None), (30100, False, None), (377777, False, None),
            (700100, True, None), (1280100, False, 200)])
        track = Track(SOURCE, 1, 44100, 1, 0, 22 * 44100)
        # Both absolute ends of the ten-second cut fall exactly on half samples.
        middle = _plan(SampleSpan(source, F(1)), track)
        self.assertEqual((middle.start, middle.stop, middle.count), (22124, 463124, 441000))
        _verify(middle, 441000)
        tail = _plan(SampleSpan(source, source.duration), track)
        self.assertEqual((tail.start, tail.stop, tail.count), (940874, 941021, 147))
        _verify(tail, 147)

    def test_round_each_endpoint_not_the_length(self):
        for rate in (44100, 48000):
            track = Track(SOURCE, 1, rate, 1, -100, 11 * rate)
            for start in (-2, 2):
                source = Timeline(SOURCE, 0, F(1, 4 * rate), [(start, True, 32 * rate + 2)])
                audio = _plan(SampleSpan(source, F()), track)
                first = 0 if start < 0 else 1
                self.assertEqual((audio.start, audio.stop, audio.count),
                                 (first, first + 8 * rate, 8 * rate))
                _verify(audio, 8 * rate)

    def test_intersection_and_unrepresentable_delay(self):
        span = _span()
        track = Track(SOURCE, 1, 48000, 1, 0, 7200 + 400001)
        early = _plan(span, track)
        self.assertEqual((early.skip, early.offset, early.count), (7200, 0, 400001))
        _verify(early, 400001)
        self.denied(early, 480000)
        late = _plan(span, replace(track, start=7201))
        self.assertEqual((late.skip, late.offset, late.count), (0, 1, track.samples))
        self.denied(late, track.samples)
        for value in (None, replace(track, samples=7200), replace(track, start=487200)):
            silent = _plan(span, value)
            self.assertEqual(silent.status, "absent" if value is None else "empty")
            _verify(silent, None)
            self.denied(silent, 1)

    def test_only_samples_extend_the_eight_second_limit(self):
        track = Track(SOURCE, 1, 48000, 1, 0, 11 * 48000)
        for ticks in (480000, 480001, 600000, 630000):
            video = Timeline(SOURCE, 0, F(1, 60000), [(0, True, ticks)])
            span = SampleSpan(video, F())
            ordinary = plan(video, span.first, span.last, track)
            self.assertIsNone(ordinary.sample)
            if ticks == 480000:
                _verify(ordinary, 384000)
            else:
                self.denied(ordinary, ordinary.count)
            audio = _plan(span, track)
            _verify(audio, min(480000, ordinary.count))

    def test_no_unchecked_endpoint_even_without_audio(self):
        span = _span()
        args = (span.source, span.first, span.last, None)
        for fn in (Window, plan):
            with self.assertRaises(TypeError):
                fn(*args, span)
            for value in (True, 10, span.end_pts, _span()):
                with self.assertRaises(ValueError):
                    fn(*args, sample=value)
        for first, last in ((span.source.key_at(1), span.last), (span.first, span.source.key_at(1))):
            with self.assertRaises(ValueError):
                plan(span.source, first, last, None, sample=span)
        for end in (608999, 609001):
            span = _span()
            silent = _plan(span, None)
            object.__setattr__(span, "end_pts", end)
            with self.assertRaises(ValueError):
                _plan(span, None)
            self.denied(silent, None)

    def test_count_rechecked_against_source(self):
        track = Track(SOURCE, 1, 48000, 2, 0, 7200 + 400001)
        for name, value in (("count", 400002), ("skip", 7201), ("start", 7201),
                            ("stop", 487199), ("status", "empty"), ("sample", 10),
                            ("count", 400001.0), ("offset", False),
                            ("track", replace(track, fingerprint="c" * 64))):
            audio = _plan(_span(), track)
            object.__setattr__(audio, name, value)
            with self.subTest(name=name, value=value):
                self.denied(audio, None if name == "status" else int(audio.count))

    def test_recheck_track_fields_and_constraints(self):
        class Text(str):
            pass

        span = _span()
        for name, value in (("fingerprint", Text(SOURCE)), ("stream", True), ("stream", 32),
                            ("rate", 48000.0), ("rate", 32000), ("channels", True), ("channels", 3),
                            ("start", 0.0), ("start", 2**63 - 528000),
                            ("samples", 528000.0), ("samples", 0), ("samples", 2**63)):
            audio = _plan(span, Track(SOURCE, 1, 48000, 1, 0, 528000))
            object.__setattr__(audio.track, name, value)
            with self.subTest(name=name, value=value, phase="plan"), self.assertRaises(ValueError):
                _plan(span, audio.track)
            with self.subTest(name=name, value=value, phase="verify"):
                self.invalid_plan(audio)
        with self.assertRaises(ValueError):
            _plan(span, object.__new__(Track))

    def test_trim_rechecks_output_track_before_comparing_values(self):
        audio = _plan(_span(), Track(SOURCE, 1, 48000, 1, 0, 7201))
        for field, value in (("stream", True), ("rate", 48000.0), ("channels", True),
                             ("start", False), ("samples", 1.0)):
            decoded = Track(OUTPUT, 1, 48000, 1, 0, 1)
            object.__setattr__(decoded, field, value)
            with self.subTest(field=field), self.assertRaises(ValueError):
                audio.trim(OUTPUT, 1, decoded, [(0, 1)], bytes(2))

    def test_trim_rechecks_the_complete_plan_without_a_clip_verifier(self):
        track = Track(SOURCE, 1, 48000, 1, 0, 7201)
        args = (OUTPUT, 1, Track(OUTPUT, 1, 48000, 1, 0, 1), [(0, 1)], bytes(2))
        span = _span()
        for sample in (None, span):
            audio = plan(span.source, span.first, span.last, track, sample=sample)
            self.assertEqual(audio.trim(*args), bytes(2))
            for field in fields(Window):
                broken = replace(audio)
                object.__delattr__(broken, field.name)
                with self.subTest(ordinary=sample is None, missing=field.name), self.assertRaises(ValueError):
                    broken.trim(*args)
            for name, value in (("count", 1.0), ("count", True), ("start", 7200.0),
                                ("stop", audio.stop - 1), ("skip", 7199), ("offset", False),
                                ("status", "empty"), ("first", object.__new__(FrameKey)),
                                ("last", span.first), ("track", replace(track, samples=7202))):
                broken = replace(audio)
                object.__setattr__(broken, name, value)
                with self.subTest(ordinary=sample is None, field=name, value=type(value).__name__):
                    with self.assertRaises(ValueError):
                        broken.trim(*args)
        audio = _plan(span, track)
        object.__setattr__(span, "end_pts", span.end_pts + 1)
        with self.subTest(field="sample end"), self.assertRaises(ValueError):
            audio.trim(*args)
        ordinary = plan(span.source, span.first, span.last, track)
        object.__setattr__(ordinary.last, "stream", False)
        with self.subTest(field="ordinary stream"), self.assertRaises(ValueError):
            ordinary.trim(*args)

    def test_incomplete_objects_rejected_before_probe(self):
        span = _span()
        self.invalid_plan(object.__new__(Window))
        for kind in (Window, Track):
            for field in fields(kind):
                audio = _plan(span, Track(SOURCE, 1, 48000, 1, 0, 528000))
                object.__delattr__(audio if kind is Window else audio.track, field.name)
                with self.subTest(kind=kind.__name__, field=field.name):
                    self.invalid_plan(audio)
        for name, value in (("track", object.__new__(Track)), ("sample", object.__new__(SampleSpan)),
                            ("sample", False), ("first", object.__new__(FrameKey)),
                            ("last", object.__new__(FrameKey))):
            audio = _plan(span, None)
            object.__setattr__(audio, name, value)
            with self.subTest(name=name):
                self.invalid_plan(audio)
                with self.assertRaises(ValueError):
                    plan(audio.source, audio.first, audio.last, audio.track, sample=audio.sample)

    def test_incomplete_tracks_are_format_errors_on_readback(self):
        span = _span()
        for sample in (None, span):
            for source in (True, False):
                track = Track(SOURCE, 1, 48000, 1, 0, 7201)
                audio = plan(span.source, span.first, span.last, track, sample=sample)
                decoded = Track(OUTPUT, 1, 48000, 1, 0, 1)
                object.__delattr__(track if source else decoded, "rate")
                with (self.subTest(ordinary=sample is None, source=source),
                      patch.object(sound, "_probe", return_value=decoded),
                      patch.object(sound.media, "_run") as run):
                    with self.assertRaises(IngestError) as error:
                        sound.verify(None, OUTPUT, audio, lambda: False)
                    self.assertEqual((error.exception.code, error.exception.hint), ("INVALID", "format"))
                    run.assert_not_called()

    def test_empty_intersection_still_has_exact_skip_and_offset(self):
        span = _span()
        for start, skip, offset in ((0, 7199, 0), (1, 7199, 0),
                                    (487200, 0, 480000), (487201, 0, 480000)):
            track = Track(SOURCE, 1, 48000, 1, start, 7199)
            audio = _plan(span, track)
            self.assertEqual((audio.skip, audio.offset, audio.count), (skip, offset, 0))
            _verify(audio, None)
            for name in ("skip", "offset"):
                for delta in (-1, 1):
                    changed = _plan(span, track)
                    object.__setattr__(changed, name, getattr(audio, name) + delta)
                    with self.subTest(start=start, name=name, delta=delta):
                        self.invalid_plan(changed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
