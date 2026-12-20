"""Exact axis format, independent source binding, and malformed input rejection."""
from dataclasses import replace
from fractions import Fraction as F
import hashlib
from pathlib import Path
from struct import Struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "components"))

from rl_camera.intervals import Cancelled
from rl_camera_history.journal import Journal
from rl_camera_store import axis
from rl_timeline.index import Timeline


ARCHIVE = "51" * 16
FP = "b6" * 32
HEADER = Struct("<8s16s32sBHIIIIQ")
POINTS = (-2**50, -1003, 0, 1, 9876, 2**57)
ANCHORS = (0, 2, 5)
LIMIT = 2**63


def video(points=POINTS, anchors=ANCHORS, last=29, clock=F(1, 60000)):
    return Timeline(FP, 31, clock, ((p, i in anchors, last) for i, p in enumerate(points)))


def reference(body):
    return axis.Reference(len(body), hashlib.sha256(body).hexdigest())


class Packing(unittest.TestCase):
    def setUp(self):
        self.video = video()
        self.scope, self.ref, self.body = axis.pack(self.video, ARCHIVE, 270)

    def test_layout_and_ownership(self):
        self.assertEqual(self.scope, axis.Scope(ARCHIVE, FP, 31, 270,
                         Journal(self.video, ARCHIVE, 270).head.seal))
        expected = (HEADER.pack(b"RLAXIS01", bytes.fromhex(ARCHIVE), bytes.fromhex(FP),
                                31, 270, 1, 60000, 6, 3, 29)
                    + Struct("<6q3I").pack(*POINTS, *ANCHORS))
        self.assertEqual(self.body, expected)
        self.assertEqual(self.ref, reference(expected))
        self.assertEqual(axis.MAX_BYTES, 83 + 20_000_000 * 12)

    def test_exact_even_at_int64_edges(self):
        for original in (self.video, video((7,), (0,), 1, F(4, 3)),
                         video((-LIMIT+1, LIMIT-1), (0, 1), LIMIT-1, F(2**31-1, 13)),
                         video(anchors=range(6)), video(anchors=(0,))):
            for angle in (0, 90, 180, 270):
                packed = axis.pack(original, ARCHIVE, angle)
                new = axis._restore(*packed)
                self.assertIsNot(new, original)
                self.assertEqual(original.duration, new.duration)
                self.assertEqual(original._anchors, new._anchors)
                self.assertEqual(original._timestamps, new._timestamps)
                self.assertEqual(packed, axis.pack(new, ARCHIVE, angle))
                for i in range(len(original)):
                    key = original.key_at(i)
                    self.assertEqual(new.key_at(i), key)
                    t = original.elapsed(key)
                    self.assertEqual(new.seek(t), original.seek(t))
                self.assertEqual(new.seek(new.duration), original.seek(original.duration))

    def test_all_headers_and_truncations(self):
        for i in range(len(self.body)):
            with self.subTest(offset=i):
                self.reject(self.body[:i])
        self.reject(self.body + b"\0")
        fields = HEADER.unpack_from(self.body)
        for field, values in enumerate(((b"RLAXIS02",), (b"a"*16,), (b"z"*32,), (0, 32),
                                        (0, 91), (0, 2**31, 2), (0, 2**31, 50000),
                                        (0, 5, 20_000_001), (0, 4, 7), (0, 30, LIMIT))):
            for value in values:
                row = list(fields)
                row[field] = value
                with self.subTest(field=field, value=value):
                    self.reject(HEADER.pack(*row) + self.body[HEADER.size:])
        self.reject(HEADER.pack(*fields[:5], 2, 120000, *fields[7:]) + self.body[HEADER.size:])

    def reject(self, body):
        # The attacker or a faulty importer can recalculate the storage checksum.
        with self.assertRaises(ValueError):
            axis._restore(self.scope, reference(body), body)

    def test_interior_ticks_and_anchor_ordinals(self):
        for index, choices in ((0, (-LIMIT,)), (2, (-1004, -1003, -1)), (3, (0, 2)),
                               (6, (1,)), (7, (0, 3, 5)), (8, (2, 6, 2**32-1))):
            for value in choices:
                row = [*POINTS, *ANCHORS]
                row[index] = value
                with self.subTest(index=index, value=value):
                    self.reject(self.body[:HEADER.size] + Struct("<6q3I").pack(*row))

    def test_reference_and_source_types(self):
        for kw in (dict(archive="a"*32), dict(archive="A"*32), dict(fingerprint="d"*64),
                   dict(stream=31.0), dict(rotation=270.0), dict(rotation=0),
                   dict(seal="0"*64), dict(seal=self.scope.seal.upper())):
            with self.assertRaises(ValueError):
                axis._restore(replace(self.scope, **kw), self.ref, self.body)
        for ref in (None, axis.Reference(len(self.body), "0"*64),
                    replace(self.ref, size=float(len(self.body))), replace(self.ref, size=axis.MAX_BYTES+1)):
            with self.assertRaises(ValueError):
                axis._restore(self.scope, ref, self.body)
        with self.assertRaises(ValueError):
            axis._restore(self.scope, self.ref, bytearray(self.body))
        for bad in (True, 90.0, 360):
            with self.assertRaises(ValueError):
                axis.pack(self.video, ARCHIVE, bad)

    def test_reject_reference_before_reading_any_bytes(self):
        calls = []

        def load(size):
            calls.append(size)
            return self.body

        for value in (-2, 0, True, 94, axis.MAX_BYTES + 1, 10**40, 143.0):
            with self.subTest(size=value), self.assertRaises(ValueError):
                axis.read_object(replace(self.ref, size=value), load)
        for sha in ("a", "z"*64, self.ref.sha256.upper(), None):
            with self.assertRaises(ValueError):
                axis.read_object(replace(self.ref, sha256=sha), load)
        with self.assertRaises(Cancelled):
            axis.read_object(self.ref, load, cancelled=lambda: True)
        self.assertEqual(calls, [])
        self.assertEqual(axis.read_object(self.ref, load), self.body)
        self.assertEqual(calls, [len(self.body)])
        for bad in (b"", self.body[:-1], self.body+b"x", b"x"*len(self.body), bytearray(self.body)):
            with self.assertRaises(ValueError):
                axis.read_object(self.ref, lambda _: bad)

    def test_poll_while_rebuilding(self):
        v = video(range(80_000), range(0, 80_000, 4))
        packed = axis.pack(v, ARCHIVE, 0)
        calls = 0

        def stop():
            nonlocal calls
            calls += 1
            return calls == 6

        with self.assertRaises(Cancelled):
            axis._restore(*packed, cancelled=stop)
        with self.assertRaises(Cancelled):
            axis.pack(v, ARCHIVE, 0, cancelled=lambda: True)
        with self.assertRaises(ValueError):
            axis._restore(*packed, cancelled=lambda: 0)
        self.assertEqual(axis.pack(axis._restore(*packed), ARCHIVE, 0), packed)
