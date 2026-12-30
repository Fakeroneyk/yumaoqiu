"""TEST-238. Trusted presentation receipts over real synthetic source frames."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from unittest.mock import patch

from test_transactions import (
    Case, Level, Opinion, Span, changes, legacy_check, progress, running, token,
)
from rl_imports import ImportSession


class FrameReceipt(Case):
    def setUp(self):
        super().setUp()
        self.create()
        self.db.close()
        self.before = legacy_check.snapshot(self.work)
        self.addCleanup(self.check_files)
        self.assertEqual(self.reopen(), 1)
        self.now = 100.
        self.s = self.session()
        self.ticket = self.begin(self.s)
        self.window, self.selection = object(), object()
        scope = Span.frames(self.video, 0, len(self.video))
        self.change = changes.Edit(Opinion("edge", scope, Level.MANUAL, self.video.key_at(8), "cut"))

    def check_files(self):
        self.assertTrue(self.before == legacy_check.snapshot(self.work), "archive or mapping changed")

    def session(self):
        return self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))

    def begin(self, session):
        return session.camera_begin(self.archive, 1, self.fp, 0, "edit", running)

    def request(self, index):
        return self.s.camera_frame(self.ticket, self.video.key_at(index), self.window,
                                   self.selection, running, progress)

    def receive(self, index):
        frame = self.request(index)
        self.assertEqual((frame.key, frame.ordinal), (self.video.key_at(index), index))
        # Each 320x180 source frame fits one normal block. The holder calculates
        # the digest over the bytes it actually received.
        part = self.s.camera_block(self.ticket, frame, 0, running)
        self.assertEqual(len(part.data), 320 * 180 * 3)
        self.assertIs(type(part.receipt), object)
        digest = sha256(part.data).hexdigest()
        self.assertEqual(digest, frame.sha256)
        return dict(ticket=self.ticket, receipt=part.receipt, window=self.window,
                    selection=self.selection, digest=digest, visible=True, cancelled=running)

    def accept(self, index):
        self.assertIs(self.s.camera_presented(**self.receive(index)), True)

    def compare(self):
        return self.s.camera_impact(self.ticket, self.change, running, progress)

    def test_adjacent_frames_enable_comparison_and_preparation_without_save(self):
        self.accept(7)
        self.selection = object()
        self.accept(8)
        self.assertEqual(len(self.compare().bands), 2)
        op = token()
        expected = self.db.camera_prepare(self.archive, 1, op, self.fp, self.change, running, progress)
        actual = self.s.camera_prepare(self.ticket, op, self.change, running, progress)
        self.assertEqual(actual, expected)
        self.assertIsNone(self.find(op, actual))
        self.assertIsNone(self.rows(1))

    def test_prefetch_only(self):
        self.request(7)
        self.request(8)
        self.reject("DENIED", self.compare)

    def test_full_download_of_both_does_not_enable_preparation(self):
        self.receive(7)
        self.receive(8)
        self.reject("DENIED", self.s.camera_prepare, self.ticket, token(), self.change, running, progress)

    def test_only_one_neighbor_presented(self):
        self.accept(7)
        self.receive(8)
        self.reject("DENIED", self.compare)

    def reject_and_retire(self, **changes_to_receipt):
        valid = self.receive(8)
        seen = self.db._camera_intent[2]
        self.assertFalse(seen.covers(8, 9))
        self.reject("DENIED", lambda: self.s.camera_presented(**dict(valid, **changes_to_receipt)))
        self.reject("DENIED", lambda: self.s.camera_presented(**valid))
        self.assertFalse(seen.covers(8, 9))

    def test_missing_digest(self):
        self.reject_and_retire(digest=None)

    def test_wrong_digest(self):
        self.reject_and_retire(digest="0" * 64)

    def test_hidden(self):
        self.reject_and_retire(visible=False)

    def test_truthy_non_boolean(self):
        self.reject_and_retire(visible=1)

    def test_wrong_window(self):
        self.reject_and_retire(window=object())

    def test_wrong_selection(self):
        self.reject_and_retire(selection=object())

    def test_same_frame_redelivered_supersedes_identical_content(self):
        old, latest = self.receive(8), self.receive(8)
        self.assertEqual(old["digest"], latest["digest"])
        self.assertIsNot(old["receipt"], latest["receipt"])
        self.reject("DENIED", lambda: self.s.camera_presented(**old))
        self.reject("DENIED", lambda: self.s.camera_presented(**latest))

    def test_replay(self):
        args = self.receive(7)
        self.assertIs(self.s.camera_presented(**args), True)
        self.reject("DENIED", lambda: self.s.camera_presented(**args))
        self.reject("DENIED", self.request, 8)

    def test_other_thread_connection_and_ticket_preserve_holder(self):
        args = self.receive(8)
        other = self.session()
        self.reject("DENIED", lambda: other.camera_presented(**args))
        self.reject("DENIED", lambda: self.s.camera_presented(**dict(args, ticket=object())))
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(self.reject, "DENIED", lambda: self.s.camera_presented(**args)).result(timeout=10)
        self.assertIs(self.s.camera_presented(**args), True)

    def test_successful_impact_discards_unconfirmed_frame(self):
        self.accept(7)
        self.accept(8)
        args = self.receive(9)
        self.assertEqual(len(self.compare().bands), 2)
        self.reject("DENIED", lambda: self.s.camera_presented(**args))

    def test_transfer_does_not_extend_deadline(self):
        self.now += 119
        args = self.receive(8)
        self.now += 1
        self.reject("DENIED", lambda: self.s.camera_presented(**args))

    def final_intervention(self, intervene):
        self.accept(7)
        args = self.receive(8)
        seen = self.db._camera_intent[2]
        self.assertTrue(seen.covers(7, 8))
        self.assertFalse(seen.covers(8, 9))
        original = self.db._camera_delivery
        phase = []

        def delivery(*a, **kw):
            if not phase:
                phase.append("ready")
            return original(*a, **kw)

        def cancelled():
            if phase == ["ready"]:
                phase.append("final")
                self.assertFalse(seen.covers(8, 9))
                self.reject("BUSY", lambda: self.s.camera_presented(**args))
                intervene()
            return False

        with patch.object(self.db, "_camera_delivery", delivery):
            self.reject("DENIED", lambda: self.s.camera_presented(**dict(args, cancelled=cancelled)))
        self.assertEqual(phase, ["ready", "final"])
        self.assertFalse(self.s.busy)
        self.reject("DENIED", lambda: self.s.camera_presented(**args))
        self.assertTrue(seen.covers(7, 8))
        self.assertFalse(seen.covers(8, 9))

    def test_cancel_in_last_check(self):
        self.final_intervention(self.s.camera_cancel)

    def test_close_in_last_check(self):
        self.final_intervention(self.s.close)

    def test_replacement_in_last_check(self):
        other = self.session()
        self.final_intervention(lambda: self.begin(other))
