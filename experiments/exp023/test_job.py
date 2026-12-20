"""EXP-023A process accounting for the private job only."""
import os
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "tools")]
import job


class Accounting(unittest.TestCase):
    def test_role(self):
        folder = Path("C:/package")
        self.assertEqual(job.role(folder, folder / "ffmpeg.exe"), "ffmpeg.exe")
        self.assertEqual(job.role(folder, folder / "FFPROBE.EXE"), "ffprobe.exe")
        self.assertEqual(job.role(folder, Path(os.environ["SystemRoot"]) / "System32/conhost.exe"), "console")
        self.assertEqual(job.role(folder, folder / "conhost.exe"), "unknown")
        self.assertEqual(job.role(folder, folder.parent / "ffmpeg.exe"), "unknown")

    def test_missing_are_not_consoles(self):
        launches = {"ffmpeg.exe": 4, "ffprobe.exe": 2}
        seen = dict(launches, console=5, parent=1)
        self.assertEqual(job.account(launches, seen, 13)["unobserved"], 1)
        self.assertEqual(job.account(launches, seen, 12)["unobserved"], 0)
        for bad in (dict(seen, unknown=1), dict(seen, parent=2), dict(seen, console=7),
                    dict(seen, **{"ffmpeg.exe": 5}), dict(seen, console=False)):
            with self.assertRaises(ValueError):
                job.account(launches, bad, 15)
        for total in (11, 12.0, False):
            with self.assertRaises(ValueError):
                job.account(launches, seen, total)

    def test_notifications_are_hints(self):
        called = []
        seen = {}
        def identify(pid):
            called.append(pid)
            return (pid, 987), "console"

        job.collect([3, 7], 99, seen, identify)
        self.assertEqual(called, [3, 7])
        job.collect([3, 7], 7, seen, identify)
        self.assertEqual(called, [3, 7, 7, 3])
        self.assertEqual(len(seen), 2)
        job.collect([3], None, seen, lambda pid: ((pid, 1234), "console"))
        self.assertEqual(len(seen), 3)
