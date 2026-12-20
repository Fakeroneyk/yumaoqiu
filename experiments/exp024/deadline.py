"""EXP-024 only. Count RGB stdout progress, never diagnostics or frame metadata."""
import io
import math
import threading
import time


_MAX_BYTES = 320 * 180 * 3


def _seconds(value):
    if type(value) in (int, float) and value >= 0:
        try:
            if math.isfinite(value):
                return value
        except OverflowError:
            pass
    raise ValueError("invalid seconds")


class Deadline:
    """One timer per stream, shared between the RGB reader and its monitor."""

    def __init__(self, clock=time.monotonic, idle=120, total=21600):
        if not callable(clock) or not _seconds(idle) or not _seconds(total):
            raise ValueError("clock and positive limits required")
        self._clock = clock
        self._idle = idle
        self._lock = threading.Lock()
        self._last = _seconds(clock())
        self._idle_end = self._last + idle
        self._end = self._last + total
        self._expired = False

    def check(self):
        self._observe(False)

    def progress(self, count):
        if type(count) is not int or count < 0:
            raise ValueError("invalid byte count")
        self._observe(count > 0)

    def _observe(self, active):
        # Sample under the same lock as the update. A late read must never
        # undo a timeout already detected by the monitor or by the read itself.
        with self._lock:
            if self._expired:
                raise TimeoutError("RGB deadline")
            now = _seconds(self._clock())
            if now < self._last:
                raise ValueError("clock reversed")
            self._last = now
            if now >= self._idle_end or now >= self._end:
                self._expired = True
                raise TimeoutError("RGB deadline")
            if active:
                self._idle_end = now + self._idle


def read_rgb(pipe, size, deadline):
    """Read one bounded payload. The owner monitors and terminates stalled I/O."""
    # Even readinto1() on BufferedReader may prefetch part of the next frame.
    # The caller must use the raw pipe from its first byte through EOF.
    if not isinstance(pipe, (io.RawIOBase, io.BytesIO)):
        raise ValueError("unbuffered RGB input required")
    if type(size) is not int or not 0 < size <= _MAX_BYTES:
        raise ValueError("RGB allocation size")
    with memoryview(bytearray(size)) as frame:
        offset = 0
        while offset < size:
            deadline.check()
            with frame[offset:] as target:
                count = pipe.readinto(target)
            if type(count) is not int or not 0 <= count <= size - offset:
                raise ValueError("invalid RGB read count")
            deadline.progress(count)
            if not count:
                raise ValueError("truncated RGB payload")
            offset += count
        return frame.toreadonly()
