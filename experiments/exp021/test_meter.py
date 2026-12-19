"""EXP-021. Synthetic call records only. No files, media or tool execution."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp021 import meter


_OPEN = (
    ("open", 1, 99), ("tools", 2, 20), ("ffprobe.exe", 3, 10), ("ffmpeg.exe", 11, 19),
    ("source_index", 21, 60), ("source_digest", 22, 26), ("source_select", 27, 34),
    ("source_parallel_frames", 35, 59), ("source_video", 61, 70), ("source_streams", 62, 69),
    ("fit", 71, 72), ("source_audio", 73, 90), ("source_info", 74, 80), ("source_packets", 81, 89),
)
_WINDOW = (
    ("window", 1, 99), ("render", 2, 98), ("encode", 3, 30), ("output_digest", 31, 33),
    ("output_index", 34, 53), ("output_digest", 35, 38), ("output_select", 39, 42),
    ("output_frames", 43, 52), ("output_video", 54, 61), ("output_streams", 55, 60),
    ("output_audio", 62, 81), ("output_info", 63, 67), ("output_packets", 68, 73),
    ("output_pcm", 74, 80), ("source_confirm", 82, 89), ("source_digest", 83, 88),
    ("output_confirm", 90, 97), ("output_digest", 91, 94),
)


def records():
    intervals, spans = [], []
    for start in (100, 200, 400, 600, 800):
        rows = _WINDOW if intervals else _OPEN
        intervals.append([start, start + 100])
        spans.extend([stage, start + a, start + b] for stage, a, b in rows)
    return spans, intervals


class Meter(unittest.TestCase):
    def test_costs(self):
        spans, intervals = records()
        costs = meter.verify(spans, intervals)
        self.assertEqual(costs["open"], dict(tools=18, source_digest=4, source_index=35,
                                             source_video=9, source_audio=17, other=17))
        expected = dict(encode=27, output_digest=8, output_index=16, output_video=7,
                        output_audio=19, source_digest=5, other=18)
        self.assertEqual(costs["windows"], [expected] * 4)
        self.assertEqual((spans, intervals), records())

    def test_exhaustive_shape_and_clocks(self):
        spans, intervals = records()
        for rows in (spans, intervals):
            for i, row in enumerate(rows):
                with self.subTest(row=i, name=row[0]):
                    rows.pop(i)
                    self.assertRaises(ValueError, meter.verify, spans, intervals)
                    rows.insert(i, row)
                    rows.insert(i, row)
                    self.assertRaises(ValueError, meter.verify, spans, intervals)
                    rows.pop(i)
                    for j in (-2, -1):
                        original = row[j]
                        for invalid in (True, float(original), row[-3 - j], -1, 2**63):
                            row[j] = invalid
                            self.assertRaises(ValueError, meter.verify, spans, intervals)
                        row[j] = original
        self.assertEqual((spans, intervals), records())

    def test_order_nesting_and_bounds(self):
        for index, field, bad in ((3, 1, 109), (5, 2, 159), (9, 2, 171), (14, 1, 199),
                                  (16, 1, 201), (17, 0, "source_digest"), (-1, 2, 898)):
            spans, intervals = records()
            spans[index][field] = bad
            self.assertRaises(ValueError, meter.verify, spans, intervals)
        spans, intervals = records()
        spans[0], spans[1] = spans[1], spans[0]
        self.assertRaises(ValueError, meter.verify, spans, intervals)
        spans, intervals = records()
        intervals[1][0] = 199
        self.assertRaises(ValueError, meter.verify, spans, intervals)
        intervals[1][0] = 200
        intervals[-1][1] = 600_000_000_100
        self.assertRaises(ValueError, meter.verify, spans, intervals)

    def test_hook_and_cleanup(self):
        source = object()
        opening = SimpleNamespace(f_code=meter.session.open_session.__wrapped__.__code__, f_locals={})
        digest = meter.session.ingest._digest.__code__
        with meter.trace(source) as spans:
            hook = sys.getprofile()
            with self.assertRaises(ValueError), meter.trace(source):
                self.fail("a nested profiler was installed")
            self.assertIs(sys.getprofile(), hook)
            # Replay call/yield and resume/return without entering a media session.
            for value in (object(), None):
                hook(opening, "call", None)
                for stream in (source, object()):
                    frame = SimpleNamespace(f_code=digest, f_locals=dict(stream=stream))
                    hook(frame, "call", None)
                    hook(frame, "return", None)
                hook(opening, "return", value)
        self.assertEqual([row[0] for row in spans], ["open", "source_digest", "output_digest"])
        self.assertIsNone(sys.getprofile())
        with self.assertRaisesRegex(OSError, "consumer"), meter.trace(source):
            raise OSError("consumer")
        self.assertIsNone(sys.getprofile())


if __name__ == "__main__":
    unittest.main()
