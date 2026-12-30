"""Single owner of trusted camera work for one ImportSession.

No wire operations. Handles identify local submissions, never grants or evidence.
The connection reader owns close; only the holder runs the supplied functions.
"""
from functools import partial
from threading import Condition, Event, Thread, current_thread
from weakref import ref

from rl_library import LibraryError, argument, valid_id


class _Job:
    def __init__(self, work):
        self.handle = object()
        self.work = work
        self.stop = Event()
        self.done = False
        self.result = self.failure = None


def _abandoned(executor_ref, _):
    # A weakref callback may run on the holder itself or during GC. Signal
    # only. Explicit close remains responsible for joining before archive exit.
    executor = executor_ref()
    if executor is not None:
        executor._stop()


class CameraJobs:
    """One slot, including startup and uncollected results. No implicit queue."""

    def __init__(self, session, problem):
        self._session = ref(session, partial(_abandoned, ref(self)))
        self._problem = problem
        self._cv = Condition()
        self._closed = False
        self._thread = self._starter = None
        self._slot = None
        self._issued = set()

    def __copy__(self):
        raise TypeError("cannot copy a camera executor")

    def __deepcopy__(self, memo):
        raise TypeError("cannot copy a camera executor")

    def submit(self, number, work):
        argument(type(number) is str and valid_id(number) and callable(work))
        session = self._session()
        job = _Job(work)
        with self._cv:
            if self._closed or session is None or session.closed or number in self._issued:
                raise LibraryError("DENIED", "denied")
            if self._slot is not None or session.busy:
                raise LibraryError("BUSY", "busy")
            self._issued.add(number)
            self._slot = job
            if self._thread is not None:
                self._cv.notify_all()
                return job.handle
            self._starter = current_thread()
        self._start(session)
        return job.handle

    def _start(self, session):
        # start() may raise even after the target has begun running. Until
        # ownership is published, the new thread must not touch the archive.
        thread = permit = None
        try:
            permit = Event()
            thread = Thread(target=self._run, args=(permit,), name="CameraHolder")
            thread.start()
        except BaseException:
            failed = True
        else:
            failed = False

        with self._cv:
            accepted = not (failed or self._closed or session.closed)
            if accepted:
                self._thread = thread
        if permit is not None:
            permit.set()
        if not accepted and thread is not None and thread.ident is not None:
            thread.join()
        with self._cv:
            if not accepted:
                self._slot = None
            self._starter = None
            self._cv.notify_all()
        if failed:
            raise LibraryError("UNAVAILABLE", "archive")
        if not accepted:
            raise LibraryError("DENIED", "denied")

    def _run(self, permit):
        permit.wait()
        while True:
            with self._cv:
                if self._thread is not current_thread():
                    return
                while not self._closed and (self._slot is None or self._slot.done):
                    self._cv.wait()
                if self._closed:
                    return
                job = self._slot
            self._perform(job)
            with self._cv:
                job.done = True
                self._cv.notify_all()
            # Do not keep a delivered result on the idle thread's stack.
            del job

    def _perform(self, job):
        work, job.work = job.work, None
        session = self._session()
        if session is None or session.closed or job.stop.is_set():
            job.failure = ("DENIED", "cancelled")
            return
        try:
            job.result = work(job.stop.is_set)
        except BaseException as exc:
            # A failed callback may already have opened a ticket or decoded
            # pixels. Revoke before releasing the slot. Never ship a traceback.
            try:
                session.camera_cancel()
            except BaseException:
                # No reuse if cleanup itself failed.
                self._stop()
                return
            job.failure = ("UNAVAILABLE", "archive")
            try:
                if isinstance(exc, (LibraryError, OSError)):
                    problem = self._problem(None, exc)
                    code, hint = problem["error"], problem["hint"]
                    if type(code) is str and type(hint) is str:
                        job.failure = (code, hint)
            except BaseException:
                # Exception attributes may be properties that raise. Publish
                # the safe fallback and leave the owner available for retry.
                pass

    def _check(self, handle):
        job = self._slot
        if self._closed or job is None or handle is not job.handle:
            raise LibraryError("DENIED", "denied")
        if current_thread() is self._thread:
            raise LibraryError("BUSY", "busy")
        return job

    def ready(self, handle, timeout=0):
        with self._cv:
            job = self._check(handle)
            if not job.done and timeout != 0:
                self._cv.wait_for(lambda: self._slot is not job or job.done, timeout)
            return self._check(handle).done

    def take(self, handle):
        with self._cv:
            job = self._check(handle)
            if not job.done:
                raise LibraryError("BUSY", "busy")
            self._slot = None
        if job.failure is not None:
            raise LibraryError(*job.failure)
        result, job.result = job.result, None
        return result

    def _stop(self):
        with self._cv:
            first = not self._closed
            self._closed = True
            job, self._slot = self._slot, None
            self._cv.notify_all()
        if job is not None:
            job.stop.set()
        return first

    def close(self):
        here = current_thread()
        first = self._stop()
        session = self._session()
        if first and session is not None and not session.closed:
            session.camera_cancel()
        with self._cv:
            if here is self._thread or here is self._starter:
                return
            self._cv.wait_for(lambda: self._starter is None)
            thread = self._thread
        if thread is not None:
            thread.join()
