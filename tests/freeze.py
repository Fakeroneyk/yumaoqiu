"""D3. Verify exact differences and preservation of earlier files."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import freeze_design as freeze


class Freeze(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = freeze.assemble()
        cls.drafts, _ = freeze.design.revise()

    def test_exact_deltas(self):
        for key, data in self.files.items():
            self.assertEqual(data, (freeze.STAGE / key).read_bytes())
            page = data.decode()
            self.assertEqual(page.count(' · 设计基线</title>'), 1)
            self.assertRegex(page, r'<title>[^<]*v1\.1[^<]*设计基线</title>')
            restored = page.replace(' · 设计基线</title>', ' · 复审草案</title>', 1)
            if '交互Demo' in key:
                restored = restored.replace('我的录像 · 交互演示', '我的录像 · 复审稿')
                self.assertEqual(restored.count('</title></circle>'), 1)
                restored = restored.replace('</title></circle>', ' · 复审草案</title></circle>')
                self.assertIn('本机抽样检测人体。原片请手动标记，比分为独立示例。', page)
                self.assertIn('模拟数据，不读取目录，不调用外部 API。', page)
            elif '产品设计' in key:
                restored = restored.replace('产品设计基线', '产品复审稿')
            else:
                restored = restored.replace('本文是首版开发的技术基线。', '本文仅用来评审设计。')
                restored = restored.replace('RALLYLENS　/　设计基线　', 'RALLYLENS　/　设计稿　')
                restored = restored.replace('v1.1 设计基线　·　2026', 'v1.1 复审草案　·　2026')
                restored = restored.replace('设计基线', '设计评审稿')
            self.assertEqual(freeze.sha(restored.encode()), freeze.sha(self.drafts[key].encode()), key)
            for src in re.findall(r'<(?:link|script|img|iframe)\b[^>]*?\b(?:href|src)="([^"]+)"', page):
                self.assertFalse(src.startswith(('//', 'http:', 'https:')), (key, src[:80]))

    def setUp(self):
        (ROOT / '.local').mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=ROOT / '.local')
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.manifest = self.tmp / 'check.json'
        self.manifest.write_text(json.dumps(freeze.manifest(self.files)), encoding='utf-8')

    def test_republish_and_resume(self):
        key = next(iter(self.files))
        retained = self.tmp / key
        retained.write_bytes(self.files[key])
        timestamp = retained.stat().st_mtime_ns
        for _ in range(2):
            freeze.publish(self.files, self.tmp, self.manifest)
            self.assertEqual(timestamp, retained.stat().st_mtime_ns)
            for key, data in self.files.items():
                self.assertEqual((self.tmp / key).read_bytes(), data)

    def test_reject_existing_local_changes(self):
        key = list(self.files)[-1]
        (self.tmp / key).write_bytes(b'local edit')
        with self.assertRaises(FileExistsError):
            freeze.publish(self.files, self.tmp, self.manifest)
        self.assertEqual(len(list(self.tmp.glob('*.html'))), 1)
        self.assertEqual((self.tmp / key).read_bytes(), b'local edit')

    def test_failed_flush_never_exposes_incomplete_pages(self):
        from unittest.mock import patch
        with patch('freeze_design.os.fsync', side_effect=[None, OSError('full')]):
            with self.assertRaises(OSError):
                freeze.publish(self.files, self.tmp, self.manifest)
        self.assertFalse(any(self.tmp.glob('*.html')))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows exclusive rename')
    def test_race_does_not_overwrite_new_user_file(self):
        import os
        from unittest.mock import patch
        rename = os.rename
        def contender(source, target):
            target.write_bytes(b'created after preflight')
            return rename(source, target)
        with patch('freeze_design.os.rename', side_effect=contender):
            with self.assertRaises(FileExistsError):
                freeze.publish(self.files, self.tmp, self.manifest)
        self.assertEqual((self.tmp / next(iter(self.files))).read_bytes(), b'created after preflight')

    def test_reject_unsigned_output(self):
        changed = self.files.copy()
        changed[next(iter(changed))] += b' '
        with self.assertRaises(ValueError):
            freeze.publish(changed, self.tmp, self.manifest)
        self.assertFalse(any(self.tmp.glob('*.html')))


if __name__ == '__main__':
    unittest.main(verbosity=2)
