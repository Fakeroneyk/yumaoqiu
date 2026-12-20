"""EXP-023A negative tests, no codec launched by this module."""
from contextlib import ExitStack
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(x) for x in (HERE, ROOT / "components", ROOT / "src/core", ROOT / "tools")]
import capture
from reference import markers, SIZE


class Capture(unittest.TestCase):
    def test_clock_and_encoding(self):
        for name in ("flash", "vfr", "noise", "marks"):
            args = capture.encoding(name)
            self.assertIn("pipe:0", args)
            self.assertEqual(args[-5:], ["-f", "mp4", "-fd", "1", "fd:"])
            self.assertEqual(args[args.index("-qp") + 1], "39" if name == "noise" else "10")
            self.assertEqual("-vf" in args, name == "vfr")
        for name in ("../flash", "rot90", "marks90", False):
            with self.assertRaises(ValueError):
                capture.encoding(name)

    def test_incomplete_or_bad_frames(self):
        data = (markers(),) * 24
        self.assertEqual(capture.pack(data), data[0] * 24)
        for bad in (data[:-1], data + data[:1], data[:-1] + (b"",), data[:-1] + (bytearray(SIZE),)):
            with self.assertRaises(ValueError):
                capture.pack(bad)

    def test_identity_and_sizes(self):
        meta = dict(rotation="90", frames=24, width=320, height=180, stream=0,
                    durationMs=2000, codec="h264")
        capture.check_details("rot90", meta)
        for k, v in (("rotation", "0"), ("rotation", "unknown"), ("durationMs", 2001),
                     ("durationMs", 2000.0), ("stream", False), ("frames", 23), ("extra", None)):
            with self.assertRaises(ValueError):
                capture.check_details("rot90", dict(meta, **{k: v}))
        with self.assertRaises(ValueError):
            capture.check_details("flash", meta)

    def test_tracks(self):
        good = dict(index=0, codec_type="video", codec_name="h264", has_b_frames=0, pix_fmt="yuv420p")
        capture.check_tracks([good])
        for bad in ([good, dict(index=1, codec_type="audio")], [dict(good, has_b_frames=2)],
                    [dict(good, index=False)], [dict(good, pix_fmt="yuv444p")], []):
            with self.assertRaises(ValueError):
                capture.check_tracks(bad)

    def test_immutable_new_record(self):
        with ExitStack() as stack:
            root = capture.workspace(stack)
            payload = {"value": [None, 1]}
            digest = capture.record(stack, root, "plan.json", payload)
            path = root / "plan.json"
            self.assertEqual(capture.digest(path.read_bytes()), digest)
            with self.assertRaises(OSError):
                capture.record(stack, root, "plan.json", {"invalid": 2})
            self.assertEqual(capture.digest(path.read_bytes()), digest)
            for bad in ("../out.json", "valid:stream", "video.mp4"):
                with self.assertRaises(ValueError):
                    capture.record(stack, root, bad, payload)
            with self.assertRaises(ValueError):
                capture.record(stack, root, "metrics.json", {"n": float("nan")})

    def test_remux_source_bytes(self):
        self.assertEqual(capture.source_name("rot90"), "flash")
        self.assertEqual(capture.source_name("marks90"), "marks")
        with self.assertRaises(ValueError):
            capture.source_name("cut")
