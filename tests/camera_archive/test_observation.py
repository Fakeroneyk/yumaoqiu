"""TEST-227A. Observe pinned synthetic originals through the real camera session."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from threading import current_thread
from time import monotonic
from unittest.mock import patch

from test_transactions import Case, LibraryError, files, legacy_check, progress, register, rl_media, running
import fixtures
from rl_imports import ImportSession
from rl_timeline import reader


class Observation(Case):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with ExitStack() as pins:
            cls.expected = fixtures._proof(pins)[-1]["media"]

    def setUp(self):
        super().setUp()
        # The smaller cross-GOP clip is managed, the all-intra clip is referenced.
        self.create(managed=True)
        path, self.second = self.examples[1]
        register(self.db, self.archive, 1, path, self.second, self.work)
        self.db.close()
        self.before = legacy_check.snapshot(self.work)
        self.addCleanup(self.check_files)
        self.assertEqual(self.reopen(), 2)
        self.now = 50.
        self.session = self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))
        self.first = self.video.key_at(0)
        self.calls = []

    def check_files(self):
        self.assertTrue(self.before == legacy_check.snapshot(self.work), "archive or mapping changed")
        for path, video in self.examples:
            self.assertTrue(sha256(files.read(path, 2 << 20)).hexdigest() == video.fingerprint)

    def begin(self, video=None):
        return self.session.camera_begin(self.archive, 2, (video or self.video).fingerprint,
                                         0, "edit", running)

    def receive(self, frame):
        self.calls.append(frame.key)
        return True

    def observe(self, ticket, keys=None, deliver=None, cancelled=running, report=progress):
        return self.session.camera_observe(ticket, (self.first,) if keys is None else keys,
                                           deliver or self.receive, cancelled, report)

    def consumed(self, ticket):
        count = len(self.calls)
        self.assertTrue(self.session.wait(0))
        self.reject("DENIED", self.observe, ticket)
        self.assertEqual(len(self.calls), count)

    @contextmanager
    def track(self):
        # Keep references only for the duration of this check, never frame data.
        original, read = files._file, reader._Video.read
        opened, tools, videos = [], set(), []

        @contextmanager
        def watch(path, **options):
            with original(path, **options) as file:
                opened.append(file)
                if path.parent == rl_media._BIN:
                    tools.add(path.name)
                yield file

        def checked(video, key):
            self.assertTrue(video._source in opened and not video._source.closed)
            self.assertFalse(video._source.writable())
            videos.append(video)
            return read(video, key)

        with patch.object(files, "_file", watch), patch.object(reader._Video, "read", checked):
            try:
                yield tools
            finally:
                self.assertTrue(all(f.closed for f in opened), "borrowed handle remained open")
                self.assertTrue(all(v._source is None for v in videos), "reader still owns source")

    def test_pinned_rgb24_order_and_repeated_delivery(self):
        order = (0, 1, 20, 40, 3, 20)
        owner = current_thread()
        for clip, (path, video) in enumerate(self.examples):
            keys = tuple(video.key_at(i) for i in order)
            expected = self.expected[path.stem]["decoded"]
            received = []

            def deliver(frame):
                self.assertIs(current_thread(), owner)
                self.assertIs(type(frame), reader.Picture)
                self.assertEqual((frame.width, frame.height, len(frame.rgb24)), (320, 180, 172800))
                self.assertTrue(frame.key == keys[len(received)])
                index = video.ordinal(frame.key)
                self.assertTrue(sha256(frame.rgb24).hexdigest() == expected[index])
                received.append(index)
                return index != 3

            start = monotonic()
            ticket = self.begin(video)
            with self.track() as tools:
                result = self.observe(ticket, keys, deliver)
            self.assertIs(type(result), int)
            self.assertEqual(result, 5)
            self.assertEqual(received, list(order))
            self.assertEqual(tools, {"ffprobe.exe", "ffmpeg.exe"})
            print("clip", clip, "checked", len(received), "batch_ms", round((monotonic()-start)*1000))
            self.assertEqual(self.observe(ticket, keys[:1], lambda frame: False), 0)
            self.assertEqual(self.observe(ticket, keys[:1]), 1)
            self.assertTrue(self.calls.pop() == keys[0])

    def test_whole_batch_preflight(self):
        first = self.first
        end = first.pts + int(self.video.duration / first.time_base)
        foreign = self.second.key_at(0)
        self.assertEqual(foreign.pts, first.pts)
        self.assertNotEqual(foreign.fingerprint, first.fingerprint)
        for bad in (foreign, replace(first, stream=1),
                    replace(first, pts=first.pts*2, time_base=first.time_base/2),
                    replace(first, pts=first.pts+1), replace(first, pts=end), object()):
            ticket = self.begin()
            self.reject("INVALID", self.observe, ticket, (first, bad))
            self.assertFalse(self.calls, "valid prefix was delivered")
            self.consumed(ticket)

    def test_invalid_batch_shape(self):
        for keys in ((), [self.first], (self.first,)*1025, self.first):
            ticket = self.begin()
            self.reject("INVALID", self.observe, ticket, keys)
            self.assertFalse(self.calls)
            self.consumed(ticket)

    def test_limit_cancel_on_first_delivery(self):
        ticket = self.begin()

        def cancel(frame):
            self.session.camera_cancel()
            return self.receive(frame)

        with self.track():
            self.reject("DENIED", self.observe, ticket, (self.first,)*1024, cancel)
        self.assertEqual(len(self.calls), 1)
        self.consumed(ticket)

    def test_wrong_owner_ticket_and_reentry(self):
        ticket = self.begin()
        self.reject("DENIED", self.observe, object())
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(self.reject, "DENIED", self.observe, ticket).result(timeout=10)

        def reenter(frame):
            self.assertTrue(self.session.busy)
            self.reject("BUSY", self.observe, ticket)
            self.reject("BUSY", self.begin)
            return self.receive(frame)

        self.assertEqual(self.observe(ticket, deliver=reenter), 1)
        self.assertEqual(len(self.calls), 1)

    def test_invalid_and_exceptional_delivery_burn_ticket(self):
        for mode in ("not-bool", "exception"):
            ticket = self.begin()

            def fail(frame):
                self.receive(frame)
                if mode == "exception":
                    raise RuntimeError("controlled delivery failure")
                return 1

            with self.track():
                if mode == "exception":
                    with self.assertRaises((RuntimeError, LibraryError)):
                        self.observe(ticket, (self.first,)*2, fail)
                else:
                    self.reject("INVALID", self.observe, ticket, (self.first,)*2, fail)
            self.assertEqual(len(self.calls), 1)
            self.calls.clear()
            self.consumed(ticket)

    def test_cancel_at_probe(self):
        ticket = self.begin()
        phases = []

        def stop(phase, *args):
            phases.append(phase)

        with self.track():
            self.reject("DENIED", self.observe, ticket, None, None, lambda: "probe" in phases, stop)
        self.assertIn("probe", phases)
        self.assertFalse(self.calls)
        self.consumed(ticket)

    def test_expiry_after_decode_before_delivery(self):
        ticket = self.begin()
        read = reader._Video.read
        decoded = []

        def late(video, key):
            frame = read(video, key)
            decoded.append(frame.key)
            self.now += 120.
            return frame

        with patch.object(reader._Video, "read", late):
            self.reject("DENIED", self.observe, ticket)
        self.assertEqual(len(decoded), 1)
        self.assertFalse(self.calls)
        self.consumed(ticket)

    def test_unsupported_decode_does_not_deliver(self):
        ticket = self.begin()
        with patch.object(reader._Video, "read", side_effect=rl_media.IngestError("INVALID", "format")) as fail:
            self.reject("INVALID", self.observe, ticket)
        self.assertTrue(fail.called)
        self.assertFalse(self.calls)
        self.consumed(ticket)

    def test_cancel_from_other_thread(self):
        ticket = self.begin()
        with ThreadPoolExecutor(max_workers=1) as pool:
            def cancel(frame):
                pool.submit(self.session.camera_cancel).result(timeout=5)
                return self.receive(frame)

            with self.track():
                self.reject("DENIED", self.observe, ticket, (self.first,)*2, cancel)
        self.assertEqual(len(self.calls), 1)
        self.consumed(ticket)

    def test_close_connection_during_delivery(self):
        ticket = self.begin()

        def close(frame):
            self.session.close()
            return self.receive(frame)

        with self.track():
            self.reject("DENIED", self.observe, ticket, (self.first,)*2, close)
        self.assertEqual(len(self.calls), 1)
        self.consumed(ticket)

    def test_close_archive_during_delivery(self):
        ticket = self.begin()

        def close(frame):
            self.db.close()
            return self.receive(frame)

        with self.track():
            self.reject("DENIED", self.observe, ticket, (self.first,)*2, close)
        self.assertEqual(len(self.calls), 1)
        self.consumed(ticket)
