"""Negative checks for the repeatable test entry. No source media required."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check


class Configuration(unittest.TestCase):
    def test_bad_build_name_fails_before_access(self):
        with patch.object(check, "verify_bundle") as verify:
            for name in ("", "ABCDEF012345", "../00ffab1234", "0123456789ab\nx", "0" * 13):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    check.checked_bundle(name)
        verify.assert_not_called()

    def test_wrong_tool_manifest_rejected(self):
        with patch.object(check, "verify_bundle", return_value={"files": {}}):
            with self.assertRaises(ValueError):
                check.checked_bundle("0" * 12)

    def test_actual_tool_pair(self):
        current = check.current()
        self.assertEqual(check.checked_bundle(current).name, current)

    def test_wrong_evidence_rejected(self):
        from copy import deepcopy
        report = check.baseline()
        self.assertTrue(check.matches(report))
        for field in ("checked", "rgb_sha256", "source", "frames"):
            changed = deepcopy(report)
            changed["long"][field] = None
            self.assertFalse(check.matches(changed))
        wrong = deepcopy(report)
        wrong["long"]["frames"] = float(report["long"]["frames"])
        self.assertFalse(check.matches(wrong))
        wrong = deepcopy(report)
        wrong["long"]["checked"][0] = False
        self.assertFalse(check.matches(wrong))
        report.pop("hevc")
        self.assertFalse(check.matches(report))


if __name__ == "__main__":
    unittest.main(verbosity=2)
