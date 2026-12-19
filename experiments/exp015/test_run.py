"""EXP-015 reporting and negative controls. Media is exercised by run.py."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp015 import run as suite, worker


class Report(unittest.TestCase):
    def test_exact_threshold(self):
        for ms in (150, 750):
            target = suite.NS * ms
            values = list(range(1, 29)) + [target + 1, target]
            row = suite.timing(values, 30, ms)
            self.assertEqual(row["first_ns"], 1)
            self.assertEqual(row["max_ns"], target + 1)
            self.assertEqual(row["p95_ns"], target)
            self.assertEqual(row["median_ns"], 15.5)
            self.assertTrue(row["within_p95"])
            values[-1] += 1
            self.assertFalse(suite.timing(values, 30, ms)["within_p95"])
            self.assertEqual(values[:2], [1, 2])
        self.assertEqual(suite.timing([300, 200, 800], 3, 1)["median_ns"], 300)
        self.assertEqual(suite.timing(list(range(1, 21)), 20, 1)["p95_ns"], 19)

    def test_missing_samples(self):
        for bad in ([], None, [0], [True], [1.0], [-1], [600_000_000_001], [1, 2]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                suite.timing(bad, 1, 150)
        with self.assertRaises(ValueError):
            suite.timing([100] * 29, 30, 150)
        with self.assertRaises(ValueError):
            suite.timing([], 0, 150)

    def test_identity(self):
        self.assertEqual(len(set(suite.ORDER)), 30)
        self.assertTrue({0, 29, 30, 59, 60, 89, 90, 119} <= set(suite.ORDER))
        for n in suite.ORDER:
            original = worker.key(suite.SYNTHETIC, n + 60)
            preview = worker.key("f" * 64, n, False)
            self.assertEqual(original.pts * original.time_base - preview.pts * preview.time_base,
                             Fraction(1001, 1000))
            self.assertNotEqual(original, preview)

    @staticmethod
    def row():
        order = list(suite.ORDER)
        values = [i * 10 for i in range(1, 31)]
        refs = {str(i): f"{i:064x}" for i in order}
        rounds = [dict(ns=values.copy(), rgb=list(refs.values()), summary=suite.timing(values, 30, 150))
                  for _ in range(2)]
        return dict(size=[1280, 720], order=order, reference=refs, rounds=rounds,
                    index_ns=300, reference_ns=400)

    def test_reject_false_report(self):
        for mutate in (lambda row: row["rounds"].pop(),
                       lambda row: row["rounds"][0]["ns"].pop(),
                       lambda row: row["rounds"][1]["rgb"].reverse(),
                       lambda row: row["rounds"][1]["summary"].update(p95_ns=0),
                       lambda row: row["rounds"][1]["summary"].update(within_p95=1),
                       lambda row: row["reference"].update({"60": "a" * 64}),
                       lambda row: row["reference"].pop("119"),
                       lambda row: row["order"].reverse(),
                       lambda row: row["order"].append(0)):
            with self.subTest(line=mutate.__code__.co_firstlineno):
                row = self.row()
                mutate(row)
                with self.assertRaises(ValueError):
                    suite.validate_reads(row, suite.ORDER, (1280, 720), 150)
                suite.validate_reads(self.row(), suite.ORDER, (1280, 720), 150)

    def test_worker_status(self):
        good = dict(ok=True, exit=0, timed_out=False, forced=False, remaining=0, wall_ns=599_999_999_999)
        for invalid in (dict(wall_ns=600_000_000_000), dict(wall_ns=True), dict(wall_ns=0),
                        dict(exit=False), dict(timed_out=True), dict(remaining=1), dict(forced=True)):
            with self.assertRaises(ValueError):
                suite.verify_observation(good | invalid)
            suite.verify_observation(good)

    def test_closed_scope(self):
        for name in ("tmp", "tmp12345678.", "tmp1234567/", "tmp00/../..", ".."):
            with self.assertRaises(ValueError), suite.workspace(name):
                self.fail("unexpected workspace")

    def test_immutable_records(self):
        with suite.workspace() as folder:
            dest = folder / "test.json"
            record = {"record": "only one"}
            self.assertEqual(suite.publish(dest, record), suite.digest(dest))
            with self.assertRaises(FileExistsError):
                suite.publish(dest, {"unexpected": True})
            self.assertEqual(suite.load(dest), record)
            with suite.h.files._file(dest) as wrong:
                with self.assertRaisesRegex(ValueError, "source digest"):
                    suite.confirm(wrong, {"bytes": dest.stat().st_size, "sha256": suite.SYNTHETIC})


if __name__ == "__main__":
    if len(sys.argv) != 1 or not __debug__:
        raise ValueError("full tests required")
    unittest.main(verbosity=2)
