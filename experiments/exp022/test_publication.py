"""EXP-022. Inject a change at the final configuration check, without invoking a tool."""
from contextlib import nullcontext, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp022 import discover, series


class Publication(unittest.TestCase):
    def simulate(self, drift):
        # Isolate the series header and commit boundary from the fixture loop.
        self.records = {}
        mock = Path("tmpabcdefgh")
        before = {"task": "unchanged"}

        def write(path, obj):
            self.assertNotIn(path.name, self.records)
            self.records[path.name] = obj
            return "hash"

        with (patch.object(series, "CASES", ()), patch.object(series, "config", return_value=before),
              patch.object(discover, "config", side_effect=[before, {"task": "drift"} if drift else before]),
              patch.object(discover, "REFERENCE", mock), patch.object(Path, "glob", return_value=[]),
              patch.object(Path, "iterdir", return_value=[mock / "start.json"]),
              patch.object(series.suite, "workspace", return_value=nullcontext(mock)),
              patch.object(series.suite, "digest", return_value="hash"),
              patch.object(series.h.files, "pin", side_effect=lambda p: nullcontext()),
              patch.object(series.h.files, "_file", side_effect=lambda p: nullcontext()),
              patch.object(series.suite, "publish", side_effect=write), redirect_stdout(StringIO())):
            series.measure({})

    def test_last_check(self):
        with self.assertRaisesRegex(ValueError, "changed configuration"):
            self.simulate(True)
        self.assertNotIn("result.json", self.records)
        self.assertIs(self.records["failure.json"]["passed"], False)

    def test_valid(self):
        self.simulate(False)
        self.assertEqual(list(self.records), ["start.json", "result.json"])
        self.assertIs(self.records["result.json"]["passed"], True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
