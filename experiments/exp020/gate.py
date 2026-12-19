"""EXP-020. Borrow the two verified programs only while EXP-018 holds both locks."""
from contextlib import ExitStack, contextmanager, suppress
import threading
from time import perf_counter_ns

from experiments.exp020.run import h, suite
from experiments.exp018 import run as holding, verify_tools as pair
from rl_session import tools
import rl_ingest as ingest


_DIRECTORY = suite.ROOT / "out/app" / suite.BUILD / "core/media"
_NAMES = ("ffprobe.exe", "ffmpeg.exe")
_PINS = tuple(h.fixture.PINS[k] for k in _NAMES)
_SIZES = tuple(holding.SIZES[k] for k in _NAMES)


def _verify(ok):
    if not ok:
        raise h.media.IngestError("UNAVAILABLE", "tool")


def _busy():
    raise h.media.IngestError("BUSY", "busy")


class _Guard(tools._Tools):
    """Use the original runner. Check both sides of every cancellation hook."""

    checking = False

    def tool(self, name, cancelled):
        # Reject before __exit__ can unwind the underlying generator's busy
        # flag, including when another thread supplies an exception.
        if threading.current_thread() is not self._owner:
            _busy()
        return pair._Owned(super().tool(name, cancelled))

    def _configured(self):
        _verify(type(self._directory) is type(_DIRECTORY)
                and str(self._directory) == str(_DIRECTORY)
                and pair.NAMES == tools._NAMES == _NAMES
                and pair.PINS == tools._PINS == _PINS)
        super()._configured()
        _verify(all(type(self._table.get(k)) is str for k in _NAMES))

    def _check(self, cancelled=None):
        if self.checking or threading.current_thread() is not self._owner:
            _busy()
        self.checking = True
        try:
            return super()._check(cancelled)
        finally:
            self.checking = False


def _readings(rows, begin, ready):
    _verify(type(rows) is tuple and len(rows) == 2)
    for row, size, pin in zip(rows, _SIZES, _PINS, strict=True):
        try:
            _verify(type(row) is pair.Reading and type(row.size) is int and row.size == size
                    and type(row.sha256) is str and row.sha256 == pin
                    and type(row.start) is type(row.end) is type(row.cpu_ns) is int
                    and begin <= row.start < row.end <= ready
                    and 0 <= row.cpu_ns <= row.end - row.start + 32_000_000)
        except AttributeError:
            raise h.media.IngestError("UNAVAILABLE", "tool") from None


@contextmanager
def _locked(guard):
    h.media._require(callable(guard._cancelled))
    if threading.current_thread() is not threading.main_thread() or getattr(pair._LOCAL, "active", False):
        _busy()
    guard._configured()
    stack = ExitStack()
    try:
        # Keep the stack outside the interrupt barrier. A deferred interrupt
        # can be raised *after* both workers have returned and the pins moved.
        with holding._defer_interrupt():
            begin = perf_counter_ns()
            rows = stack.enter_context(pair.prepared(guard._check))
            _readings(rows, begin, perf_counter_ns())
        guard._check()
        guard._executables.update({name: guard._directory / name for name in _NAMES})
        yield guard
    except BaseException:
        guard._executables.clear()
        # A second failure during unwinding must not supersede the first.
        with suppress(BaseException):
            stack.close()
        raise
    else:
        guard._executables.clear()
        with ingest._translate():
            stack.close()


class _Lease(pair._Owned):
    """Reject an early exit before it can advance the generator or release a pin."""

    def __init__(self, cancelled):
        self._guard = _Guard(cancelled)
        self._state = "new"
        super().__init__(_locked(self._guard))

    def __enter__(self):
        self._check()
        if self._state != "new":
            _busy()
        self._state = "entering"
        guard = super().__enter__()
        self._state = "active"
        return guard

    def __exit__(self, *args):
        self._check()
        if self._state != "active" or self._guard.checking or self._guard._busy:
            _busy()
        self._state = "closed"
        return super().__exit__(*args)


def locked(cancelled):
    return _Lease(cancelled)
