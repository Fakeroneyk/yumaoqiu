"""TEST-251. Initial admission and the single, irrevocable handoff point."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import copy, deepcopy
from functools import partial
from threading import Event
from unittest.mock import patch

from test_transactions import Case, label, progress, token
from rl_imports import ImportSession


class ClaimBoundary(Case):
    def setUp(self):
        super().setUp()
        self.create(managed=True)
        self.now = 100.
        self.session = self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))
        self.jobs = self.session.camera_jobs
        self.window = object()

    def pending(self, work, **scope):
        handle = self.jobs.submit(token(), work, **scope)
        self.assertTrue(self.jobs.ready(handle, 15, **scope))
        return handle

    def begin(self, stop):
        return self.session.camera_begin(self.archive, 1, self.fp, 0, "edit", stop)

    def test_begin_uses_the_original_request_and_clock(self):
        handle = self.pending(self.begin, window=self.window)
        self.reject("DENIED", partial(self.jobs.cancel, handle, window=object()))
        self.reject("DENIED", self.jobs.claim, handle)
        self.now += 119
        self.assertTrue(self.jobs.ready(handle, window=self.window))
        self.now += 1
        self.reject("DENIED", partial(self.jobs.take, handle, window=self.window))
        self.assertIsNone(self.session._camera._pending)
        retry = self.pending(self.begin)
        self.jobs.cancel(retry)
        self.reject("DENIED", self.jobs.take, retry)
        self.assertIsNone(self.session._camera._pending)

    def test_changed_revision_before_begin_delivery(self):
        handle = self.pending(self.begin)
        self.db.library_annotate(self.archive, 1, token(), label(self.fp))
        self.reject("STALE", self.jobs.take, handle)
        self.assertIsNone(self.session._camera._pending)

    def test_changed_selection_before_delivery(self):
        ticket = self.jobs.take(self.pending(self.begin))
        win, selection = object(), object()
        handle = self.pending(lambda stop: self.session.camera_frame(
            ticket, self.video.key_at(7), win, selection, stop, progress))
        request = self.session._camera._pending
        transfer = request.transfer
        request.selection = object()
        self.reject("DENIED", self.jobs.take, handle)
        self.assertIsNone(transfer.pixels)
        self.assertIsNone(self.session._camera._pending)

    def test_multiple_operations_cannot_rebind_one_task(self):
        def work(stop):
            self.begin(stop)
            return self.begin(stop)

        self.reject("BUSY", self.jobs.take, self.pending(work))
        self.assertIsNone(self.session._camera._pending)

    def test_synchronous_observation_cannot_bypass_deferred_receipts(self):
        ticket = self.jobs.take(self.pending(self.begin))
        seen = []
        handle = self.pending(lambda stop: self.session.camera_observe(
            ticket, (self.video.key_at(7),), seen.append, stop, progress))
        self.reject("DENIED", self.jobs.take, handle)
        self.assertEqual(seen, [])
        self.assertIsNone(self.session._camera._pending)

    @contextmanager
    def before_decision(self, handle):
        checked, resume = Event(), Event()
        original = self.db._camera_delivery

        @contextmanager
        def pause(*args, **kwargs):
            with original(*args, **kwargs) as seen:
                checked.set()
                self.assertTrue(resume.wait(10))
                yield seen

        with patch.object(self.db, "_camera_delivery", pause):
            try:
                claim = self.jobs.claim(handle)
                self.assertTrue(checked.wait(5))
                self.reject("DENIED", self.jobs.claim, handle)
                self.reject("BUSY", self.jobs.submit, token(), self.begin)
                yield claim
            finally:
                resume.set()

    def test_timeout_does_not_restart_or_duplicate_claim(self):
        handle = self.pending(self.begin)
        with self.before_decision(handle) as claim:
            with self.assertRaises(TimeoutError):
                claim.result(timeout=0)
            for duplicate in (copy, deepcopy):
                with self.assertRaises(TypeError):
                    duplicate(claim)
        ticket = claim.result(timeout=10)
        self.assertIs(ticket, self.session._camera._pending.ticket)
        self.reject("DENIED", claim.result)
        self.reject("DENIED", self.jobs.cancel, handle)

    def test_cancel_after_checks_before_decision(self):
        handle = self.pending(self.begin)
        with self.before_decision(handle) as claim:
            self.jobs.cancel(handle)
        self.reject("DENIED", claim.result, 10)
        self.assertIsNone(self.session._camera._pending)
        self.jobs.take(self.pending(self.begin))

    def test_close_while_validating(self):
        handle = self.pending(self.begin)
        signalled = Event()
        revoke = self.session._camera.cancel

        def cancel():
            revoke()
            signalled.set()

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(self.session._camera, "cancel", cancel):
            with self.before_decision(handle) as claim:
                closing_task = pool.submit(self.session.close)
                self.assertTrue(signalled.wait(5))
                self.assertFalse(closing_task.done())
            closing_task.result(10)
        self.reject("DENIED", claim.result, 10)
        self.assertIsNone(self.session._camera._pending)
        self.assertEqual(self.db.status()[0], 1)

    def ready_receipt(self):
        ticket = self.jobs.take(self.pending(self.begin))
        win, pick = object(), object()
        frame = self.jobs.take(self.pending(lambda stop: self.session.camera_frame(
            ticket, self.video.key_at(7), win, pick, stop, progress)))
        block = self.jobs.take(self.pending(lambda stop: self.session.camera_block(
            ticket, frame, 0, stop)))
        handle = self.pending(lambda stop: self.session.camera_presented(
            ticket, block.receipt, win, pick, frame.sha256, True, stop))
        return handle, self.db._camera_intent[2]

    def test_clock_change_after_archive_check_must_not_mark(self):
        for now in (220., 99.):
            with self.subTest(now=now):
                self.now = 100.
                handle, seen = self.ready_receipt()
                with self.before_decision(handle) as claim:
                    self.now = now
                self.reject("DENIED", claim.result, 10)
                self.assertFalse(seen.covers(7, 8))

    def test_last_clock_can_reenter_and_advance_revision(self):
        handle, seen = self.ready_receipt()

        def advance():
            self.session.clock = lambda: self.now
            self.db.library_annotate(self.archive, 1, token(), label(self.fp))
            return self.now

        with self.before_decision(handle) as claim:
            self.session.clock = advance
        self.reject("STALE", claim.result, 10)
        self.assertEqual(self.db.status()[0], 2)
        self.assertFalse(seen.covers(7, 8))

    def test_real_elapsed_budget_is_checked_after_lock_wait(self):
        handle, seen = self.ready_receipt()
        with patch("rl_camera_session._monotonic", side_effect=[25., 145.]) as ticks:
            self.reject("DENIED", self.jobs.take, handle)
        self.assertEqual(ticks.call_count, 2)
        self.assertFalse(seen.covers(7, 8))
