"""Test the launch harness in isolation. Never run any executable in these unit tests."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[2]


def load():
    spec = importlib.util.spec_from_file_location("isolated_launch", PROJECT / "tests/launch/test_bundle.py")
    obj = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = obj
    with patch.object(sys, "argv", [spec.name]), patch.dict("os.environ", RL_TEST_DESKTOP="1"):
        spec.loader.exec_module(obj)
    return obj


launch = load()
CASES = {
    "test_01_reject_extra_before_start": [],
    "test_04_incomplete_distribution": ["RUNTIME", "CORE", "RESOURCE"],
    "test_06_extra_components_and_environment_overrides": ["OK", "RESOURCE"],
    "test_07_runtime_notices_and_asset_names": ["RESOURCE"] * 5,
}


def tiny(home):
    folder = home / "123456abcdef"
    files = {}
    for entry in ("RallyLens.exe", "core/RallyCore.exe", "WebView2Loader.dll", "Microsoft.Web.WebView2.Core.dll",
                  "Microsoft.Web.WebView2.WinForms.dll", "licenses/WebView2-NOTICE.txt"):
        path = folder / entry
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry.encode())
        files[entry] = hashlib.sha256(path.read_bytes()).hexdigest()
    (folder / "bundle.json").write_text(json.dumps(dict(build=folder.name, files=files)), encoding="utf8")
    return folder


class Reuse(unittest.TestCase):
    def setUp(self):
        area = PROJECT / ".local/maintenance"
        area.mkdir(parents=True, exist_ok=True)
        self.test = Path(self.enterContext(tempfile.TemporaryDirectory(dir=area)))
        self.source = tiny(self.test)
        self.meta = launch.verify_bundle(self.source)
        self.enterContext(patch.object(launch, "PROJECT", self.test))
        self.enterContext(patch.object(launch, "build_dir", return_value=self.source))
        self.guard = self.enterContext(patch.object(launch.subprocess, "run", side_effect=AssertionError))
        launch.Bundle.setUpClass()
        self.addCleanup(launch.Bundle.tearDownClass)

    def tearDown(self):
        self.guard.assert_not_called()
        launch.verify_bundle(self.source, self.meta)

    def attempt(self, name, inject=None):
        case = launch.Bundle(name)
        case.setUp()
        calls = []

        def boot(folder, expect):
            self.assertEqual(folder, case.copy)
            calls.append(expect)
            if inject is not None:
                inject(case, expect)

        with patch.object(case, "boot", boot):
            getattr(case, name)()
        self.assertEqual(calls, CASES[name])
        return case

    def test_forward_reverse_fresh_round(self):
        dirs = set()
        for names in (CASES, reversed(CASES)):
            launch.Bundle.setUpClass()
            cases = [self.attempt(k) for k in names]
            self.assertEqual(len({case.root for case in cases}), 4)
            copied = {case.copy for case in cases}
            self.assertEqual(len(copied), 1)
            path, = copied
            self.assertNotIn(path, dirs)
            self.assertNotEqual(path, self.source)
            launch.verify_bundle(path, self.meta)
            dirs.add(path)
        self.assertEqual(len(dirs), 2)

    def test_failed_mutation_stays_quarantined(self):
        opened = []

        def fail(case, expect):
            if expect == "RESOURCE":
                opened.append(case.copy)
                raise RuntimeError("failed check")

        with self.assertRaisesRegex(RuntimeError, "failed check"):
            self.attempt("test_06_extra_components_and_environment_overrides", fail)
        current = self.attempt("test_04_incomplete_distribution")
        self.assertNotEqual(current.copy, opened[0])
        self.assertEqual((opened[0] / "core/extra.dll").read_bytes(), b"unexpected")

    def test_bad_restore(self):
        altered = []

        def extra(case, expect):
            if expect == "OK":
                (case.copy / "unwanted").write_bytes(b"unexpected")
                altered.append(case.copy)

        with self.assertRaisesRegex(ValueError, "membership"):
            self.attempt("test_06_extra_components_and_environment_overrides", extra)
        another = self.attempt("test_01_reject_extra_before_start")
        self.assertNotEqual(another.copy, altered[0])
        self.assertTrue((altered[0] / "unwanted").is_file())

    def test_change_between_cases(self):
        first = self.attempt("test_01_reject_extra_before_start")
        self.assertTrue(first.copy.is_dir())
        (first.copy / "RallyLens.exe").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "digest"):
            self.attempt("test_07_runtime_notices_and_asset_names")
        another = self.attempt("test_01_reject_extra_before_start")
        self.assertNotEqual(first.copy, another.copy)
        self.assertEqual((first.copy / "RallyLens.exe").read_bytes(), b"changed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
