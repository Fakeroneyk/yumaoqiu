"""The stereo quality change is limited to camera inspection samples."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("src/core", "components")]
from rl_audio.window import Track, plan
from rl_clip import preview
from rl_sample import SampleSpan
from rl_timeline.index import Timeline


class EncodingTests(unittest.TestCase):
    def arguments(self, rate, channels, inspect):
        fp = "e"*64
        timeline = Timeline(fp, 0, Fraction(1,60000), [(12000,True,None), (72000,False,30000)])
        span = SampleSpan(timeline, Fraction())
        track = Track(fp, 1, rate, channels, 0, 2*rate) if channels else None
        window = plan(timeline,span.first,span.last,track,sample=span if inspect else None)
        args = preview._arguments(window,span.end_pts,span.frames,(320,180))
        self.assertEqual(args[args.index("-fs")+1], str(64*1024**2))
        self.assertNotIn("-ar",args)
        if track:
            self.assertEqual(args[args.index("-af")+1],
                             f"atrim=start_sample={rate//5}:end_sample={17*rate//10},asetpts=PTS-STARTPTS")
            self.assertEqual(args.count("-b:a"), 1)
            return args[args.index("-b:a")+1]
        self.assertIn("-an",args)
        self.assertNotIn("-b:a",args)

    def test_inspection_stereo(self):
        for rate in (44100,48000):
            with self.subTest(rate=rate):
                self.assertEqual(self.arguments(rate,2,True),"480k")

    def test_existing_stereo_preview(self):
        for rate in (44100,48000):
            self.assertEqual(self.arguments(rate,2,False),"224k")

    def test_mono_and_silent(self):
        for inspect in (True,False):
            for rate in (44100,48000):
                self.assertEqual(self.arguments(rate,1,inspect),"128k")
                self.assertIsNone(self.arguments(rate,0,inspect))


if __name__ == "__main__":
    unittest.main(verbosity=2)
