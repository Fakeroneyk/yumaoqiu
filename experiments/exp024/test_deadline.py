"""EXP-024. Controlled clocks and byte streams only, no children or media."""
from concurrent.futures import ThreadPoolExecutor
import io
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "components"), str(ROOT / "src/core")]
from rl_session import tools
from deadline import Deadline, read_rgb


class Clock:
    now = 0

    def __call__(self):
        return self.now


class ExistingOutput(unittest.TestCase):
    def test_binary_reads_do_not_refresh_the_existing_line_timer(self):
        clock = Clock()
        controlled = SimpleNamespace(monotonic=clock)
        with patch.object(tools, "time", controlled), patch.object(tools.media, "time", controlled):
            binary, lines = tools._Output(), tools._Output()
            binary.channel = io.BytesIO(b"abcdef")
            lines.channel = io.BytesIO(b"a\nc\ne\n")
            for now, data in ((40, b"ab"), (80, b"cd"), (120, b"ef")):
                clock.now = now
                self.assertEqual(binary.read(2), data)
                self.assertEqual(lines.readline(2), data[:1] + b"\n")
                self.assertEqual((binary.progress, lines.progress), (0, now))
                lines.check_deadlines()
                if now < 120:
                    binary.check_deadlines()
            with self.assertRaises(tools.IngestError) as caught:
                binary.check_deadlines()
            self.assertEqual((caught.exception.code, caught.exception.hint), ("UNAVAILABLE", "timeout"))


class Pieces(io.RawIOBase):
    """One physical read advances the controlled clock to the next arrival."""
    def __init__(self, clock, arrivals):
        super().__init__()
        self.clock = clock
        self.arrivals = iter(arrivals)

    def readable(self):
        return True

    def readinto(self, output):
        self.clock.now, data = next(self.arrivals)
        output[:len(data)] = data
        return len(data)


class TwoFrames(io.RawIOBase):
    """Simulate a short first read while all of the next frame is available."""
    size = 172800

    def __init__(self, first):
        self.first = first
        self.input = io.BytesIO(b"A"*self.size + b"B"*self.size)
        self.requests = []

    def readable(self):
        return True

    def readinto(self, output):
        self.requests.append(len(output))
        limit = self.first if len(self.requests) == 1 else len(output)
        return self.input.readinto(memoryview(output)[:limit])


class Timing(unittest.TestCase):
    def test_idle_boundary_and_latch(self):
        clock = Clock()
        deadline = Deadline(clock)
        clock.now = 119
        deadline.check()
        deadline.progress(0)
        clock.now = 120
        self.assertRaises(TimeoutError, deadline.check)
        clock.now = 0
        self.assertRaises(TimeoutError, deadline.progress, 1)
        self.assertRaises(TimeoutError, deadline.check)

    def test_late_arrival_cannot_restore_readiness(self):
        for when in (120, 121):
            clock = Clock()
            deadline = Deadline(clock)
            clock.now = when
            self.assertRaises(TimeoutError, deadline.progress, 1)
            self.assertRaises(TimeoutError, deadline.check)

    def test_total_is_fixed_while_active(self):
        clock = Clock()
        clock.now = 7
        deadline = Deadline(clock)
        for offset in range(60, 21600, 60):
            clock.now = 7 + offset
            deadline.progress(1)
        clock.now = 7 + 21600
        self.assertRaises(TimeoutError, deadline.progress, 1)
        self.assertRaises(TimeoutError, deadline.check)

    def test_fractional_limits(self):
        clock = Clock()
        clock.now = 5
        deadline = Deadline(clock, idle=0.35, total=2)
        clock.now = 5.34
        deadline.check()
        clock.now = 5.35
        self.assertRaises(TimeoutError, deadline.check)

    def test_invalid_clock_or_limit(self):
        self.assertRaises(ValueError, Deadline, None)
        for value in (False, True, "1", None, -1, float("nan"), float("inf"), float("-inf")):
            clock = Clock()
            deadline = Deadline(clock)
            clock.now = value
            self.assertRaises(ValueError, deadline.check)
            self.assertRaises(ValueError, Deadline, clock)
            self.assertRaises(ValueError, Deadline, idle=value)
            self.assertRaises(ValueError, Deadline, total=value)
        self.assertRaises(ValueError, Deadline, idle=0)
        self.assertRaises(ValueError, Deadline, total=0)
        clock = Clock()
        deadline = Deadline(clock)
        clock.now = 3
        deadline.progress(2)
        clock.now = 5
        deadline.check()
        clock.now = 4  # After the last payload, but before a monitor sample.
        self.assertRaises(ValueError, deadline.progress, 2)

    def test_invalid_count_does_not_buy_time(self):
        clock = Clock()
        deadline = Deadline(clock)
        clock.now = 119
        for count in (True, False, -1, None, 1.0, "1"):
            self.assertRaises(ValueError, deadline.progress, count)
        clock.now = 120
        self.assertRaises(TimeoutError, deadline.check)


class FrameRead(unittest.TestCase):
    def test_buffered_last_byte_prefetch_and_rejection(self):
        raw = TwoFrames(172799)
        with io.BufferedReader(raw, buffer_size=8192) as pipe:
            # Reproduce the old two-call pattern. The second request for one
            # byte fetches a further 8191 bytes that belong to frame B.
            with memoryview(bytearray(raw.size)) as data:
                self.assertEqual(pipe.readinto1(data), 172799)
                self.assertEqual(pipe.readinto1(data[172799:]), 1)
            self.assertEqual(raw.input.tell(), 180991)
        raw = TwoFrames(172799)
        with io.BufferedReader(raw, buffer_size=8192) as pipe:
            self.assertRaises(ValueError, read_rgb, pipe, raw.size, Deadline())
            self.assertEqual(raw.input.tell(), 0)
        self.assertRaises(ValueError, read_rgb, SimpleNamespace(readinto=lambda _: 1), 1, Deadline())

    def test_short_raw_read_stops_at_frame_boundary(self):
        for first in (172799, 168704, 168000, 8192, 4096):
            with self.subTest(first=first), TwoFrames(first) as raw:
                deadline = Deadline()
                with patch.object(deadline, "progress", wraps=deadline.progress) as track:
                    self.assertEqual(read_rgb(raw, raw.size, deadline), b"A"*raw.size)
                    self.assertEqual([c.args[0] for c in track.call_args_list], [first, raw.size-first])
                self.assertEqual(raw.requests, [raw.size, raw.size-first])
                self.assertEqual(raw.input.tell(), raw.size)
                self.assertEqual(read_rgb(raw, raw.size, deadline), b"B"*raw.size)
                self.assertEqual(raw.input.tell(), 2*raw.size)

    def test_short_reads_advance_within_one_frame(self):
        clock = Clock()
        deadline = Deadline(clock)
        arrivals = [(40, b"a"), (80, b"bc"), (120, b"def"), (170, b"gh")]
        with Pieces(clock, arrivals) as pipe:
            with patch.object(deadline, "progress", wraps=deadline.progress) as track:
                view = read_rgb(pipe, 8, deadline)
                self.assertEqual([c.args[0] for c in track.call_args_list if c.args[0]], [1, 2, 3, 2])
        self.assertEqual(view, b"abcdefgh")
        clock.now = 289
        deadline.check()
        clock.now = 290
        self.assertRaises(TimeoutError, deadline.check)

    def test_one_fixed_buffer_and_no_overread(self):
        class Pipe(io.BytesIO):
            def readinto(self, target):
                buffers.append(target.obj)
                return super().readinto(target[:8192])

        buffers = []
        data = bytes(range(256))*675
        with Pipe(data + b"more") as pipe:
            view = read_rgb(pipe, len(data), Deadline())
            self.assertEqual(pipe.read(), b"more")
        self.assertIs(type(view), memoryview)
        self.assertTrue(view.readonly)
        self.assertIs(type(view.obj), bytearray)
        self.assertGreater(len(buffers), 1)
        self.assertTrue(all(obj is view.obj for obj in buffers))
        self.assertEqual(len(view.obj), len(data))
        self.assertEqual(view, data)
        with self.assertRaises(TypeError):
            view[0] = 0

    def test_truncation_and_late_eof(self):
        for end, error in ((120, ValueError), (125, TimeoutError)):
            clock = Clock()
            deadline = Deadline(clock)
            with Pieces(clock, [(5, b"ab"), (end, b"")]) as pipe:
                self.assertRaises(error, read_rgb, pipe, 3, deadline)
            clock.now = 125
            self.assertRaises(TimeoutError, deadline.check)
        self.assertRaises(ValueError, read_rgb, io.BytesIO(), 1, Deadline())

    def test_reject_bad_lengths_and_counts(self):
        for size in (0, -2, True, False, None, 1.0, "1", 172801, 1 << 63):
            with io.BytesIO(b"abc") as pipe:
                self.assertRaises(ValueError, read_rgb, pipe, size, Deadline())
                self.assertEqual(pipe.tell(), 0)
        for value in (-1, None, 1.0, True, 4):
            with io.BytesIO() as pipe, patch.object(pipe, "readinto", return_value=value) as read:
                self.assertRaises(ValueError, read_rgb, pipe, 3, Deadline())
                read.assert_called_once()

    def test_monitor_can_expire_a_blocked_read(self):
        started, release = Event(), Event()

        class Blocked(io.BytesIO):
            def readinto(self, output):
                started.set()
                if not release.wait(5):
                    raise AssertionError("stalled monitor")
                return super().readinto(output)

        clock = Clock()
        deadline = Deadline(clock)
        with Blocked(b"abc") as pipe, ThreadPoolExecutor(max_workers=2) as workers:
            reader = workers.submit(read_rgb, pipe, 3, deadline)
            try:
                self.assertTrue(started.wait(2))
                clock.now = 120
                monitor = workers.submit(deadline.check)
                self.assertIs(type(monitor.exception(timeout=2)), TimeoutError)
            finally:
                release.set()
            self.assertIs(type(reader.exception(timeout=2)), TimeoutError)

    def test_preexpired_and_interrupted_pipe(self):
        clock = Clock()
        deadline = Deadline(clock)
        clock.now = 120
        with io.BytesIO(b"late") as pipe:
            self.assertRaises(TimeoutError, read_rgb, pipe, 4, deadline)
            self.assertEqual(pipe.tell(), 0)

        def interrupted(_):
            clock.now += 119
            raise InterruptedError()

        deadline = Deadline(clock)
        with io.BytesIO() as pipe, patch.object(pipe, "readinto", side_effect=interrupted):
            self.assertRaises(InterruptedError, read_rgb, pipe, 2, deadline)
        clock.now += 1
        self.assertRaises(TimeoutError, deadline.check)
