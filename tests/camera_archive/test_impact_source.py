"""Recheck a preview's original registered file without relying on presentation labels."""
from contextlib import closing
from unittest.mock import patch

from test_transactions import Case, changes, files, progress, running, scan, token
from rl_imports import ImportSession
import rl_ingest


class Register(Case):
    def setUp(self):
        super().setUp()
        copy = self.base/(self._testMethodName+".mp4")
        with copy.open("xb") as write:
            write.write(files.read(self.source, self.source.stat().st_size))
        self.source = copy
        self.body = dict(view="bands", side=None, parent=None, offset=0, limit=20)

    def preview(self, managed=False):
        self.create(managed=managed)
        op = token()
        raw = self.db.camera_prepare(self.archive, 1, op, self.fp, scan(self.video), running, progress)
        self.save(op, raw, 1)
        self.s = self.enterContext(closing(ImportSession(self.db)))
        self.ticket = self.s.camera_begin(self.archive, 2, self.fp, 2, "adopt", running)
        self.impact = self.s.camera_impact(self.ticket, changes.Adopt(2), running, progress)

    def fetch(self, stopped=running):
        return self.s.camera_impact_page(self.ticket, self.impact, self.body, stopped)

    def rewrite(self):
        with self.source.open("r+b") as stream:
            b = stream.read(1)
            stream.seek(0)
            stream.write(bytes([b[0] ^ 1]))

    def test_missing_serial_compares_all_bytes(self):
        with patch.object(rl_ingest, "_read_usn", side_effect=PermissionError):
            self.preview()
            with patch.object(rl_ingest, "_digest", wraps=rl_ingest._digest) as check:
                self.assertEqual(self.fetch()["summary"]["kind"], "adopt")
                self.assertEqual(check.call_count, 1)
            self.rewrite()
            self.reject("CONFLICT", self.fetch)

    def test_matching_serial_no_repeated_decode_or_content_read(self):
        self.preview()
        with patch.object(rl_ingest, "_digest", side_effect=AssertionError), \
                patch("rl_inspection.describe", side_effect=AssertionError):
            self.assertEqual(self.fetch()["total"], 1)
            self.assertEqual(self.fetch()["rows"][0]["position"], 0)
            self.assertEqual(self.db.status()[0], 2)

    def test_serial_alone_changed(self):
        self.preview()
        original = rl_ingest._read_usn
        with patch.object(rl_ingest, "_read_usn", lambda *a: original(*a)+1):
            self.reject("CONFLICT", self.fetch)

    def test_managed_not_linked_to_original_location(self):
        self.preview(managed=True)
        self.rewrite()
        self.assertEqual(self.fetch()["total"], 1)
        self.assertEqual(self.db.status()[0], 2)

    def test_retry_after_oversize_is_same_snapshot_but_not_a_grant(self):
        self.preview()
        with patch("rl_camera_impact_page.RESPONSE_LIMIT", 4000):
            self.reject("INVALID", self.fetch)
        self.body["limit"] = 1
        self.assertEqual(self.fetch()["total"], 1)
        self.assertFalse(self.s.issued)
        self.assertEqual(self.db.status()[0], 2)
