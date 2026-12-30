"""TEST-251. Cancellation ownership, ordinary commands and result lifetime."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gc
from threading import Event, Thread
import unittest
from unittest.mock import patch
from weakref import ref

from test_transactions import LibraryError, token
from rl_imports import ImportSession


class Pixels:
    def __init__(self):
        self.data = bytearray(320 * 180 * 3)


class ClaimCancel(unittest.TestCase):
    def setUp(self):
        self.session = self.enterContext(closing(ImportSession(object())))
        self.jobs = self.session.camera_jobs

    def reject(self, code, fn, *args):
        with self.assertRaises(LibraryError) as caught:
            fn(*args)
        self.assertEqual(caught.exception.code, code)

    def complete(self, work):
        handle = self.jobs.submit(token(), work)
        self.assertTrue(self.jobs.ready(handle, 10))
        return handle

    def test_stale_or_foreign_cancel_cannot_touch_new_work(self):
        delivered = self.complete(lambda stop: 3)
        self.assertEqual(self.jobs.take(delivered), 3)
        cancelled = self.complete(lambda stop: 4)
        self.jobs.cancel(cancelled)
        with closing(ImportSession(object())) as other:
            foreign = other.camera_jobs.submit(token(), lambda stop: 5)
            self.assertTrue(other.camera_jobs.ready(foreign, 10))
            number = token()
            active = self.jobs.submit(number, lambda stop: 6)
            self.assertTrue(self.jobs.ready(active, 10))
            for wrong in (delivered, cancelled, foreign, number, None, object()):
                self.reject("DENIED", self.jobs.cancel, wrong)
            self.reject("DENIED", other.camera_jobs.cancel, active)
            self.assertEqual(other.camera_jobs.take(foreign), 5)
            self.assertEqual(self.jobs.take(active), 6)

    def test_explicit_and_ordinary_revocation_release_unclaimed_pixels(self):
        for action in ("target", "session", "command"):
            held = []

            def render(stop):
                pixels = Pixels()
                held.append(ref(pixels))
                return pixels

            with self.subTest(action=action):
                handle = self.complete(render)
                self.assertIsNotNone(held[0]())
                if action == "target":
                    self.jobs.cancel(handle)
                elif action == "session":
                    self.session.camera_cancel()
                else:
                    with self.session.command() as available:
                        self.assertTrue(available)
                        self.reject("DENIED", self.jobs.take, handle)
                self.reject("DENIED", self.jobs.ready, handle)
                self.reject("DENIED", self.jobs.take, handle)
                self.reject("DENIED", self.jobs.cancel, handle)
                gc.collect()
                self.assertIsNone(held[0]())

    def test_ordinary_command_reserves_connection_until_context_exit(self):
        with self.session.command() as available:
            self.assertTrue(available)
            self.reject("BUSY", self.jobs.submit, token(), lambda stop: None)
        self.assertEqual(self.jobs.take(self.complete(lambda stop: 7)), 7)

    def test_cancel_before_holder_enters_loop(self):
        entered, release, called = Event(), Event(), Event()

        class Gated(Thread):
            def run(self):
                entered.set()
                if release.wait(15):
                    super().run()

        with patch("rl_camera_jobs.Thread", Gated), ThreadPoolExecutor(max_workers=1) as pool:
            try:
                handle = self.jobs.submit(token(), lambda stop: called.set())
                self.assertTrue(entered.wait(5))
                pool.submit(self.jobs.cancel, handle).result(5)
                self.reject("DENIED", self.jobs.take, handle)
            finally:
                release.set()
            self.jobs.close()
        self.assertFalse(called.is_set())

    def test_signal_precedes_drain_and_late_result_is_discarded(self):
        entered, release = Event(), Event()
        observed, held = [], []

        def work(stop):
            observed.append(stop)
            entered.set()
            if release.wait(15):
                image = Pixels()
                held.append(ref(image))
                return image

        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                handle = self.jobs.submit(token(), work)
                self.assertTrue(entered.wait(5))
                self.reject("DENIED", self.jobs.cancel, object())
                self.assertFalse(observed[0]())
                pool.submit(self.jobs.cancel, handle).result(5)
                self.assertTrue(observed[0]())
                self.reject("DENIED", self.jobs.cancel, handle)
                self.reject("DENIED", self.jobs.take, handle)
                self.reject("BUSY", self.jobs.submit, token(), work)
                with self.session.command() as available:
                    self.assertFalse(available)
            finally:
                release.set()
            self.jobs.close()
        self.assertEqual(len(held), 1)
        gc.collect()
        self.assertIsNone(held[0]())
        self.reject("DENIED", self.jobs.take, handle)

    def test_ordinary_command_preempts_running_work_without_waiting(self):
        entered, release = Event(), Event()
        checks = []

        def work(stop):
            checks.append(stop)
            entered.set()
            return release.wait(15)

        def query():
            with self.session.command() as available:
                return available

        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                handle = self.jobs.submit(token(), work)
                self.assertTrue(entered.wait(5))
                self.assertFalse(pool.submit(query).result(5))
                self.assertTrue(checks[0]())
                self.reject("BUSY", self.jobs.submit, token(), work)
                self.reject("DENIED", self.jobs.take, handle)
            finally:
                release.set()

    def test_cancel_cleanup_reserves_slot_without_holding_executor_lock(self):
        entered, release = Event(), Event()
        old = self.complete(lambda stop: 1)
        revoke = self.session._camera.cancel

        def pause():
            entered.set()
            if not release.wait(15):
                raise AssertionError("cleanup gate not released")
            revoke()

        with patch.object(self.session._camera, "cancel", pause), ThreadPoolExecutor(max_workers=2) as pool:
            try:
                cancelling = pool.submit(self.jobs.cancel, old)
                self.assertTrue(entered.wait(5))
                competing = pool.submit(self.jobs.submit, token(), lambda stop: 2)
                self.reject("BUSY", competing.result, 5)
                self.reject("DENIED", self.jobs.take, old)
                self.assertFalse(cancelling.done())
            finally:
                release.set()
            cancelling.result(5)
        new = self.complete(lambda stop: 3)
        self.reject("DENIED", self.jobs.cancel, old)
        self.assertEqual(self.jobs.take(new), 3)

    def test_cleanup_can_reenter_session_cancel_without_reopening_slot(self):
        revoke = self.session._camera.cancel
        old = self.complete(lambda stop: 1)
        calls = []

        def reenter():
            calls.append("enter")
            if len(calls) == 1:
                self.session.camera_cancel()
                self.reject("BUSY", self.jobs.submit, token(), lambda stop: 2)
                calls.append("returned")
            revoke()

        with patch.object(self.session._camera, "cancel", reenter):
            self.jobs.cancel(old)
        self.assertIn("returned", calls)
        self.reject("DENIED", self.jobs.take, old)
        self.assertEqual(self.jobs.take(self.complete(lambda stop: 3)), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
