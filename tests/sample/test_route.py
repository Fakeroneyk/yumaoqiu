"""Check dispatch, limits and failure propagation before starting a media tool."""
from fractions import Fraction as F
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("src/core", "components")]
from rl_audio.window import plan
from rl_clip import preview
from rl_session.session import _Session, _operation
from rl_timeline.index import FrameKey, Timeline
from rl_preview.mapping import PreviewMap
from rl_sample import SampleSpan
from rl_media import IngestError


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.index = Timeline("a" * 64, 0, F(1, 60000),
                              [(9000, True, 30000), (39000, False, 600000), (639000, True, 1800)])
        self.source = SimpleNamespace(identity=(), stream=None, check=lambda: False,
                                      operation=_operation, checking=False, on_exit=lambda stack: None)
        self.session = _Session(self.source, None, SimpleNamespace(index=self.index), (320, 180), None)
        self.scratch = ROOT / ".local/109b3b"

    def test_preserve_old_window_limits(self):
        with patch.object(preview, "_render") as render:
            with self.assertRaises(IngestError), self.session.preview(self.index.key_at(0),
                                                                    self.index.key_at(1), self.scratch):
                self.fail("long ordinary window")
            render.assert_not_called()

    def test_sample_cuts_a_held_frame(self):
        marker = RuntimeError("consumer")
        with patch.object(preview, "_render", return_value=(None, None)) as render:
            with self.assertRaises(RuntimeError) as caught:
                with self.session.sample(F(1, 4), self.scratch):
                    self.assertEqual(render.call_count, 1)
                    args = render.call_args.args
                    self.assertEqual((args[5], args[6]), (609000, 2))
                    audio = args[4]
                    audio.sample.validate(self.index, audio.first, audio.last)
                    self.assertEqual(audio.sample.duration, F(10))
                    with self.assertRaises(IngestError), self.session.sample(F(), self.scratch):
                        self.fail("nested sample")
                    raise marker
            self.assertIs(caught.exception, marker)
            with self.session.sample(self.index.duration, self.scratch):
                self.assertEqual(render.call_args.args[5:7], (640800, 1))
            self.assertIsNone(self.session._window)
            self.assertIsNone(self.session._output)

    def test_bad_request_fails_before_encode(self):
        with patch.object(preview, "_render") as render:
            for position in (0, 1.0, True, None, F(-1), self.index.duration + F(1, 60000)):
                with self.subTest(position=position):
                    with self.assertRaises(IngestError), self.session.sample(position, self.scratch):
                        self.fail("invalid position")
            with self.assertRaises(IngestError), self.session.sample(F(), str(self.scratch)):
                self.fail("untrusted scratch")
            self.source.check = lambda: True
            with self.assertRaises(IngestError) as err, self.session.sample(F(), self.scratch):
                self.fail("cancelled")
            self.assertEqual(err.exception.hint, "cancelled")
            render.assert_not_called()

    def test_reject_incomplete_or_equal_but_wrongly_typed_inputs(self):
        output = Timeline("b" * 64, 0, F(1, 120000), [(0, True, 60000), (60000, False, 1140000)])
        stats = b"0 0 9000 1/60000 1/60000\n1 30000 39000 1/60000 1/60000\n"
        for field, value in [("pts", 9000.0), ("stream", False), ("key", None), ("span", None)]:
            span = SampleSpan(self.index, F())
            audio = plan(self.index, span.first, span.last, None, sample=span)
            if field == "key":
                object.__setattr__(audio, "first", object.__new__(FrameKey))
            elif field == "span":
                object.__setattr__(span, "last", object.__new__(FrameKey))
            else:
                object.__setattr__(audio.first, field, value)
            with self.subTest(field=field, check="span"), self.assertRaises(ValueError):
                span.validate(self.index, audio.first, audio.last)
            with self.subTest(field=field, check="mapping"), self.assertRaises(ValueError):
                PreviewMap(self.index, output, audio.first, audio.last, output.fingerprint, stats, sample=span)
            with self.subTest(field=field, check="args"), self.assertRaises(IngestError):
                preview._arguments(audio, span.end_pts, span.frames, (320, 180))
        with self.assertRaises(IngestError):
            preview._arguments(object.__new__(type(audio)), 609000, 2, (320, 180))

    def test_tampered_end_and_count_rejected(self):
        sample = SampleSpan(self.index, F(0))
        audio = plan(self.index, sample.first, sample.last, None, sample=sample)
        for end, frames in [(608999, 2), (609001, 2), (609000, 3), (609000, True)]:
            with self.subTest(end=end, frames=frames), self.assertRaises(IngestError):
                preview._arguments(audio, end, frames, (320, 180))
        args = preview._arguments(audio, 609000, 2, (320, 180))
        self.assertIn("trim=start_pts=9000:end_pts=609000", args[args.index("-vf") + 1])
        self.assertIn("eq(N,1),570000,", args[args.index("-bsf:v") + 1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
