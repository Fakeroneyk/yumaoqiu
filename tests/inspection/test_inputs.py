"""Ensure the production build and test runner both pin the real frame clock."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("build-support", "tools")]
import assemble
import test_m0
from production_inputs import required_sample


class BuildInputs(unittest.TestCase):
    def test_clock_in_both_inventories(self):
        sources = assemble.source_snapshot()
        self.assertEqual(sources, test_m0.sources())
        for name in ("__init__.py", "index.py", "reader.py"):
            rel = "components/rl_timeline/" + name
            self.assertEqual(sources.get(rel), test_m0.sha(ROOT / rel))
        scripts = test_m0.scripts()
        for f in (ROOT / "tests/inspection").rglob("*"):
            if f.suffix in (".py", ".cs", ".cjs"):
                self.assertEqual(scripts.get(f.relative_to(ROOT).as_posix()), test_m0.sha(f))

    def test_changed_or_missing_clock_rejects_old_manifest(self):
        area = ROOT / ".local/109b3"
        area.mkdir(parents=True, exist_ok=True)
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=area)))
        self.enterContext(patch.object(assemble, "ROOT", root))
        self.enterContext(patch.object(assemble, "SRC", root / "src"))
        self.enterContext(patch.object(test_m0, "ROOT", root))
        for path in required_sample(root):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        clock = root / "components/rl_timeline/index.py"
        clock.write_bytes(b"first")
        compiled = assemble.source_snapshot()
        self.assertEqual(compiled, test_m0.sources())
        clock.write_bytes(b"other")
        self.assertNotEqual(compiled, test_m0.sources())
        self.assertEqual(assemble.source_snapshot(), test_m0.sources())
        clock.rename(root / "outside.py")
        for inventory in (assemble.source_snapshot, test_m0.sources):
            with self.subTest(module=inventory.__module__), self.assertRaises(ValueError):
                inventory()


if __name__ == "__main__":
    unittest.main(verbosity=2)
