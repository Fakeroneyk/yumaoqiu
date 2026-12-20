"""Validate the offline CPU analysis dependency and its required notices."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"build-support"))
import toolchain


class Runtime(unittest.TestCase):
    def test_locked_wheel_and_licenses(self):
        wheel = toolchain.analysis_wheel()
        self.assertEqual(wheel.name, "numpy-2.3.5-cp312-cp312-win_amd64.whl")
        self.assertEqual(toolchain.digest(wheel),
                         "86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa")
        area = ROOT / ".local" / "229-kit"
        area.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=area) as temp, ZipFile(wheel) as z:
            target = Path(temp)
            toolchain.extract(target)
            packaged = {p.read_bytes() for p in (target/"licenses").glob("NumPy-*")}
            expected = {z.read(k) for k in z.namelist() if "license" in k.lower()}
            self.assertEqual(len(packaged), 4)
            self.assertTrue(packaged == expected)

    def test_no_missing_or_alternate_wheel(self):
        area = ROOT / ".local" / "229-kit"
        area.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=area) as temp:
            cache = Path(temp)
            with patch.object(toolchain, "ANALYSIS", cache):
                with self.assertRaises(SystemExit):
                    toolchain.analysis_wheel()
                (cache/"numpy-2.3.5-cp312-cp312-win_amd64.whl").write_bytes(b"not the locked package")
                with self.assertRaises(SystemExit):
                    toolchain.analysis_wheel()
                (cache/"extra.whl").touch()
                with self.assertRaises(SystemExit):
                    toolchain.analysis_wheel()
