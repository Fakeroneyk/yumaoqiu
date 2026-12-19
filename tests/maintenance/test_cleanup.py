"""Fresh, isolated test trees only. Never point a test at a project test run."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import cleanup_test_copies as cleanup


class Copies(unittest.TestCase):
    def setUp(self):
        home = ROOT / ".local" / "maintenance"
        home.mkdir(exist_ok=True)
        self.assertFalse(home.is_symlink() or home.is_junction())
        self.root = Path(tempfile.mkdtemp(prefix="check-", dir=home))
        self.enterContext(patch.object(cleanup, "LOCAL", self.root))
        self.run_dir = self.root / "launch" / "首次 启动-test0001"
        self.diag = self.run_dir / "temp" / "RallyLens-Diagnostic" / "status.json"
        self.diag.parent.mkdir(parents=True)
        self.diag.write_text('{"code":"OK","recordings":0}', encoding="ascii")
        self.media = self.run_dir / "client" / "core" / "media"
        self.media.mkdir(parents=True)
        (self.run_dir / "client" / "PrivacyWindow.exe").write_bytes(b"test")
        self.other = self.run_dir / "keep.txt"
        self.other.write_bytes(b"keep")
        self.log = self.enterContext((self.root / "operations.jsonl").open("x", encoding="utf8"))

    def fixture(self, real=False):
        if not real:
            self.enterContext(patch.object(cleanup, "PINS",
                                          {k: (4, hashlib.sha256(b"test").hexdigest()) for k in cleanup.PINS}))
        for k in cleanup.PINS:
            if real:
                shutil.copyfile(cleanup.SOURCE / k, self.media / k)
            else:
                (self.media / k).write_bytes(b"test")

    def item(self):
        with cleanup.candidate("launch", self.run_dir.name) as (kind, stamp, path):
            self.assertEqual(path, self.media)
            return kind, stamp, self.run_dir.name, "launch", path

    def refused(self, item=None):
        with self.assertRaises((cleanup.Skip, cleanup.fs.UnsafePath, OSError)):
            cleanup.retire(item or self.item(), self.log)
        self.assertEqual(self.log.tell(), 0)
        self.assertEqual(self.other.read_bytes(), b"keep")
        self.assertTrue((self.media / "ffmpeg.exe").is_file())

    def test_real_pair(self):
        self.fixture(real=True)
        self.assertEqual(list(cleanup.inventory()), [])
        item = self.item()
        cleanup.retire(item, None)
        self.assertEqual(set(os.listdir(self.media)), cleanup.PINS.keys())
        self.assertEqual(self.log.tell(), 0)
        cleanup.retire(item, self.log)
        self.assertEqual(os.listdir(self.media), [])
        self.assertEqual(self.other.read_bytes(), b"keep")
        lines = [json.loads(s) for s in Path(self.log.name).read_text(encoding="utf8").splitlines()]
        self.assertEqual(lines[0]["verified"], lines[1]["retired"])
        for k, (size, digest) in cleanup.PINS.items():
            with (cleanup.SOURCE / k).open("rb") as src:
                self.assertEqual(os.fstat(src.fileno()).st_size, size)
                self.assertEqual(hashlib.file_digest(src, "sha256").hexdigest(), digest)

    def test_changed(self):
        self.fixture()
        item = self.item()
        (self.media / "ffprobe.exe").write_bytes(b"diff")
        self.refused(item)
        self.refused()

    def test_active_and_incomplete(self):
        self.fixture()
        with (self.media / "ffprobe.exe").open("rb"):
            self.refused()
        self.diag.write_text('{"code":"RESOURCE"}', encoding="ascii")
        self.refused()

    def test_link(self):
        self.fixture()
        os.link(self.media / "ffprobe.exe", self.root / "alias")
        self.refused()

    def test_ads(self):
        self.fixture()
        Path(str(self.media / "ffprobe.exe") + ":note").write_bytes(b"keep")
        self.refused()

    def test_keep_and_outside(self):
        self.fixture()
        item = self.item()
        (self.run_dir / ".keep").touch()
        self.refused(item)
        self.refused((*item[:2], "../launch", *item[3:]))
        self.refused((*item[:3], "review-043-media", item[4]))

    def test_missing(self):
        self.fixture()
        (self.media / "ffprobe.exe").rename(self.root / "hold")
        self.refused()


if __name__ == "__main__":
    unittest.main(verbosity=2)
