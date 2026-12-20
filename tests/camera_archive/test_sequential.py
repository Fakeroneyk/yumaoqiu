"""TEST-229. Strict stream order, timestamps, payload binding and owner-side delivery."""
from contextlib import ExitStack, contextmanager
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
from struct import pack
from threading import current_thread
import unittest
from unittest.mock import patch

import fixtures
from rl_timeline import reader, sequential
from test_transactions import ROOT, files, rl_media, running


def tiny():
    # Packet durations in order of presentation differ from display durations.
    return reader.Timeline("a"*64, 2, Fraction(1, 1000), [(4, True, 7), (9, False, 5)])


class Framing(unittest.TestCase):
    def setUp(self):
        self.video = tiny()
        self.transport = sha256(pack("<qq", 7, 5)).digest()
        self.pixels = b"abcdef"
        self.header = (b"#format: frame checksums\n#version: 2\n#hash: SHA256\n"
                       b"#software: Lavf62.13.102\n#tb 0: 1/1000\n#media_type 0: video\n"
                       b"#codec_id 0: rawvideo\n#dimensions 0: 1x1\n#sar 0: 1/1\n"
                       b"#stream#, dts,        pts, duration,     size, hash\n")
        self.first = b"0, 4, 4, 7, 3, " + sha256(b"abc").hexdigest().encode() + b"\n"
        self.last = b"0, 9, 9, 5, 3, " + sha256(b"def").hexdigest().encode() + b"\n"
        self.side = self.header + self.first + self.last

    def consume(self, data, side):
        return list(sequential._frames(BytesIO(data), BytesIO(side), self.video, 1, 1, self.transport))

    def test_packet_and_display_durations_are_distinct(self):
        self.assertEqual(self.consume(self.pixels, self.side), [
            reader.Picture(self.video.key_at(0), 1, 1, b"abc"),
            reader.Picture(self.video.key_at(1), 1, 1, b"def")])

    def test_faults_are_never_complete(self):
        for i, side in enumerate((
            self.side.replace(b"1/1000", b"1/1001"), self.side.replace(b"1x1", b"2x1"),
            self.side.replace(b"SHA256", b"SHA255"), self.side.replace(b"0, 4,", b"1, 4,"),
            self.side.replace(b"4, 4,", b"5, 5,"), self.side.replace(b"4, 4,", b"3, 4,"),
            self.side.replace(b"7, 3,", b"5, 3,"), self.side.replace(b"5, 3,", b"6, 3,"),
            self.side.replace(b"7, 3,", b"7, 4,"), self.header+self.last,
            self.header+self.first*2, self.side[:-1], self.side+self.last, self.side+b"error",
        )):
            with self.subTest(metadata=i), self.assertRaises(rl_media.IngestError):
                self.consume(self.pixels, side)
        for data in (b"", b"abc", b"abcde", b"abcfed", self.pixels+b"z"):
            with self.subTest(pixels=data), self.assertRaises(rl_media.IngestError):
                self.consume(data, self.side)


class Sequential(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = cls.enterClassContext(ExitStack())
        stack.enter_context(patch.object(rl_media, "_BIN", ROOT/"out/app/ddadca0cf491/core/media"))
        cls.examples = fixtures.sources(stack)
        cls.expected = fixtures._proof(stack)[-1]["media"]

    @contextmanager
    def decoder(self, path):
        # Keep only the child and arguments, never the pixels.
        opened = []
        launch = sequential._launch
        with files._file(path) as source:
            def monitored(exe, stream, video):
                self.assertIs(source, stream)
                self.assertEqual(exe, rl_media._BIN/"ffmpeg.exe")
                child = launch(exe, stream, video)
                opened.append(child)
                return child

            with patch.object(sequential, "_launch", monitored):
                try:
                    yield source
                finally:
                    self.assertFalse(source.closed)
                    self.assertEqual(len(opened), 1)
                    proc, = opened
                    self.assertIsNotNone(proc.poll())
                    self.assertTrue(proc.stdout.closed and proc.stderr.closed)

    def test_both_encodings_match_sealed_pixels_and_order(self):
        owner = current_thread()
        for path, video in self.examples:
            received = []
            expected = self.expected[path.stem]["decoded"]

            def cancelled():
                self.assertIs(owner, current_thread())
                return False

            def receive(frame):
                self.assertIs(owner, current_thread())
                self.assertIs(type(frame), reader.Picture)
                self.assertIs(type(frame.rgb24), bytes)
                self.assertEqual((frame.width, frame.height, len(frame.rgb24)), (320, 180, 172800))
                self.assertEqual(video.ordinal(frame.key), len(received))
                self.assertTrue(sha256(frame.rgb24).hexdigest() == expected[len(received)])
                received.append(frame.key)

            with self.subTest(clip=path.stem), self.decoder(path) as source:
                self.assertEqual(sequential.decode(source, video, receive, cancelled), 41)
                self.assertEqual(len(received), 41)
                self.assertTrue(sha256(files.read(path, 2 << 20)).hexdigest() == video.fingerprint)

    def test_mismatched_source_axis_or_stream(self):
        (path, video), (_, other) = self.examples
        for fault in ("source", "anchor", "pts", "tail", "stream", "timebase"):
            anchors = set(memoryview(video._anchors).cast("I"))
            if fault == "anchor":
                anchors.symmetric_difference_update({2})
            wrong = other if fault == "source" else reader.Timeline(
                video.fingerprint, int(fault == "stream"),
                video.time_base / (2 if fault == "timebase" else 1),
                [(pts + int(i == 8 and fault == "pts"), i in anchors, 5000 + int(fault == "tail"))
                 for i, pts in enumerate(video._pts)])
            with self.subTest(fault=fault), files._file(path) as source:
                with self.assertRaises(rl_media.IngestError):
                    sequential.decode(source, wrong, lambda f: self.fail("unexpected delivery"), running)

    def test_cancel_while_receiving_or_at_last_frame(self):
        path, video = self.examples[0]
        for limit in (2, 41):
            seen = []
            with self.subTest(limit=limit), self.decoder(path) as source:
                with self.assertRaises(rl_media.IngestError) as cm:
                    sequential.decode(source, video, lambda f: seen.append(f.key), lambda: len(seen) >= limit)
                self.assertEqual(cm.exception.code, "DENIED")
                self.assertEqual(len(seen), limit)

    def test_receiver_failure_is_preserved(self):
        def fail(frame):
            raise RuntimeError("receiver stopped")

        path, video = self.examples[0]
        with self.decoder(path) as source, self.assertRaisesRegex(RuntimeError, "receiver stopped"):
            sequential.decode(source, video, fail, running)

    def test_inconclusive_cancellation_has_no_delivery(self):
        path, video = self.examples[0]
        with files._file(path) as source, self.assertRaises(rl_media.IngestError) as cm:
            sequential.decode(source, video, lambda f: self.fail("unexpected delivery"), lambda: None)
        self.assertEqual(cm.exception.code, "DENIED")

    def test_failed_termination_after_last_picture(self):
        path, video = self.examples[0]
        frames = sequential._frames

        def fail(*args):
            yield from frames(*args)
            raise OSError("end check failed")

        with self.decoder(path) as source, patch.object(sequential, "_frames", fail):
            seen = []
            with self.assertRaises(rl_media.IngestError) as cm:
                sequential.decode(source, video, lambda frame: seen.append(frame.key), running)
            self.assertEqual(cm.exception.code, "INVALID")
            self.assertEqual(len(seen), len(video))

    def test_decoder_deadline_has_no_delivery(self):
        path, video = self.examples[0]
        with self.decoder(path) as source, patch.object(sequential, "_HARD_LIMIT", 0):
            with self.assertRaises(rl_media.IngestError) as cm:
                sequential.decode(source, video, lambda frame: self.fail("unexpected delivery"), running)
            self.assertEqual((cm.exception.code, cm.exception.hint), ("UNAVAILABLE", "timeout"))
