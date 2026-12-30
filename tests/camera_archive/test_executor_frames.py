"""TEST-248. The camera owner survives separate deliveries on a real test archive."""
from contextlib import ExitStack, closing
from hashlib import sha256
from threading import current_thread
from unittest.mock import patch

from test_transactions import Archive, Case, legacy_check, progress, running, token
import fixtures
import rl_camera_frame as frames
from rl_imports import ImportSession


class ExecutorFrames(Case):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with ExitStack() as stack:
            cls.proof = fixtures._proof(stack)[-1]["media"]

    def setUp(self):
        super().setUp()
        self.create()
        self.db.close()
        self.before = legacy_check.snapshot(self.work)
        self.threads = []
        self.addCleanup(self.verify_release)
        self.assertEqual(self.reopen(), 1)
        self.session = self.enterContext(closing(ImportSession(self.db)))
        self.jobs = self.session.camera_jobs
        self.window, self.choice = object(), object()

    def verify_release(self):
        # Session cleanup and the original writer's close precede this check.
        for thread in self.threads:
            self.assertFalse(thread.is_alive())
        self.assertTrue(self.before == legacy_check.snapshot(self.work), "archive or mapping changed")
        with closing(Archive()) as db:
            rev, info = db.status()
            self.assertEqual((info["archive"], rev, info["readOnly"]), (self.archive, 1, False))

    def execute(self, work):
        def record(cancelled):
            self.threads.append(current_thread())
            return work(cancelled)

        handle = self.jobs.submit(token(), record)
        self.assertTrue(self.jobs.ready(handle, 20))
        self.assertIsNot(self.threads[-1], current_thread())
        self.assertIs(self.threads[-1], self.threads[0])
        self.assertIsNot(self.session.worker, self.threads[-1])
        return self.jobs.take(handle)

    def begin(self, cancelled):
        return self.session.camera_begin(self.archive, 1, self.fp, 0, "edit", cancelled)

    def frame(self, cancelled):
        return self.session.camera_frame(self.ticket, self.video.key_at(7), self.window,
                                         self.choice, cancelled, progress)

    def test_separate_deliveries_keep_the_same_owner(self):
        self.ticket = self.execute(self.begin)
        self.reject("DENIED", self.frame, running)
        info = self.execute(self.frame)
        self.assertEqual((info.archive, info.revision, info.key, info.ordinal),
                         (self.archive, 1, self.video.key_at(7), 7))
        self.assertEqual(info.size, 172800)
        chunks = []
        with patch.object(frames, "BLOCK_BYTES", 49153):
            for offset in range(0, info.size, 49153):
                def block(cancelled, start=offset):
                    return self.session.camera_block(self.ticket, info, start, cancelled)

                chunks.append(self.execute(block))
        self.assertEqual([part.offset for part in chunks], [0, 49153, 98306, 147459])
        self.assertEqual([len(part.data) for part in chunks], [49153] * 3 + [25341])
        self.assertTrue(all(part.receipt is None for part in chunks[:-1]))
        self.assertIs(type(chunks[-1].receipt), object)
        actual = sha256(b"".join(part.data for part in chunks)).hexdigest()
        self.assertEqual(actual, self.proof[self.source.stem]["decoded"][7])
        self.assertEqual(actual, info.sha256)
        self.assertFalse(self.db._camera_intent[2].covers(7, 8))
        self.assertEqual(len(self.threads), 6)
        self.assertFalse(self.session.busy)
        self.assertIsNone(self.session.worker)

    def test_same_number_on_two_connections_never_transfers_ownership(self):
        number = token()
        first = self.jobs.submit(number, self.begin)
        self.assertTrue(self.jobs.ready(first, 20))
        with closing(Archive()) as db, closing(ImportSession(db)) as reader:
            self.assertTrue(db.status()[1]["readOnly"])
            other = reader.camera_jobs
            second = other.submit(number, lambda cancelled: current_thread())
            self.assertTrue(other.ready(second, 20))
            for jobs, foreign in ((other, first), (self.jobs, second)):
                self.reject("DENIED", jobs.ready, foreign)
                self.reject("DENIED", jobs.take, foreign)
            other_owner = other.take(second)
            self.assertIsNot(other_owner, current_thread())
            self.ticket = self.jobs.take(first)
            self.reject("DENIED", self.jobs.take, first)
            info = self.execute(self.frame)
            self.assertEqual(info.key, self.video.key_at(7))
            self.assertIsNot(self.threads[0], other_owner)
        self.assertFalse(other_owner.is_alive())
        self.assertTrue(self.threads[0].is_alive())

    def test_idle_owner_allows_an_independent_verification_worker(self):
        self.ticket = self.execute(self.begin)
        owner = self.threads[0]
        number = token()
        started = self.session.handle(dict(v=1, id=number, archive=self.archive, rev=1,
                                           op="library.verify", body=dict(fingerprint=self.fp)))
        self.assertTrue(started["ok"])
        self.assertIsNot(self.session.worker, owner)
        self.assertTrue(self.session.wait(20))
        reply = self.session.handle(dict(v=1, id=token(), archive=self.archive, rev=1,
                                         op="library.progress", body=dict(operation=number)))
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["result"]["state"], "verified")
        self.assertTrue(owner.is_alive())
        self.assertFalse(self.session.busy)
        self.reject("DENIED", self.execute, self.frame)
        self.ticket = self.execute(self.begin)
        self.assertEqual(self.execute(self.frame).key, self.video.key_at(7))

    def test_failure_with_a_live_frame_revokes_ticket_and_releases_pixels(self):
        self.ticket = self.execute(self.begin)
        self.execute(self.frame)
        transfer = self.session._camera._pending.transfer
        self.assertEqual(len(transfer.pixels), 172800)

        def fail(cancelled):
            raise RuntimeError("synthetic work failure")

        self.reject("UNAVAILABLE", self.execute, fail)
        self.assertIsNone(transfer.pixels)
        self.assertIsNone(self.session._camera._pending)
        self.reject("DENIED", self.execute, self.frame)
        old = self.ticket
        self.ticket = self.execute(self.begin)
        self.assertIsNot(old, self.ticket)
        self.assertEqual(self.execute(self.frame).key, self.video.key_at(7))
        self.assertFalse(self.db._camera_intent[2].covers(7, 8))
