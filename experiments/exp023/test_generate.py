"""EXP-023A batch composition, constants and failure boundaries."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate as lab
from reference import plan


class Batch(unittest.TestCase):
    def test_frozen_inputs(self):
        p = lab.protocol()
        self.assertEqual((len(p["samples"]), len(p["controls"])), (15, 2))
        self.assertEqual(p["samples"]["vfr"]["pts"][6:10], [39000, 45000, 49000, 55000])
        self.assertEqual(p["samples"]["pan"]["dx"][5:7], [0, 2])
        self.assertNotIn("marks", p["samples"])
        self.assertEqual(p["samples"]["rot90"]["source"], "flash")
        self.assertEqual(p["samples"]["noise"]["source"], "play")
        self.assertEqual(len(lab.NAMES), len(set(lab.NAMES)))
        for name in lab.NAMES:
            self.assertEqual(lab.asset_name(name), name + ".mp4")
        for bad in ("../flash", "PLAY", False, 1, "marks.mp4"):
            with self.assertRaises(ValueError):
                lab.asset_name(bad)

    def test_windows_process_audit(self):
        import subprocess
        from collections import Counter
        counter = Counter()
        with patch.object(lab.sys, "addaudithook") as hooks:
            lab.count_launches(counter)
        audit = hooks.call_args.args[0]
        path = lab.APP / "core/media/ffmpeg.exe"
        cmd = subprocess.list2cmdline([path, "-version"])
        audit("subprocess.Popen", (None, cmd, path.parent, {}))
        audit("subprocess.Popen", (str(path), cmd, path.parent, {}))
        self.assertEqual(counter, {"ffmpeg.exe": 2})
        for wrong, command in ((None, cmd.replace("ffmpeg.exe", "ffmpeg.exe.other")),
                               (path.parent / "ffprobe.exe", cmd), (None, "ffmpeg.exe -version")):
            with self.assertRaises(ValueError):
                audit("subprocess.Popen", (wrong, command, path.parent, {}))

    def test_batch_counter(self):
        expected = {"ffmpeg.exe": 444, "ffprobe.exe": 85}
        lab.check_counts(expected)
        for bad in (dict(expected, other=0), {"ffmpeg.exe": 443, "ffprobe.exe": 85},
                    {"ffmpeg.exe": 444.0, "ffprobe.exe": 85}, {}):
            with self.assertRaises(ValueError):
                lab.check_counts(bad)

    def test_no_success_on_cancel(self):
        with patch.object(lab.capture, "record") as save:
            with self.assertRaises(lab.media.IngestError) as failure:
                lab.produce(None, None, None, None, None, lambda: True)
            self.assertEqual(failure.exception.hint, "cancelled")
            save.assert_not_called()

    def test_remux_and_clock_controls(self):
        hashes = [str(i) for i in range(24)]
        expected = {"flash": hashes, "marks": ["X"]*24}
        for name in ("rot90", "vfr", "marks90"):
            source = plan(name)["source"]
            lab.check_copy(name, list(expected[source]), expected)
            with self.assertRaises(ValueError):
                lab.check_copy(name, ["Y"] + expected[source][1:], expected)
