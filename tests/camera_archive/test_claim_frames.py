"""TEST-251. Interrupt the final source check after the asynchronous job is ready."""
from contextlib import closing, contextmanager
from functools import partial
from hashlib import sha256
import json
from threading import Event, current_thread
from unittest.mock import patch

from test_transactions import Case, files, progress, token
from main import dispatch
from rl_imports import ImportSession
from rl_wire import error


class ClaimFrames(Case):
    def setUp(self):
        super().setUp()
        # Probe write access only on this case's fresh synthetic copy and map.
        copy = self.base / (self._testMethodName + ".mp4")
        with copy.open("xb") as stream:
            stream.write(files.read(self.source, self.source.stat().st_size))
        self.source = copy
        self.create()
        mapping = self.work / "origins" / self.archive / self.fp / (self.import_op + ".json")
        self.paths = (copy, mapping)
        self.now = 100.
        self.session = self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))
        self.jobs = self.session.camera_jobs
        self.scope = dict(window=object(), selection=object())
        self.begin()

    def begin(self):
        def open_ticket(stop):
            self.owner = current_thread()
            return self.session.camera_begin(self.archive, 1, self.fp, 0, "edit", stop)

        handle = self.jobs.submit(token(), open_ticket)
        self.assertTrue(self.jobs.ready(handle, 20))
        self.ticket = self.jobs.take(handle)
        self.assertIsNot(self.owner, current_thread())

    def ready(self, work):
        handle = self.jobs.submit(token(), work, **self.scope)
        self.assertTrue(self.jobs.ready(handle, 20, **self.scope))
        return handle

    def frame(self, stop):
        return self.session.camera_frame(self.ticket, self.video.key_at(7), self.scope["window"],
                                         self.scope["selection"], stop, progress)

    def ready_block(self):
        self.info = self.jobs.take(self.ready(self.frame), **self.scope)
        self.assertEqual(self.info.key, self.video.key_at(7))
        return self.ready(lambda stop: self.session.camera_block(self.ticket, self.info, 0, stop))

    def ready_receipt(self):
        part = self.jobs.take(self.ready_block(), **self.scope)
        self.assertEqual(len(part.data), 172800)
        self.assertIsNotNone(part.receipt)
        checksum = sha256(part.data).hexdigest()
        self.assertEqual(checksum, self.info.sha256)
        return self.ready(lambda stop: self.session.camera_presented(
            self.ticket, part.receipt, self.scope["window"], self.scope["selection"],
            checksum, True, stop))

    def released(self):
        for path in self.paths:
            with files.native(path).open("r+b") as stream:
                self.assertTrue(stream.writable())

    @contextmanager
    def final_check(self, handle):
        self.released()
        self.seen = self.db._camera_intent[2]
        self.assertFalse(self.seen.covers(7, 8))
        pinned, resume = Event(), Event()
        owners = []
        pin = self.db._pin_comparison

        def pause(*args, **kwargs):
            result = pin(*args, **kwargs)
            owners.append(current_thread())
            pinned.set()
            self.assertTrue(resume.wait(15))
            return result

        # Only the claimant can trigger this second source check. The job's
        # original computation completed before installing the interception.
        with patch.object(self.db, "_pin_comparison", pause):
            try:
                claim = self.jobs.claim(handle, **self.scope)
                self.assertTrue(pinned.wait(10))
                self.assertEqual(owners, [self.owner])
                for path in self.paths:
                    with self.assertRaises(PermissionError):
                        files.native(path).open("r+b").close()
                self.assertFalse(self.seen.covers(7, 8))
                yield claim
            finally:
                resume.set()

    def denied(self, handle, claim):
        self.reject("DENIED", partial(claim.result, timeout=10))
        self.reject("DENIED", partial(self.jobs.take, handle, **self.scope))
        self.assertTrue(self.session.wait(10))
        self.assertFalse(self.seen.covers(7, 8))
        self.released()
        self.assertEqual(self.db.status()[0], 1)

    def test_cancel_during_frame_claim(self):
        handle = self.ready(self.frame)
        transfer = self.session._camera._pending.transfer
        self.assertEqual(len(transfer.pixels), 172800)
        with self.final_check(handle) as claim:
            self.jobs.cancel(handle, **self.scope)
        self.denied(handle, claim)
        self.assertIsNone(transfer.pixels)

    def test_status_preempts_block_claim(self):
        handle = self.ready_block()
        with self.final_check(handle) as claim:
            msg = dict(v=1, op="archive.status", id=token(), archive=None, rev=None, body={})
            reply = dispatch(self.db, json.dumps(msg).encode(), self.session)
            self.assertEqual(reply, error(msg["id"], "BUSY"))
        self.denied(handle, claim)

    def test_expiry_while_block_is_pinned(self):
        handle = self.ready_block()
        with self.final_check(handle) as claim:
            self.now = 220.
        self.denied(handle, claim)

    def test_cancel_before_mark(self):
        handle = self.ready_receipt()
        with self.final_check(handle) as claim:
            self.jobs.cancel(handle, **self.scope)
        self.denied(handle, claim)

    def test_only_current_window_can_confirm_once(self):
        handle = self.ready_receipt()
        for key in ("window", "selection"):
            foreign = self.scope | {key: object()}
            for action in (self.jobs.ready, self.jobs.claim, self.jobs.take, self.jobs.cancel):
                with self.subTest(key=key, operation=action.__name__):
                    self.reject("DENIED", partial(action, handle, **foreign))
        with self.final_check(handle) as claim:
            for key in ("window", "selection"):
                foreign = self.scope | {key: object()}
                self.reject("DENIED", partial(self.jobs.cancel, handle, **foreign))
            self.assertFalse(self.seen.covers(7, 8))
        self.assertIs(claim.result(timeout=10), True)
        self.assertTrue(self.seen.covers(7, 8))
        self.reject("DENIED", partial(claim.result, timeout=10))
        self.reject("DENIED", partial(self.jobs.take, handle, **self.scope))
        self.reject("DENIED", partial(self.jobs.cancel, handle, **self.scope))
        self.released()
        self.session.camera_cancel()
        self.reject("DENIED", partial(self.jobs.take, self.ready(self.frame), **self.scope))
        self.begin()
        self.assertIsNone(self.db._camera_intent[2])
        self.assertEqual(self.jobs.take(self.ready(self.frame), **self.scope).key, self.info.key)
        self.assertFalse(self.db._camera_intent[2].covers(7, 8))
        self.released()
