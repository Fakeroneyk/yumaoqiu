"""TEST-251. Recheck comparison and page provenance when claiming an async result."""
from contextlib import closing
from hashlib import sha256
import json
from unittest.mock import patch

from test_transactions import (
    Case, Level, LibraryError, Opinion, Span, changes, files, label, progress, token,
)
from rl_imports import ImportSession


class ClaimPage(Case):
    def setUp(self):
        super().setUp()
        # Only this test's private reference may be opened for writing.
        source = self.base / (self._testMethodName + ".mp4")
        with source.open("xb") as out:
            out.write(files.read(self.source, self.source.stat().st_size))
        self.source = source
        self.create()
        self.now = 100.
        self.s = self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))
        self.jobs = self.s.camera_jobs
        self.ticket = self.take(lambda stop: self.s.camera_begin(
            self.archive, 1, self.fp, 0, "edit", stop))
        self.window, self.choice = object(), object()
        self.present(7)
        self.present(8)
        scope = Span.frames(self.video, 0, len(self.video))
        self.change = changes.Edit(Opinion("edge", scope, Level.MANUAL, self.video.key_at(8), "cut"))

    def pending(self, work):
        handle = self.jobs.submit(token(), work)
        self.assertTrue(self.jobs.ready(handle, 20))
        return handle

    def take(self, work):
        return self.jobs.take(self.pending(work))

    def present(self, index):
        frame = self.take(lambda stop: self.s.camera_frame(
            self.ticket, self.video.key_at(index), self.window, self.choice, stop, progress))
        part = self.take(lambda stop: self.s.camera_block(self.ticket, frame, 0, stop))
        digest = sha256(part.data).hexdigest()
        self.assertEqual((frame.key, frame.sha256), (self.video.key_at(index), digest))
        self.assertIs(self.take(lambda stop: self.s.camera_presented(
            self.ticket, part.receipt, self.window, self.choice, digest, True, stop)), True)

    def compare(self, stop):
        return self.s.camera_impact(self.ticket, self.change, stop, progress)

    def page(self, result, offset=0, limit=1):
        body = dict(view="bands", side=None, parent=None, offset=offset, limit=limit)
        return self.pending(lambda stop: self.s.camera_impact_page(self.ticket, result, body, stop))

    def reject_and_retire(self, code, handle):
        self.reject(code, self.jobs.take, handle)
        self.reject("DENIED", self.jobs.take, handle)
        self.reject("DENIED", self.take, self.compare)

    def test_pages_are_bound_to_the_delivered_comparison(self):
        comparison = self.take(self.compare)
        first = self.jobs.take(self.page(comparison))
        last = self.jobs.take(self.page(comparison, 1))
        self.assertEqual(first["summary"], last["summary"])
        self.assertEqual(first["summary"]["fingerprint"], self.fp)
        self.assertEqual((first["total"], last["total"]), (2, 2))
        self.assertEqual((first["rows"][0]["stop"], last["rows"][0]["start"]), (8, 8))
        self.assertEqual(last["rows"][0]["after"]["cuts"], ["cut"])
        replacement = self.take(self.compare)
        self.assertEqual(replacement, comparison)
        self.assertIsNot(replacement, comparison)
        self.reject_and_retire("DENIED", self.page(comparison))
        self.assertEqual(self.db.status()[0], 1)

    def test_revision_moves_after_comparison_computed(self):
        handle = self.pending(self.compare)
        self.db.library_annotate(self.archive, 1, token(), label(self.fp))
        self.assertEqual(self.db.status()[0], 2)
        self.reject_and_retire("STALE", handle)

    def test_page_origin_rewritten_while_waiting(self):
        handle = self.page(self.take(self.compare), 1)
        size = self.source.stat().st_size
        with self.source.open("r+b") as stream:
            first = stream.read(1)
            stream.seek(0)
            stream.write(bytes([first[0] ^ 1]))
        self.assertEqual(self.source.stat().st_size, size)
        self.reject_and_retire("CONFLICT", handle)

    def test_expiry_between_poll_and_page_claim(self):
        comparison = self.take(self.compare)
        self.now += 119
        handle = self.page(comparison)
        self.assertTrue(self.jobs.ready(handle))
        self.now += 1
        self.reject_and_retire("DENIED", handle)

    def test_revoke_before_claiming_comparison(self):
        handle = self.pending(self.compare)
        self.s.camera_cancel()
        self.reject_and_retire("DENIED", handle)

    def test_verified_oversize_allows_smaller_pages(self):
        comparison = self.take(self.compare)
        expected = [self.jobs.take(self.page(comparison, index)) for index in (0, 1)]
        # Fit either one-row page but never both rows. Let the real encoder
        # enforce the bound, including its reserved 4096-byte envelope.
        maximum = max(len(json.dumps(p, ensure_ascii=True, separators=(",", ":"))) for p in expected)
        with patch("rl_camera_impact_page.RESPONSE_LIMIT", 4096 + maximum):
            wide = self.page(comparison, limit=2)
            with self.assertRaises(LibraryError) as failure:
                self.jobs.take(wide)
            self.assertEqual(failure.exception.args, ("INVALID", "partial"))
            self.reject("DENIED", self.jobs.take, wide)
            for index, page in enumerate(expected):
                self.assertEqual(self.jobs.take(self.page(comparison, index)), page)

    def test_expired_oversize_must_not_grant_retry(self):
        comparison = self.take(self.compare)
        with patch("rl_camera_impact_page.RESPONSE_LIMIT", 4096):
            handle = self.page(comparison, limit=2)
            self.now += 120
            self.reject("DENIED", self.jobs.take, handle)
        self.reject("DENIED", self.jobs.take, self.page(comparison))

    def test_error_tokens_alone_never_preserve_the_preview(self):
        comparison = self.take(self.compare)

        def unrelated_failure(stop):
            raise LibraryError("INVALID", "partial")

        self.reject("INVALID", self.take, unrelated_failure)
        self.reject("DENIED", self.jobs.take, self.page(comparison))
