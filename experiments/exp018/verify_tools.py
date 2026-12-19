"""EXP-018. Compare paired file verification without executing the verified files."""
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import threading
from time import perf_counter_ns, thread_time_ns

import rl_files as files
import rl_media as media
from rl_session import tools


NAMES = ("ffprobe.exe", "ffmpeg.exe")
PINS = tools._PINS
BLOCK = 1 << 20
_LOCAL = threading.local()


@dataclass(frozen=True, slots=True)
class Reading:
    size: int
    sha256: str
    start: int
    end: int
    cpu_ns: int


def _invalid():
    raise media.IngestError("UNAVAILABLE", "tool")


def _digest(stream, size, expected, check):
    """One owner per stream. A short read is not necessarily EOF."""
    start = perf_counter_ns()
    cpu = thread_time_ns()
    total = 0
    state = hashlib.sha256()
    view = memoryview(bytearray(BLOCK))
    while True:
        media._stop(check)
        n = stream.readinto(view)
        media._stop(check)
        if type(n) is not int or not 0 <= n <= BLOCK or total + n > size:
            _invalid()
        if n == 0:
            break
        state.update(view[:n])
        total += n
    actual = state.hexdigest()
    if total <= 0 or total != size or actual != expected:
        _invalid()
    return Reading(total, actual, start, perf_counter_ns(), thread_time_ns() - cpu)


class _Pair:
    """The first reporter signals both workers. Only the owner polls the caller."""

    def __init__(self):
        self.lock = threading.Lock()
        self.failed = threading.Event()
        self.finished = (threading.Event(), threading.Event())
        self.first = None
        self.results = [None, None]

    def fail(self, error):
        with self.lock:
            if self.first is None:
                self.first = error
                self.failed.set()

    def work(self, slot, request):
        try:
            self.results[slot] = _digest(*request, self.failed.is_set)
        except BaseException as error:
            self.fail(error)
        finally:
            self.finished[slot].set()

    def _reap(self, slot, worker):
        # An interrupted join may change the Thread object's state while the
        # target still owns the stream. Wait for an independent completion
        # signal, then join. Neither wait may supersede an earlier failure.
        finished = self.finished[slot]
        while True:
            try:
                finished.wait()
                worker.join()
                return
            except BaseException as error:
                self.fail(error)
                if finished.is_set() and worker not in threading.enumerate():
                    return

    def read(self, requests, check):
        workers = []
        try:
            for slot, request in enumerate(requests):
                if self.failed.is_set():
                    break
                check()
                worker = threading.Thread(target=self.work, args=(slot, request),
                                          name="rl-verify-" + str(slot), daemon=False)
                # Keep the reference even if a start hook raises after launch.
                workers.append(worker)
                worker.start()
            while not self.failed.is_set() and not all(e.is_set() for e in self.finished):
                check()
                self.failed.wait(0.005)
        except BaseException as error:
            self.fail(error)
        finally:
            for slot, worker in enumerate(workers):
                # Thread.start can be interrupted after submitting the thread
                # but before the bootstrap publishes its ident. CPython 3.12
                # includes those pending threads in enumerate().
                if worker.ident is not None or worker in threading.enumerate():
                    self._reap(slot, worker)
        if self.first is not None:
            raise self.first
        if len(workers) != 2 or any(type(r) is not Reading for r in self.results):
            _invalid()
        return tuple(self.results)


def _hold(stack, directory):
    try:
        files.require_local(directory)
        for parent in (*reversed(directory.parents), directory):
            if parent != Path(directory.anchor):
                stack.enter_context(files.pin(parent))
        requests = []
        for name, expected in zip(NAMES, PINS, strict=True):
            owner = stack.enter_context(ExitStack())
            stream = owner.enter_context(files._file(directory / name))
            size = os.fstat(stream.fileno()).st_size
            if not size:
                _invalid()
            requests.append((stream, size, expected))
        return tuple(requests)
    except (OSError, files.UnsafePath):
        _invalid()


class _Owned:
    """Reject cross-thread calls before they can advance or close the generator."""

    def __init__(self, context):
        self._owner = threading.current_thread()
        self._context = context

    def _check(self):
        if self._owner is not threading.current_thread():
            raise media.IngestError("BUSY", "busy")

    def __enter__(self):
        self._check()
        return self._context.__enter__()

    def __exit__(self, *args):
        self._check()
        return self._context.__exit__(*args)


def prepared(cancelled, *, parallel=True):
    return _Owned(_prepared(cancelled, parallel))


@contextmanager
def _prepared(cancelled, parallel):
    """Yield only immutable measurements. No binary paths or tool leases escape."""
    if getattr(_LOCAL, "active", False):
        raise media.IngestError("BUSY", "busy")
    media._require(callable(cancelled) and type(parallel) is bool)
    guard = tools._Tools(cancelled)
    stack = ExitStack()
    _LOCAL.active = True
    try:
        guard._check()
        requests = _hold(stack, guard._directory)
        guard._check()
        if parallel:
            result = _Pair().read(requests, guard._check)
        else:
            result = tuple(_digest(*item, guard._check) for item in requests)
        guard._check()
        for reading, (_, size, expected) in zip(result, requests, strict=True):
            if (type(reading) is not Reading or type(reading.size) is not int
                    or reading.size != size or reading.sha256 != expected):
                _invalid()
        yield result
    except BaseException:
        with suppress(OSError, RuntimeError):
            stack.close()
        raise
    else:
        stack.close()
    finally:
        _LOCAL.active = False
