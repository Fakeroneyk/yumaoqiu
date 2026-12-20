"""Codec-independent packet and presentation failures."""
import hashlib
from io import BytesIO
import unittest
import weakref

import flow


RAW = bytes(i % 251 for i in range(172800))
SHA = hashlib.sha256(RAW).hexdigest()
HEADER = (b"#format: frame checksums\n#version: 2\n#hash: SHA256\n#software: Lavf62.13.102\n"
          b"#tb 0: 1/60000\n#media_type 0: video\n#codec_id 0: rawvideo\n"
          b"#dimensions 0: 320x180\n#sar 0: 0/1\n#stream#, dts,        pts, duration,     size, hash\n")
ROW = b"0,       9000,       9000,     6000,   172800, " + SHA.encode() + b"\n"


def sample(raw=RAW, meta=ROW, pts=9000, duration=6000, angle="0", check=None):
    return flow.read_frame(BytesIO(raw), BytesIO(meta), pts, duration, angle,
                           flow.Deadline(), check or flow.Peak())


class Flow(unittest.TestCase):
    def test_format(self):
        flow.header(BytesIO(HEADER))
        for line in HEADER.splitlines(keepends=True):
            with self.assertRaises(ValueError):
                flow.header(BytesIO(HEADER.replace(line, b"bad\n")))
        for data in (b"", HEADER[:-1], b"#error\n"+HEADER, HEADER.replace(b"180", b"181")):
            with self.assertRaises(ValueError):
                flow.header(BytesIO(data))

    def test_pixel_binding(self):
        frame, stamp = sample()
        self.assertTrue(frame.readonly)
        self.assertEqual(frame, RAW)
        self.assertEqual(stamp, [9000, 6000, SHA, SHA])
        turned, stamp = sample(angle="90")
        self.assertEqual(stamp[3], hashlib.sha256(turned).hexdigest())
        for x, y in ((0, 0), (319, 0), (2, 144), (319, 179), (81, 90)):
            a = 3*(320*y+x)
            b = 3*((319-x)*180+y)
            self.assertEqual(turned[b:b+3], RAW[a:a+3])

    def test_frame_errors(self):
        for data in (RAW[:-1], b"", RAW[1:]+RAW[:1]):
            with self.assertRaises(ValueError):
                sample(data)
        for value in (b"", b"\n", ROW[:-1], ROW.replace(b"9000", b"9001", 1),
                      ROW.replace(b"6000", b"0"), b"1"+ROW[1:], ROW.replace(b"172800", b"172801"),
                      ROW[:-4]+b"123\n", b"0,"+b" "*180+ROW[2:], b"warning\n"+ROW):
            with self.assertRaises(ValueError):
                sample(meta=value)
        for options in ({"pts": 8999}, {"duration": 4000}, {"angle": "270"}, {"angle": 0}):
            with self.assertRaises(ValueError):
                sample(**options)

    def test_extra_data(self):
        flow.finish(BytesIO(), BytesIO())
        for raw, meta in ((b"x", b""), (b"", b"x"), (RAW, ROW)):
            with self.assertRaises(ValueError):
                flow.finish(BytesIO(raw), BytesIO(meta))

    def test_lifetime_and_peak(self):
        peak = flow.Peak()
        for i in range(64):
            frame, _ = sample(angle="90" if i % 2 else "0", check=peak)
            ref = weakref.ref(frame)
            del frame
            self.assertIsNone(ref())
        self.assertEqual(peak.frames, 2)
        self.assertEqual(peak.retained(), 0)
        self.assertEqual(peak.frames * len(RAW), 345600)

    def test_no_prefetch(self):
        peak = flow.Peak()
        first, _ = sample(check=peak)
        self.assertEqual(peak.retained(), 1)
        with self.assertRaises(ValueError):
            sample(check=peak)
        del first
        self.assertEqual(peak.retained(), 0)
