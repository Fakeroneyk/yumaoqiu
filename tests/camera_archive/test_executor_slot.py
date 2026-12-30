"""TEST-248. A trusted camera connection has exactly one outstanding task."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import copy, deepcopy
import gc
from threading import Barrier, Event, current_thread
import unittest
from unittest.mock import patch
from weakref import ref

from test_transactions import LibraryError, token
from rl_imports import ImportSession


class Image:
    pass


class Slot(unittest.TestCase):
    def setUp(self):
        self.session = self.enterContext(closing(ImportSession(object())))
        self.jobs = self.session.camera_jobs

    def reject(self, code, func, *args):
        with self.assertRaises(LibraryError) as caught:
            func(*args)
        self.assertEqual(caught.exception.code, code)

    def collect(self, handle):
        self.assertTrue(self.jobs.ready(handle, 10))
        return self.jobs.take(handle)

    def test_identity_and_replay(self):
        class Derived(str):
            pass

        submit = self.jobs.submit
        for key in ("a" * 31, "a" * 33, "B" * 32, "0" * 32 + "\n", None, 1, Derived(token())):
            self.reject("INVALID", submit, key, lambda stop: None)
        key = token()
        self.reject("INVALID", submit, key, None)
        for duplicate in (copy, deepcopy):
            with self.assertRaises(TypeError):
                duplicate(self.jobs)
        first = submit(key, lambda stop: None)
        self.reject("DENIED", self.jobs.take, key)
        self.assertIsNone(self.collect(first))
        self.reject("DENIED", submit, key, lambda stop: None)
        second = submit(token(), lambda stop: 1)
        for old in (key, first, None):
            self.reject("DENIED", self.jobs.ready, old)
            self.reject("DENIED", self.jobs.take, old)
        self.assertEqual(self.collect(second), 1)

    def test_busy_through_delivery(self):
        entered, release = Event(), Event()

        def work(stop):
            entered.set()
            return release.wait(10) and not stop()

        handle = self.jobs.submit(token(), work)
        try:
            self.assertTrue(entered.wait(5))
            self.assertFalse(self.jobs.ready(handle))
            self.assertFalse(self.jobs.ready(handle, 0.001))
            self.reject("BUSY", self.jobs.take, handle)
            self.reject("BUSY", self.jobs.submit, token(), work)
        finally:
            release.set()
        self.assertTrue(self.jobs.ready(handle, 10))
        self.reject("BUSY", self.jobs.submit, token(), work)
        self.assertTrue(self.jobs.take(handle))
        self.reject("DENIED", self.jobs.take, handle)

    def test_simultaneous_submitters_and_consumers(self):
        for repeat in range(8):
            start, receive = Barrier(2, timeout=5), Barrier(2, timeout=5)

            def submit():
                start.wait()
                try:
                    return self.jobs.submit(token(), lambda stop: current_thread())
                except LibraryError as exc:
                    return exc.code

            def take():
                receive.wait()
                try:
                    return self.jobs.take(handle)
                except LibraryError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as pool:
                sent = [pool.submit(submit) for _ in range(2)]
                attempts = [f.result(10) for f in sent]
                self.assertEqual(attempts.count("BUSY"), 1)
                attempts.remove("BUSY")
                handle, = attempts
                self.assertTrue(self.jobs.ready(handle, 10))
                taken = [pool.submit(take) for _ in range(2)]
                results = [f.result(10) for f in taken]
            self.assertEqual(results.count("DENIED"), 1)
            results.remove("DENIED")
            if not repeat:
                owner, = results
            self.assertIs(results[0], owner)

    def test_holder_cannot_wait_on_itself_or_submit_recursively(self):
        allowed = Event()

        def work(stop):
            if not allowed.wait(5):
                return []
            codes = []
            for fn, args in ((self.jobs.submit, (token(), work)),
                             (self.jobs.ready, (handle, 1)), (self.jobs.take, (handle,))):
                try:
                    fn(*args)
                except LibraryError as exc:
                    codes.append(exc.code)
            return codes

        handle = self.jobs.submit(token(), work)
        allowed.set()
        self.assertEqual(self.collect(handle), ["BUSY"] * 3)

    def test_work_errors_are_detached_and_consumed(self):
        for error, code, hint in (
            (LibraryError("CONFLICT", "changed"), "CONFLICT", "changed"),
            (LibraryError("private", "details"), "UNAVAILABLE", "archive"),
            (RuntimeError("details"), "UNAVAILABLE", "archive"),
            (SystemExit(1), "UNAVAILABLE", "archive"),
        ):
            def fail(stop):
                raise error

            key = token()
            handle = self.jobs.submit(key, fail)
            self.assertTrue(self.jobs.ready(handle, 10))
            self.reject("BUSY", self.jobs.submit, token(), fail)
            with self.assertRaises(LibraryError) as caught:
                self.jobs.take(handle)
            self.assertEqual(caught.exception.args, (code, hint))
            self.assertIsNot(caught.exception, error)
            self.assertIsNone(caught.exception.__context__)
            self.reject("DENIED", self.jobs.take, handle)
            self.reject("DENIED", self.jobs.submit, key, fail)
            self.assertTrue(self.collect(self.jobs.submit(token(), lambda stop: not stop())))

    def test_idle_thread_drops_callables_exceptions_and_pixels(self):
        held = []

        def fail(stop):
            local = Image()
            held.append(ref(local))
            raise RuntimeError(local)

        held.append(ref(fail))
        handle = self.jobs.submit(token(), fail)
        del fail
        self.reject("UNAVAILABLE", self.collect, handle)
        gc.collect()
        self.assertEqual([r() for r in held], [None, None])

        def succeed(stop):
            return Image()

        callback = ref(succeed)
        other = self.jobs.submit(token(), succeed)
        del succeed
        self.assertTrue(self.jobs.ready(other, 10))
        self.assertIsNone(callback())
        image = self.jobs.take(other)
        pixels = ref(image)
        del image
        gc.collect()
        self.assertIsNone(pixels())

    def test_close_discards_ready_result(self):
        references = []

        def work(stop):
            image = Image()
            references.append(ref(image))
            return image

        handle = self.jobs.submit(token(), work)
        self.assertTrue(self.jobs.ready(handle, 10))
        self.assertIsNotNone(references[0]())
        self.session.close()
        self.reject("DENIED", self.jobs.take, handle)
        gc.collect()
        self.assertIsNone(references[0]())

    def test_holder_can_request_close_without_self_join(self):
        exited, observed = Event(), []

        def work(stop):
            try:
                self.session.close()
                observed.append((current_thread(), stop()))
            finally:
                exited.set()

        handle = self.jobs.submit(token(), work)
        self.assertTrue(exited.wait(10))
        self.session.close()
        self.assertEqual(len(observed), 1)
        owner, stopped = observed[0]
        self.assertTrue(stopped)
        self.assertFalse(owner.is_alive())
        self.reject("DENIED", self.jobs.take, handle)

    def test_error_classifier_failure_must_not_strand_the_slot(self):
        class ReadFailed(OSError):
            @property
            def code(self):
                raise RuntimeError("classification failed")

        def fail(stop):
            raise ReadFailed("private details")

        handle = self.jobs.submit(token(), fail)
        self.assertTrue(self.jobs.ready(handle, 3))
        self.reject("UNAVAILABLE", self.jobs.take, handle)
        self.assertTrue(self.collect(self.jobs.submit(token(), lambda stop: not stop())))

    def test_abandoned_idle_connection_stops_the_thread(self):
        other = ImportSession(object())
        jobs = other.camera_jobs
        self.addCleanup(jobs.close)
        handle = jobs.submit(token(), lambda stop: current_thread())
        self.assertTrue(jobs.ready(handle, 5))
        worker = jobs.take(handle)
        weak_session = ref(other)
        del other
        gc.collect()
        self.assertIsNone(weak_session())
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.reject("DENIED", jobs.submit, token(), lambda stop: None)

    def test_failed_cleanup_retires_the_connection_executor(self):
        owner = self.collect(self.jobs.submit(token(), lambda stop: current_thread()))

        def fail(stop):
            raise RuntimeError("work failed")

        with patch.object(self.session, "camera_cancel", side_effect=RuntimeError("cleanup failed")):
            handle = self.jobs.submit(token(), fail)
            self.reject("DENIED", self.jobs.ready, handle, 5)
            self.reject("DENIED", self.jobs.submit, token(), fail)
        self.jobs.close()
        self.assertFalse(owner.is_alive())


if __name__ == "__main__":
    unittest.main(verbosity=2)
