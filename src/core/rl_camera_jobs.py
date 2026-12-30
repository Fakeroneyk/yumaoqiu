"""One task and one exclusive claimant per trusted camera connection.

The pipe reader can request a claim without waiting for source verification.
Only the original holder can make the irreversible delivery decision.
"""
from contextlib import contextmanager
from functools import partial
from threading import Condition, Event, Thread, current_thread
from weakref import ref

from rl_library import LibraryError, argument, valid_id


_CANCELLED = ("DENIED", "cancelled")


class _Claim:
    """Private reply to exactly one claimant. It cannot be copied or reissued."""

    def __init__(self, cv, owner):
        self._cv = cv
        self._owner = owner
        self._done = self._consumed = False
        self._value = self._failure = None

    def __copy__(self):
        raise TypeError("cannot copy a camera claim")

    def __deepcopy__(self, memo):
        raise TypeError("cannot copy a camera claim")

    def _resolve(self, value, failure):
        # Caller holds the executor condition. No callbacks or pipe writes.
        self._value, self._failure = value, failure
        self._done = True
        self._cv.notify_all()

    def result(self, timeout=None):
        with self._cv:
            if current_thread() is self._owner:
                raise LibraryError("BUSY", "busy")
            if not self._cv.wait_for(lambda: self._done, timeout):
                raise TimeoutError("camera claim still pending")
            if self._consumed:
                raise LibraryError("DENIED", "denied")
            self._consumed = True
            value, self._value = self._value, None
        if self._failure is not None:
            raise LibraryError(*self._failure)
        return value


class _Job:
    def __init__(self, work, window, selection):
        self.handle = object()
        self.work = work
        self.window = window
        self.selection = selection
        self.stop = Event()
        self.done = False
        self.entered = False
        self.guard = self.claim = None
        self.result = self.failure = None


def _abandoned(executor_ref, _):
    executor = executor_ref()
    if executor is not None:
        executor._stop()


class CameraJobs:
    """The slot stays reserved during startup, execution, validation and cleanup."""

    def __init__(self, session, problem):
        self._session = ref(session, partial(_abandoned, ref(self)))
        self._problem = problem
        self._cv = Condition()
        self._closed = False
        self._thread = self._starter = None
        self._slot = self._running = self._cleaner = None
        self._commands = 0
        self._issued = set()

    def __copy__(self):
        raise TypeError("cannot copy a camera executor")

    def __deepcopy__(self, memo):
        raise TypeError("cannot copy a camera executor")

    def submit(self, number, work, *, window=None, selection=None):
        argument(type(number) is str and valid_id(number) and callable(work))
        argument(window is None or type(window) is object)
        argument(selection is None or (window is not None and type(selection) is object
                                       and selection is not window))
        session = self._session()
        job = _Job(work, window, selection)
        with self._cv:
            if self._closed or session is None or session.closed or number in self._issued:
                raise LibraryError("DENIED", "denied")
            if (self._slot is not None or self._starter is not None or self._commands
                    or self._cleaner is not None or session.busy):
                raise LibraryError("BUSY", "busy")
            self._issued.add(number)
            self._slot = job
            if self._thread is not None:
                self._cv.notify_all()
                return job.handle
            self._starter = current_thread()
        self._start(session, job)
        return job.handle

    def _start(self, session, job):
        # A failing start can already have launched a thread. Keep it gated.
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
            accepted = not (failed or self._closed or session.closed or job.stop.is_set())
            if accepted:
                self._thread = thread
                self._starter = None
                self._cv.notify_all()
        if permit is not None:
            permit.set()
        if accepted:
            return
        if thread is not None and thread.ident is not None:
            thread.join()
        with self._cv:
            self._slot = self._starter = None
            self._cv.notify_all()
        if failed:
            raise LibraryError("UNAVAILABLE", "archive")
        raise LibraryError(*_CANCELLED)

    def _runnable(self):
        job = self._slot
        return self._closed or (job is not None and not job.stop.is_set()
                                and (not job.done or job.claim is not None))

    def _run(self, permit):
        permit.wait()
        while True:
            with self._cv:
                if self._thread is not current_thread():
                    return
                self._cv.wait_for(self._runnable)
                if self._closed:
                    return
                job = self._running = self._slot
            self._perform(job)
            with self._cv:
                if self._running is job:
                    self._running = None
                    if job.stop.is_set() or self._closed:
                        self._discard(job)
                    elif job.claim is not None:
                        # A successful camera delivery resolves inside the
                        # archive handoff. The only remaining case is failure.
                        self._slot = None
                        job.claim._resolve(None, job.failure or _CANCELLED)
                    else:
                        job.done = True
                    self._cv.notify_all()
            del job

    def _perform(self, job):
        session = self._session()
        if session is None or session.closed or job.stop.is_set():
            job.failure = _CANCELLED
            return
        try:
            if job.claim is not None:
                session._camera.deliver(session, job)
            else:
                work, job.work = job.work, None
                job.result = work(job.stop.is_set)
                if job.entered and job.guard is None:
                    raise LibraryError(*_CANCELLED)
        except BaseException as exc:
            try:
                session.camera_cancel(_failed=job)
            except BaseException:
                self._stop()
                return
            job.result = job.guard = None
            job.failure = ("UNAVAILABLE", "archive")
            try:
                if isinstance(exc, (LibraryError, OSError)):
                    problem = self._problem(None, exc)
                    code, hint = problem["error"], problem["hint"]
                    if type(code) is str and type(hint) is str:
                        job.failure = (code, hint)
            except BaseException:
                # Never retain a traceback or trust a broken error property.
                pass

    def enter(self, *, supported, final=None):
        """Called under the session lock, before any camera operation."""
        with self._cv:
            job = self._running
            if current_thread() is not self._thread:
                if self._slot is not None or self._cleaner is not None or self._commands:
                    raise LibraryError("BUSY", "busy")
                return None
            if job is None or self._closed or job.stop.is_set() or not supported:
                raise LibraryError("DENIED", "denied")
            if final is not None:
                if job is not final or job.claim is None:
                    raise LibraryError("DENIED", "denied")
            elif job.entered or job.claim is not None:
                raise LibraryError("BUSY", "busy")
            job.entered = True
            return job

    @contextmanager
    def handoff(self, job):
        # Lock order: archive, camera session, executor. The protected region
        # contains only the mark and local ownership changes. Cancellation
        # either wins first, or no longer has a slot it could revoke.
        with self._cv:
            session = self._session()
            if (self._closed or session is None or session.closed or job.stop.is_set()
                    or job is not self._running or job is not self._slot or job.claim is None):
                raise LibraryError(*_CANCELLED)
            yield
            self._slot = self._running = None
            job.claim._resolve(job.result, job.failure)

    def _check(self, handle, window, selection, *, cancelling=False):
        job = self._slot
        if (self._closed or job is None or handle is not job.handle or job.stop.is_set()
                or job.window is not window or job.selection is not selection
                or (job.claim is not None and not cancelling)):
            raise LibraryError("DENIED", "denied")
        if not cancelling and current_thread() is self._thread:
            raise LibraryError("BUSY", "busy")
        return job

    def ready(self, handle, timeout=0, *, window=None, selection=None):
        with self._cv:
            job = self._check(handle, window, selection)
            if not job.done and timeout != 0:
                self._cv.wait_for(lambda: job.done or job.stop.is_set(), timeout)
            return self._check(handle, window, selection).done

    def claim(self, handle, *, window=None, selection=None):
        with self._cv:
            job = self._check(handle, window, selection)
            if not job.done:
                raise LibraryError("BUSY", "busy")
            claim = job.claim = _Claim(self._cv, self._thread)
            if job.guard is None:
                # No camera evidence: plain work or an already retired error.
                self._slot = None
                claim._resolve(job.result, job.failure)
            else:
                self._cv.notify_all()
        return claim

    def take(self, handle, *, window=None, selection=None):
        return self.claim(handle, window=window, selection=selection).result()

    def _discard(self, job):
        if job is not None:
            job.stop.set()
            if job is not self._running:
                self._slot = None
                if job.claim is not None:
                    job.claim._resolve(None, _CANCELLED)
            self._cv.notify_all()

    def cancel(self, handle, *, window=None, selection=None):
        self._revoke((handle, window, selection))

    def _revoke(self, target=None, *, failed=None):
        with self._cv:
            job = self._slot
            if target is not None:
                self._check(*target, cancelling=True)
            if failed is None:
                self._discard(job)
            elif failed is not self._running or current_thread() is not self._thread:
                raise LibraryError("DENIED", "denied")
            if self._cleaner is not None:
                return False
            self._cleaner = current_thread()
            available = self._running is None and self._starter is None
        try:
            session = self._session()
            if session is not None:
                session._camera.cancel()
        except BaseException:
            self._stop()
            raise
        finally:
            with self._cv:
                self._cleaner = None
                self._cv.notify_all()
        return available

    @contextmanager
    def command(self):
        with self._cv:
            self._commands += 1
        try:
            yield self._revoke()
        finally:
            with self._cv:
                self._commands -= 1

    def _stop(self):
        with self._cv:
            first = not self._closed
            self._closed = True
            job = self._slot
            self._discard(job)
            self._cv.notify_all()
        return first

    def close(self):
        here = current_thread()
        first = self._stop()
        session = self._session()
        if first and session is not None and not session.closed:
            session.camera_cancel()
        with self._cv:
            if here in (self._thread, self._starter, self._cleaner):
                return
            self._cv.wait_for(lambda: self._starter is None and self._cleaner is None)
            thread = self._thread
        if thread is not None:
            thread.join()
