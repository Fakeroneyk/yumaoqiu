"""Positive builds and rejection tests for the generated 112B browser inputs."""
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).absolute().parent))
import fixtures as fx


class MediaTests(unittest.TestCase):
    def test_fixed_inputs(self):
        for name in ("", "../red-blue.mp4", "audio.webm", "unknown"):
            with self.assertRaises(ValueError):
                fx.arguments(name)
        for name, inputs, mux in (("audio.mp4", 1, "mp4"), ("red-blue.mp4", 2, "mp4"),
                                  ("green.webm", 1, "webm")):
            args = fx.arguments(name)
            self.assertEqual(args.count("-i"), inputs)
            for i, option in enumerate(args):
                if option == "-i":
                    self.assertEqual(args[i - 2:i], ["-f", "lavfi"])
            self.assertEqual(args[-5:], ["-f", mux, "-fd", "1", "fd:"])
        run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-W", "error",
                              fx.__file__, "unused"], capture_output=True, timeout=10)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(b"ValueError: no arguments", run.stderr)
        self.assertEqual(run.stdout, b"")

    def test_tool_configuration(self):
        with ExitStack() as stack, patch.dict(fx.media._SHA, {"ffprobe.exe": "0" * 64}):
            with self.assertRaisesRegex(ValueError, "media programs"):
                fx._config(stack)

    def test_reject_video_timing_and_shape(self):
        track = dict(index=0, codec_type="video", codec_name="vp9", width=180, height=320,
                     time_base="1/1000", start_pts=0, pix_fmt="yuv420p")
        frames = [dict(stream_index=0, pts=40 * i, duration=40, width=180, height=320)
                  for i in range(50)]
        good = dict(format=dict(duration="2.000000"), streams=[track], frames=frames)
        fx.verify_table("green.webm", good)
        for change in (lambda d: d["format"].update(duration="2.000001"),
                       lambda d: d["streams"].append(track),
                       lambda d: d["streams"][0].update(start_pts=False),
                       lambda d: d["streams"][0].update(time_base="1/25"),
                       lambda d: d["streams"][0].update(codec_name="vp8"),
                       lambda d: d["frames"][-1].update(width=320),
                       lambda d: d["frames"][1].update(pts=41),
                       lambda d: d["frames"][-1].update(duration=0),
                       lambda d: d["frames"][1].update(stream_index=1),
                       lambda d: d["frames"].pop()):
            bad = deepcopy(good)
            change(bad)
            with self.assertRaises(ValueError):
                fx.verify_table("green.webm", bad)

    def test_reject_shifted_and_padded_audio(self):
        track = dict(index=0, codec_type="audio", codec_name="aac", channels=1,
                     sample_rate="48000", time_base="1/48000", start_pts=0, duration_ts=48000)
        rows = [dict(stream_index=0, pts=i, duration=min(48000 - i, 1024), nb_samples=1024)
                for i in range(0, 48000, 1024)]
        good = dict(format=dict(duration="1.000000"), streams=[track], frames=rows)
        fx.verify_table("audio.mp4", good)
        for change in (lambda d: d["frames"][1].update(pts=0),
                       lambda d: d["frames"][-1].update(duration=1024),
                       lambda d: d["frames"].pop(),
                       lambda d: d["frames"].append(rows[-1]),
                       lambda d: d["streams"][0].update(channels=2)):
            bad = deepcopy(good)
            change(bad)
            with self.assertRaises(ValueError):
                fx.verify_table("audio.mp4", bad)

    def test_color_cut(self):
        red, green, blue = (bytes(rgb) * 64 for rgb in ((255, 0, 0), (0, 255, 0), (0, 0, 255)))
        good = red * 50 + blue * 50
        fx.verify_colors("red-blue.mp4", good)
        fx.verify_colors("green.webm", green * 50)
        for raw in (good[:-1], good + b"0", red * 51 + blue * 49, red * 49 + blue * 51,
                    good[:-3] + bytes((10, 32, 255))):
            with self.assertRaises(ValueError):
                fx.verify_colors("red-blue.mp4", raw)

    def test_fresh_exclusive_reproducible(self):
        first, second = fx.generate(), fx.generate()
        self.assertNotEqual(first, second)
        records = []
        for folder in (first, second):
            with ExitStack() as stack:
                for path in (*reversed(folder.parents), folder):
                    if path != Path(folder.anchor):
                        stack.enter_context(fx.files.pin(path))
                raw = fx.files.read(folder / "result.json", 65536)
                report = fx.decode(raw)
                self.assertIs(report["passed"], True)
                self.assertIs(report["synthetic"], True)
                self.assertEqual(report["task"], "112B")
                self.assertEqual(set(report["files"]), {"audio.mp4", "green.webm", "red-blue.mp4"})
                self.assertEqual({p.name for p in folder.iterdir()}, {*report["files"], "result.json"})
                for name, info in report["files"].items():
                    target = folder / name
                    with self.assertRaises(FileExistsError):
                        fx._new_file(stack, target)
                    data = fx.files.read(target, fx._LIMIT)
                    self.assertEqual((len(data), sha256(data).hexdigest()), (info["bytes"], info["sha256"]))
                records.append(raw)
        self.assertEqual(records[0], records[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
