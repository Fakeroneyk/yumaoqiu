"""EXP-021 l06e. Reject later writers and out-of-job worker evidence."""
from contextlib import ExitStack
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp021 import run, verify


class Records(unittest.TestCase):
    def test_protect_prior_rounds(self):
        with ExitStack() as stack:
            batches = []
            for i in range(4):
                folder = stack.enter_context(run.suite.workspace())
                names = (("start", "sources") if not i else ("start", "samples", "observer", "worker"))
                records = {}
                for name in names:
                    file = name + ".json"
                    digest = run.suite.publish(folder / file, dict(test=True, turn=i))
                    records[file] = digest
                    run._hold(stack, folder, file, digest)
                batches.append((folder, records))
                for earlier, expected in batches:
                    for file in expected:
                        with self.assertRaises(PermissionError):
                            with (earlier / file).open("ab") as output:
                                output.write(b"x")
                    run._records(earlier, expected)
            with self.assertRaises(ValueError):
                run._hold(stack, folder, "worker.json", "0" * 64)
            run.suite.publish(folder / "extra.json", dict(test=True))
            with self.assertRaises(ValueError):
                run._records(folder, records)
        # After the series has returned even the final worker file must be free.
        with (folder / "worker.json").open("ab"):
            pass

    def test_observer_clock(self):
        digest = "2" * 64
        row = dict(start=digest, sessions=[dict(begin=110), dict(end=190)])
        self.assertEqual(200, verify.observed(row, digest, [100, 200], 100, 100))
        for pair in ([True, 200], [100, 200.0], [0, 200], [100, 1 << 63],
                     [100, 100], [111, 220], [80, 189], [], [1, 2, 3]):
            with self.assertRaises(ValueError):
                verify.observed(row, digest, pair, 80)
        for wall in (True, 100.0, 101, 0, -1):
            with self.assertRaises(ValueError):
                verify.observed(row, digest, [100, 200], wall)
        with self.assertRaises(ValueError):
            verify.observed(row, "9" * 64, [100, 200], 100)
        with self.assertRaises(ValueError):
            verify.observed(row, digest, [100, 200], 100, 101)
        # Translate a complete trial. The original intervals and wall duration
        # still look consistent when the parent observation is ignored.
        for first in (9, 10, 99, 121):
            moved = dict(start=digest, sessions=[dict(begin=first), dict(end=first + 80)])
            with self.assertRaises(ValueError):
                verify.observed(moved, digest, [100, 200], 100)


if __name__ == "__main__":
    unittest.main()
