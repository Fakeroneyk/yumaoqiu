"""TEST-238. Block ordering, identity, cancellation and actual synthetic source frames."""
from contextlib import ExitStack, closing
from fractions import Fraction
from hashlib import sha256
from unittest.mock import patch
import unittest

from test_transactions import Case, progress, register, running
import fixtures
from rl_imports import ImportSession
from rl_timeline import reader
from rl_timeline.index import FrameKey
import rl_camera_frame as frames


class FrameBlocks(Case):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with ExitStack() as stack:
            cls.proof = fixtures._proof(stack)[-1]["media"]

    def setUp(self):
        super().setUp()
        self.create(managed=True)
        register(self.db, self.archive, 1, *self.examples[1], self.work)
        self.clock = 10.
        self.session = self.enterContext(closing(ImportSession(self.db, clock=lambda: self.clock)))
        self.window, self.selection = object(), object()
        self.addCleanup(self.unchanged)
        self.start()

    def unchanged(self):
        self.assertEqual(self.db.status()[0], 2)

    def start(self, video=None):
        self.ticket = self.session.camera_begin(self.archive, 2, (video or self.video).fingerprint,
                                                0, "edit", running)

    def load(self, position=7, video=None):
        key = (video or self.video).key_at(position)
        return self.session.camera_frame(self.ticket, key, self.window, self.selection, running, progress)

    def block(self, descriptor, offset=0, cancelled=running):
        return self.session.camera_block(self.ticket, descriptor, offset, cancelled)

    def test_decode_against_sealed_frames(self):
        for path, video in self.examples:
            self.start(video)
            for ordinal in (0, 7, 8, 40):
                with patch.object(frames, "BLOCK_BYTES", 49153):
                    frame = self.load(ordinal, video)
                    self.assertEqual((frame.archive, frame.revision, frame.key, frame.ordinal),
                                     (self.archive, 2, video.key_at(ordinal), ordinal))
                    self.assertEqual((frame.width, frame.height, frame.size, frame.rotation),
                                     (320, 180, 172800, 0))
                    with self.assertRaises(AttributeError):
                        frame.ordinal = 0
                    with patch.object(reader._Video, "read", side_effect=AssertionError):
                        chunks = [self.block(frame, i*49153) for i in range(4)]
                    self.assertEqual([c.offset for c in chunks], [0, 49153, 98306, 147459])
                    self.assertEqual([len(c.data) for c in chunks], [49153]*3+[25341])
                    self.assertTrue(all(c.receipt is None and type(c.data) is bytes for c in chunks[:3]))
                    self.assertIs(type(chunks[-1].receipt), object)
                    actual = sha256(b"".join(c.data for c in chunks)).hexdigest()
                    self.assertEqual(actual, self.proof[path.stem]["decoded"][ordinal])
                    self.assertEqual(actual, frame.sha256)
                    self.assertIs(self.session.camera_presented(self.ticket, chunks[-1].receipt,
                                  self.window, self.selection, actual, True, running), True)

    def test_detached_descriptor_and_exact_multiple(self):
        with patch.object(frames, "BLOCK_BYTES", 86400):
            frame = self.load()
            key = frame.key
            object.__setattr__(key, "pts", key.pts+1)
            self.assertEqual(frame.key, self.video.key_at(7))
            self.assertIsNone(self.block(frame).receipt)
            self.assertIsNotNone(self.block(frame, 86400).receipt)
            self.reject("DENIED", self.block, frame, 86400)

    def test_invalid_offsets_consume(self):
        for value in (False, -1, 172800, 2**62, "0", 0.0):
            with self.subTest(offset=value):
                self.start()
                frame = self.load()
                self.reject("INVALID", self.block, frame, value)
                self.reject("DENIED", self.block, frame)

    def test_skip(self):
        frame = self.load()
        self.reject("DENIED", self.block, frame, 1)
        self.reject("DENIED", self.block, frame)

    def test_duplicate(self):
        with patch.object(frames, "BLOCK_BYTES", 49153):
            frame = self.load()
            self.assertIsNone(self.block(frame).receipt)
            self.reject("DENIED", self.block, frame)

    def test_receipt_only_after_last(self):
        with patch.object(frames, "BLOCK_BYTES", 49153):
            frame = self.load()
            chunk = self.block(frame)
            self.reject("DENIED", self.session.camera_presented, self.ticket, chunk.receipt,
                        self.window, self.selection, frame.sha256, True, running)
            self.reject("DENIED", self.block, frame, len(chunk.data))

    def test_same_value_not_same_request(self):
        old = self.load()
        new = self.load()
        self.assertIsNot(old, new)
        self.reject("DENIED", self.block, old)
        self.reject("DENIED", self.block, new)

    def test_timeout_not_renewed_by_first_part(self):
        with patch.object(frames, "BLOCK_BYTES", 1000):
            frame = self.load()
            self.clock += 119
            self.assertIsNone(self.block(frame).receipt)
            self.clock += 1
            self.reject("DENIED", self.block, frame, 1000)

    def test_cancel_while_receiving(self):
        frame = self.load()
        self.reject("DENIED", self.block, frame, 0, lambda: True)
        self.reject("DENIED", self.block, frame)

    def test_drop_pixels_after_last_block_and_on_cancel(self):
        frame = self.load()
        held = self.session._camera._pending.transfer
        self.assertEqual(len(held.pixels), frame.size)
        self.block(frame)
        self.assertIsNone(held.pixels)
        self.load()
        self.session.camera_cancel()
        self.assertIsNone(self.session._camera._pending)

    def test_legacy_observation_cannot_supply_receipts(self):
        self.load()
        self.reject("DENIED", self.session.camera_observe, self.ticket, (self.video.key_at(8),),
                    lambda _: True, running, progress)
        self.start()
        self.assertEqual(self.session.camera_observe(self.ticket, (self.video.key_at(8),),
                                                     lambda _: True, running, progress), 1)
        self.reject("DENIED", self.load)

    def test_new_frame_retires_previous_preview(self):
        from test_transactions import Level, Opinion, Span, changes
        for ordinal in (7, 8):
            frame = self.load(ordinal)
            part = self.block(frame)
            self.session.camera_presented(self.ticket, part.receipt, self.window, self.selection,
                                          sha256(part.data).hexdigest(), True, running)
        op = changes.Edit(Opinion("cut", Span.frames(self.video, 0, len(self.video)), Level.MANUAL,
                                  self.video.key_at(8), "cut"))
        result = self.session.camera_impact(self.ticket, op, running, progress)
        self.load(9)
        body = dict(view="bands", side=None, parent=None, offset=0, limit=1)
        self.reject("DENIED", self.session.camera_impact_page, self.ticket, result, body, running)

    def test_window_binding_survives_frame_replacement(self):
        self.load()
        self.window = object()
        self.reject("DENIED", self.load, 8)

    def test_oversized_metadata_is_rejected_before_decode(self):
        from io import BytesIO
        from test_transactions import encode, rl_media
        original = rl_media._probe
        invalid = encode(dict(streams=[dict(index=0, codec_name="hevc", width=8192, height=8192,
                                            nb_frames="1", duration_ts=1, start_pts=0, time_base="1/1")]))

        def oversized(_):
            return original(BytesIO(invalid))

        with patch.object(rl_media, "_probe", side_effect=oversized) as probe, \
                patch.object(reader._Video, "_decode", side_effect=AssertionError):
            self.reject("INVALID", self.load)
            probe.assert_called_once()

    def test_wrong_recording(self):
        self.reject("INVALID", self.load, 7, self.examples[1][1])


class Limits(unittest.TestCase):
    def test_extreme_pts_and_partial_tail(self):
        key = FrameKey("f"*64, 1, -9007199254740993, Fraction(1, 60000))
        data = bytes(range(255))*1029
        pic = reader.Picture(key, 255, 343, data)
        transfer = frames.Transfer("a"*32, 999999999999, 321, 270, pic)
        info = transfer.info
        self.assertEqual(info.key, key)
        self.assertEqual((info.rotation, info.size), (270, len(data)))
        self.assertEqual(frames.BLOCK_BYTES, 256*1024)
        first = transfer.take(info, 0)
        self.assertIsNone(first.receipt)
        second = transfer.take(info, len(first.data))
        self.assertEqual(len(second.data), len(data)-262144)
        self.assertEqual(first.data+second.data, data)
        self.assertIsNone(transfer.pixels)

    def test_predecode_pixel_limit(self):
        self.assertEqual(frames.size_for(8192, 4320), 8192*4320*3)
        for wh in ((8192, 8192), (8193, 1), (1, 8193), (0, 1), (True, 1), (2, 3.0)):
            with self.subTest(wh=wh), self.assertRaises(ValueError):
                frames.size_for(*wh)

    def test_external_page_cannot_acknowledge_or_fetch(self):
        from rl_imports import parse
        from test_transactions import encode
        for name in ("camera.frame", "camera.block", "camera.presented"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                parse(encode(dict(v=1, id="1"*32, archive="2"*32, rev=1, op=name,
                                  body=dict(visible=True, digest="a"*64))))
