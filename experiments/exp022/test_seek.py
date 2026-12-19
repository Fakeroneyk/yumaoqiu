"""EXP-022 f2-f3. No media, executable or filesystem fixtures."""
from contextlib import ExitStack, contextmanager, nullcontext
from fractions import Fraction
from pathlib import Path
import sys
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp022 import seek
from rl_audio.window import Track, plan
from rl_timeline.index import Timeline


ERROR = seek.media.IngestError
STEP = Fraction(1, 60000)


def timeline(origin=0, anchors=(0, 3, 7, 9, 13)):
    return Timeline("d" * 64, 0, STEP, [(origin + k * 1001, k in anchors, 1001) for k in range(20)])


def sample(index, n=15, track=None):
    return plan(index, index.key_at(n), index.key_at(n + 2), track)


class Options(unittest.TestCase):
    def test_exact(self):
        index = timeline(75000)
        w = sample(index)
        expected = [(13, 1466883), (9, 1400150), (7, 1366783), (0, None)]
        self.assertEqual(list(seek.options(w)), expected)
        frames, end = seek.preview._interval(index, w.first, w.last)
        base = seek.preview._arguments(w, end, frames, (320, 180))
        old = base.copy()
        for n, us in expected:
            args = seek._command(base, us)
            i = args.index("-protocol_whitelist")
            if n:
                self.assertEqual(args[i - 5:i], ["-seek_timestamp", "1", "-ss", str(us) + "us", "-noaccurate_seek"])
                del args[i - 5:i]
            self.assertEqual(args, old)
            self.assertEqual(base, old)

    def test_sequential(self):
        for clock, first in [(0, 0), (0, 2), (-13013, 15), (-95000, 15), (2**62, 15)]:
            self.assertEqual(list(seek.options(sample(timeline(clock), first))), [(0, None)])
        index = timeline()
        for start, status in [(0, "present"), (48000, "empty")]:
            w = sample(index, track=Track(index.fingerprint, 1, 48000, 1, start, 48000))
            self.assertEqual(w.status, status)
            self.assertEqual(list(seek.options(w)), [(0, None)])

    def test_sparse(self):
        self.assertEqual(list(seek.options(sample(timeline(0, (0, 15))))), [(15, 250250), (0, None)])
        self.assertEqual(list(seek.options(sample(timeline(0, (0, 2, 16))))), [(2, 33366), (0, None)])
        self.assertEqual(list(seek.options(sample(timeline(-4000, (0, 2, 9))))), [(9, 83483), (0, None)])

    def test_foreign(self):
        index = timeline()
        first, last = index.key_at(3), index.key_at(7)
        foreign = Timeline("e" * 64, 0, STEP, [(first.pts, True, 1001)])
        for key in (foreign.key_at(0), timeline(1).key_at(3), None):
            with self.assertRaises(ValueError):
                plan(index, key, last, None)
        with self.assertRaises(ValueError):
            plan(index, last, first, None)
        for us in [True, 0, -1, 2**63, 0.5, "1"]:
            with self.assertRaises(ERROR):
                seek._command([], us)


class Diagnostics(unittest.TestCase):
    def test_prefix(self):
        pts = [1001, 2002, 3003]
        full = seek.h.expected_log(pts)
        self.assertEqual(seek.encode._checked(0, 500, full, pts), full)
        for n in (1, 2):
            tail = seek.h.expected_log(pts[n:])
            with self.assertRaises(seek.encode.ShortSeek) as raised:
                seek.encode._checked(0, 500, tail, pts)
            self.assertEqual(raised.exception.missing, n)

    def test_ambiguous_exit(self):
        pts = [1001, 2002, 3003]
        tail = seek.h.expected_log(pts[1:])
        for status, size, log in [(1, 500, tail), (-1, 500, tail), (0, 0, tail), (0, 1 << 27, tail),
                                  (0, 500, b"error\\n" + tail), (0, 500, tail[:-1]), (0, 500, b""),
                                  (0, 500, seek.h.expected_log(pts[:-1])), (0, 500, tail + b"disk full")]:
            with self.subTest(status=status, size=size, log=log), self.assertRaises(ERROR) as caught:
                seek.encode._checked(status, size, log, pts)
            self.assertIs(type(caught.exception), ERROR)
        self.assertEqual(seek.encode._read(BytesIO(b"1234"), 4), b"1234")
        with self.assertRaises(ERROR):
            seek.encode._read(BytesIO(b"12345"), 4)


class Attempts(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.active = False
        self.files = []
        self.index = timeline()
        self.scratch = SimpleNamespace(iterdir=lambda: iter(self.files))
        self.session = SimpleNamespace(
            _tools=SimpleNamespace(tool=None), _track=None, _video=SimpleNamespace(index=self.index),
            _size=(320, 180), _borrow=nullcontext,
            _source=SimpleNamespace(stream=object(), check=lambda: False, operation=lambda **kw: nullcontext()))

    @contextmanager
    def driver(self, *outcomes, n=15, check=lambda: False):
        sequence = iter(outcomes)

        @contextmanager
        def encode(source, scratch, args, count, check, tool):
            self.assertFalse(self.active)
            self.active = True
            try:
                check()
                outcome = next(sequence)
                if outcome is not None:
                    raise outcome
                yield b"data", b"stats"
            finally:
                self.active = False

        owner = self.session._source
        with patch.object(seek.encode, "attempt", encode), ExitStack() as stack:
            pair = seek._encode(stack, owner, self.scratch, sample(self.index, n), (320, 180),
                                self.session._tools, check, self.rows)
            self.assertTrue(self.active)
            self.assertEqual(pair, (b"data", b"stats"))
            yield

    def tearDown(self):
        self.assertFalse(self.active)

    def test_success(self):
        invalid = seek.encode.ShortSeek(1, b"suffix")
        for failures in range(4):
            self.rows.clear()
            with self.driver(*([invalid] * failures), None):
                self.assertEqual([r["anchor"] for r in self.rows], [13, 9, 7, 0][:failures + 1])
                self.assertEqual([r["error"] for r in self.rows], ["INVALID"] * failures + [None])
                self.assertTrue(all(r["end_ns"] >= r["start_ns"] for r in self.rows))

    def test_fatal_and_consumer(self):
        for error in (OSError(), ERROR("INVALID", "format"), ERROR("UNAVAILABLE", "archive"), ERROR("UNAVAILABLE", "timeout"),
                      ERROR("CONFLICT", "changed"), ERROR("NO_SPACE", "space"), ERROR("DENIED", "cancelled")):
            self.rows.clear()
            with self.assertRaises(type(error)) as raised, self.driver(error):
                self.fail()
            self.assertIs(raised.exception, error)
            self.assertEqual(len(self.rows), 1)
        self.rows.clear()
        consumer = ERROR("INVALID", "format")
        with self.assertRaises(ERROR) as raised, self.driver(None):
            raise consumer
        self.assertIs(raised.exception, consumer)
        self.assertEqual(len(self.rows), 1)

    def test_end(self):
        invalid = seek.encode.ShortSeek(1, b"suffix")
        for n, count in [(0, 1), (3, 2), (15, 4)]:
            self.rows.clear()
            with self.assertRaises(ERROR) as raised, self.driver(*([invalid] * count), n=n):
                self.fail()
            self.assertIs(raised.exception, invalid)
            self.assertEqual(len(self.rows), count)
        self.files.append("residue")
        self.rows.clear()
        with self.assertRaises(ERROR) as raised, self.driver(invalid):
            self.fail()
        self.assertEqual(raised.exception.hint, "partial")
        self.assertEqual(len(self.rows), 1)

    def test_cancel_between_attempts(self):
        def check():
            if self.rows and "error" in self.rows[-1]:
                raise ERROR("DENIED", "cancelled")
        with self.assertRaises(ERROR) as raised, self.driver(seek.encode.ShortSeek(1, b"suffix"), check=check):
            self.fail()
        self.assertEqual(raised.exception.code, "DENIED")
        self.assertEqual(len(self.rows), 1)

    def test_deadline_spans_retries(self):
        # Simulate the first attempt exhausting the time available for the entire request.
        clock = [1000]

        @contextmanager
        def delayed(*args):
            clock[0] += 120_000_000_000
            raise seek.encode.ShortSeek(1, b"suffix")
            yield

        key = self.index.key_at
        with patch.object(seek, "perf_counter_ns", lambda: clock[0]), patch.object(seek.encode, "attempt", delayed):
            with self.assertRaises(ERROR) as raised, seek.anchored(self.session, key(15), key(17), self.scratch, self.rows):
                self.fail()
        self.assertEqual(raised.exception.hint, "timeout")
        self.assertEqual(len(self.rows), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
