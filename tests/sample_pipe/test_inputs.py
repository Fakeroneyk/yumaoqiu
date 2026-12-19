"""Keep the desktop, sample stack and protocol tests in the same build snapshot."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / s) for s in ("build-support", "tools")]
import assemble
import test_m0

MEDIA = ["rl_capture.py", "rl_sample.py"]
for name in ("rl_timeline", "rl_session", "rl_audio", "rl_clip", "rl_preview"):
    MEDIA.extend(f"{name}/{p.name}" for p in sorted((ROOT / "components" / name).glob("*.py")))


REQUIRED = ["components/" + f for f in MEDIA] + [
    "src/core/rl_sample_job.py", "src/desktop/SampleProtocol.cs",
    "src/desktop/SampleRange.cs", "src/desktop/SampleClient.cs",
    "src/desktop/SamplePlayback.cs", "src/desktop/SampleResource.cs", "src/desktop/SampleWeb.cs",
]


class BundleInputs(unittest.TestCase):
    def test_samples_in_build_and_test_inventory(self):
        actual = assemble.source_snapshot()
        self.assertEqual(actual, test_m0.sources())
        self.assertGreaterEqual(len(MEDIA), 16)
        for rel in REQUIRED:
            with self.subTest(source=rel):
                self.assertIn(rel, actual)
                self.assertEqual(actual[rel], test_m0.sha(ROOT / rel))

    def test_reject_every_altered_component(self):
        area = ROOT / ".local/121"
        area.mkdir(parents=True, exist_ok=True)
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=area)))
        self.enterContext(patch.object(assemble, "ROOT", root))
        self.enterContext(patch.object(assemble, "SRC", root / "src"))
        self.enterContext(patch.object(test_m0, "ROOT", root))
        for file in REQUIRED:
            path = root / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"one")
        before = assemble.source_snapshot()
        self.assertEqual(before, test_m0.sources())
        self.assertEqual(set(before), set(REQUIRED))
        for file in REQUIRED:
            with self.subTest(name=file):
                path = root / file
                path.write_bytes(b"two")
                self.assertNotEqual(before, test_m0.sources())
                self.assertEqual(assemble.source_snapshot(), test_m0.sources())
                other = path.rename(root / "outside")
                try:
                    for inventory in (assemble.source_snapshot, test_m0.sources):
                        with self.subTest(module=inventory.__module__), self.assertRaises(ValueError):
                            inventory()
                finally:
                    other.rename(path).write_bytes(b"one")
                self.assertEqual(before, test_m0.sources())

    def test_test_dependencies(self):
        scripts = test_m0.scripts()
        paths = [ROOT / "tests/sample/fixtures.py", ROOT / "tests/inspection/media_cases.py",
                 ROOT / "tests/imports/roundtrip.py"]
        paths.extend(p for p in Path(__file__).parent.glob("*") if p.suffix in (".py", ".cs"))
        paths.extend(f for f in (ROOT / "tests/sample_window").rglob("*") if f.suffix in (".py", ".cs", ".cjs"))
        for path in paths:
            rel = path.relative_to(ROOT).as_posix()
            with self.subTest(test=rel):
                self.assertEqual(scripts.get(rel), test_m0.sha(path))


if __name__ == "__main__":
    unittest.main(verbosity=2)
