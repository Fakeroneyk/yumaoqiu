"""Failures before any film can be admitted. Windows media tools are not invoked."""
from collections import Counter
from io import BytesIO
import json
from threading import Event
import unittest

from campaign import clocks, flow, rig
from reference import digest
import test_clocks


class Decoder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.axis = clocks.table("gop", test_clocks.probe("gop"), 13000)
        cls.frame = bytes(range(180))*960
        cls.frames = cls.frame*41
        lines = [b"0, %d, %d, %d, 172800, %s\n" % (pts, pts, duration, digest(cls.frame).encode())
                 for pts, duration in zip(cls.axis["pts"], cls.axis["transport"], strict=True)]
        cls.side = b"".join(flow.HEADER+tuple(lines))

    def decode(self, raw, meta, cancel=lambda: False):
        return rig.unpack(BytesIO(raw), BytesIO(meta), self.axis, flow.Deadline(), cancel)

    def test_exact(self):
        self.assertEqual(self.decode(self.frames, self.side), (self.frame,)*41)

    def test_cancelled(self):
        stop = Event()
        stop.set()
        self.assertRaises(rig.media.IngestError, self.decode, self.frames, self.side, stop.is_set)

    def test_short_or_extra(self):
        for raw in (self.frames[:-1], self.frames+b"z", self.frames+self.frame):
            self.assertRaises(ValueError, self.decode, raw, self.side)
        for meta in (self.side[:-1], self.side+b"z", self.side+b"\n", b"", self.side[::-1]):
            self.assertRaises(ValueError, self.decode, self.frames, meta)

    def test_pts_duration_hash(self):
        for meta in (self.side.replace(b"15000", b"16000"), self.side.replace(b"6000,", b"4000,"),
                     self.side.replace(b"25000, 6000,", b"25000, 4000,")):
            self.assertNotEqual(meta, self.side)
            self.assertRaises(ValueError, self.decode, self.frames, meta)
        self.assertRaises(ValueError, self.decode, self.frames[::-1], self.side)


class Admission(unittest.TestCase):
    def test_target_scope(self):
        self.assertEqual(len(set(rig.CASES)), 13)
        self.assertEqual(rig.CASES["tail"], ("cross", "tail"))
        self.assertEqual(len({rig.path(k) for k in rig.CASES}), 13)
        for key in ("", False, "../a", "cross.mp4", "TAIL", object()):
            self.assertRaises(ValueError, rig.path, key)
        for mode in ("bad", None, 0):
            self.assertRaises(ValueError, rig.encoding, mode)

    def test_track_details(self):
        for mode, ms in (("gop", 3416), ("intra", 3416), ("tail", 3433)):
            axis = clocks.table(mode, test_clocks.probe(mode), 13000)
            info = dict(codec="h264", width=320, height=180, rotation="0",
                        frames=41, stream=0, durationMs=ms)
            rig.check_details(info, axis)
            for k, v in (("stream", False), ("frames", 41.0), ("rotation", "90"), ("durationMs", ms+1)):
                self.assertRaises(ValueError, rig.check_details, {**info, k: v}, axis)

    def test_launch_counts(self):
        counts = Counter({"ffmpeg.exe": 559, "ffprobe.exe": 65})
        rig.census(counts)
        for key, value in (("ffmpeg.exe", 558), ("ffprobe.exe", 65.0), ("extra", 0)):
            self.assertRaises(ValueError, rig.census, {**counts, key: value})

    def test_guard_rejects_cancel_or_failed_decoder(self):
        class Fake:
            returncode = None

            def poll(self):
                return self.returncode

            def kill(self):
                self.returncode = 1

            def wait(self):
                return self.returncode
        fake = Fake()
        with self.assertRaises(rig.media.IngestError):
            with rig.guard(fake, flow.Deadline(), lambda: True):
                self.fail("cancelled before read")
        with self.assertRaises(ValueError):
            with rig.guard(fake, flow.Deadline(), lambda: False):
                fake.returncode = 1

    def test_unexpected_headers(self):
        for bad in (b"{}", b"[]", b'{"a":1,"a":2}', b'{"a":NaN}', b'{"x":"'+b"x"*262144+b'"}'):
            self.assertRaises(ValueError, rig.parse, BytesIO(bad))
        data = test_clocks.probe("gop")
        self.assertEqual(rig.parse(BytesIO(json.dumps(data).encode())), data)
