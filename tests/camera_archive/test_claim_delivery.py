"""TEST-251. Deliver only under the original active camera authority."""
from contextlib import closing
from hashlib import sha256
import json
import unittest

from test_transactions import Case, LibraryError, files, label, progress, token
from rl_imports import ImportSession
import main


class Pending(Case):
    def setUp(self):
        super().setUp()
        source = self.base / (self._testMethodName + ".mp4")
        with source.open('xb') as out:
            out.write(files.read(self.source, self.source.stat().st_size))
        self.source = source
        self.create()
        self.now = 100.
        self.s = self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))
        self.jobs = self.s.camera_jobs
        self.win, self.choice = object(), object()
        self.begin()
        self.frame = self.jobs.take(self.run_one(lambda stop: self.s.camera_frame(
            self.ticket, self.video.key_at(7), self.win, self.choice, stop, progress)))
        self.block = self.run_one(lambda stop: self.s.camera_block(self.ticket, self.frame, 0, stop))
        self.assertFalse(self.db._camera_intent[2].covers(7, 8))

    def run_one(self, work):
        handle = self.jobs.submit(token(), work)
        self.assertTrue(self.jobs.ready(handle, 15))
        return handle

    def begin(self):
        self.ticket = self.jobs.take(self.run_one(lambda stop: self.s.camera_begin(
            self.archive, 1, self.fp, 0, "edit", stop)))

    def verify_denied(self, *codes):
        with self.assertRaises(LibraryError) as caught:
            self.jobs.take(self.block)
        self.assertIn(caught.exception.code, codes)
        self.reject("DENIED", self.jobs.take, self.block)

    def test_control(self):
        part = self.jobs.take(self.block)
        self.assertEqual(sha256(part.data).hexdigest(), self.frame.sha256)
        self.assertFalse(self.db._camera_intent[2].covers(7, 8))
        self.reject("DENIED", self.jobs.take, self.block)

    def test_revoke(self):
        self.s.camera_cancel()
        self.verify_denied("DENIED")

    def test_status(self):
        msg = dict(v=1, id=token(), op="archive.status", archive=None, rev=None, body={})
        self.assertTrue(main.dispatch(self.db, json.dumps(msg).encode(), self.s)["ok"])
        self.verify_denied("DENIED")

    def test_query(self):
        msg = dict(v=1, id=token(), op="library.query", archive=self.archive, rev=1, body=dict(offset=0))
        self.assertTrue(self.s.handle(msg)["ok"])
        self.verify_denied("DENIED")

    def test_expiry(self):
        self.now += 119
        self.assertTrue(self.jobs.ready(self.block))
        self.now += 1
        self.verify_denied("DENIED")

    def test_rollback(self):
        self.now -= 1
        self.verify_denied("DENIED")

    def test_revision(self):
        self.db.library_annotate(self.archive, 1, token(), label(self.fp))
        self.assertEqual(self.db.status()[0], 2)
        self.verify_denied("STALE")

    def test_origin(self):
        with self.source.open("r+b") as out:
            first = out.read(1)
            out.seek(0)
            out.write(bytes([first[0]^1]))
        self.verify_denied("CONFLICT")

    def test_defer_mark(self):
        part = self.jobs.take(self.block)
        receipt = self.run_one(lambda stop: self.s.camera_presented(
            self.ticket, part.receipt, self.win, self.choice, self.frame.sha256, True, stop))
        self.assertFalse(self.db._camera_intent[2].covers(7, 8))
        self.s.camera_cancel()
        self.reject("DENIED", self.jobs.take, receipt)
        self.assertFalse(self.db._camera_intent[2].covers(7, 8))


if __name__ == "__main__":
    unittest.main(verbosity=2)
