"""TEST-248. Exercise the real owner thread on both sides of Thread.start."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event, Thread, current_thread
import unittest
from unittest.mock import patch

from test_transactions import LibraryError, token
from rl_imports import ImportSession


class ExecutorStart(unittest.TestCase):
    def setUp(self):
        self.threads = []
        self.calls = []
        self.mode = None
        self.entered, self.release, self.closing = Event(), Event(), Event()
        case = self

        class Owner(Thread):
            def run(self):
                case.entered.set()
                super().run()

            def start(self):
                case.threads.append(self)
                if case.mode == "before":
                    raise RuntimeError("before start")
                super().start()
                if not case.entered.wait(5):
                    raise AssertionError("owner did not enter run")
                if case.mode == "after":
                    raise RuntimeError("after start")
                if case.mode == "pause" and not case.release.wait(15):
                    raise AssertionError("start gate not released")

        class Session(ImportSession):
            def __setattr__(self, name, value):
                super().__setattr__(name, value)
                if name == "closed" and value is True:
                    case.closing.set()

        self.enterContext(patch("rl_camera_jobs.Thread", Owner))
        self.session = self.enterContext(closing(Session(object())))
        self.jobs = self.session.camera_jobs
        self.assertEqual(self.threads, [])

    def work(self, cancelled):
        self.calls.append(current_thread())
        return cancelled()

    def reject(self, code, fn, *args):
        with self.assertRaises(LibraryError) as cm:
            fn(*args)
        self.assertEqual(cm.exception.code, code)
        return cm.exception.hint

    def receive(self, handle):
        self.assertTrue(self.jobs.ready(handle, timeout=5))
        self.assertIs(self.jobs.take(handle), False)

    def test_close_without_start(self):
        self.session.close()
        self.jobs.close()
        self.reject("DENIED", self.jobs.submit, token(), self.work)
        self.assertEqual(self.threads, [])

    def test_close_after_idle(self):
        for _ in range(2):
            self.receive(self.jobs.submit(token(), self.work))
        owner, = self.threads
        self.assertEqual(self.calls, [owner, owner])
        self.assertTrue(owner.is_alive())
        self.jobs.close()
        self.assertFalse(owner.is_alive())
        self.jobs.close()
        self.reject("DENIED", self.jobs.submit, token(), self.work)

    def failed_start(self, mode):
        self.mode = mode
        self.assertEqual(self.reject("UNAVAILABLE", self.jobs.submit, token(), self.work), "archive")
        failed, = self.threads
        self.assertEqual(self.entered.is_set(), mode == "after")
        self.assertFalse(failed.is_alive())
        self.assertEqual(self.calls, [])
        self.mode = None
        self.entered.clear()
        self.receive(self.jobs.submit(token(), self.work))
        self.assertEqual(len(self.threads), 2)
        self.assertEqual(self.calls, self.threads[1:])
        self.session.close()
        self.assertFalse(self.threads[1].is_alive())

    def test_start_gate_allocation_failure_releases_slot(self):
        # The task's stop signal exists, but allocating the launch gate fails.
        with patch("rl_camera_jobs.Event", side_effect=[Event(), MemoryError()]):
            self.reject("UNAVAILABLE", self.jobs.submit, token(), self.work)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.threads, [])
        self.receive(self.jobs.submit(token(), self.work))
        self.assertEqual(self.calls, self.threads)

    def test_start_failed_before_launch(self):
        self.failed_start("before")

    def test_start_failed_after_launch(self):
        self.failed_start("after")

    def test_starting_occupies_only_slot(self):
        self.mode = "pause"
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.jobs.submit, token(), self.work)
            try:
                self.assertTrue(self.entered.wait(5))
                second = pool.submit(self.jobs.submit, token(), self.work)
                self.reject("BUSY", second.result, 5)
                self.assertFalse(first.done())
                self.assertEqual(self.calls, [])
            finally:
                self.release.set()
            self.receive(first.result(5))
        self.assertEqual(len(self.threads), 1)
        self.assertEqual(self.calls, self.threads)

    def test_close_during_start(self):
        self.mode = "pause"
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.jobs.submit, token(), self.work)
            try:
                self.assertTrue(self.entered.wait(5))
                shutdown = pool.submit(self.session.close)
                self.assertTrue(self.closing.wait(5))
                self.assertEqual(self.calls, [])
            finally:
                self.release.set()
            shutdown.result(5)
            owner, = self.threads
            self.assertFalse(owner.is_alive())
            try:
                handle = first.result(5)
            except LibraryError as exc:
                self.assertEqual(exc.code, "DENIED")
            else:
                self.reject("DENIED", self.jobs.take, handle)
        self.assertEqual(self.calls, [])
        self.reject("DENIED", self.jobs.submit, token(), self.work)
