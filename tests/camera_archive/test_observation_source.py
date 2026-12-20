"""TEST-227A. Fresh registered sources only. Replace only per-test copies."""
from contextlib import closing, contextmanager
from dataclasses import replace
from unittest.mock import patch

from test_transactions import Case, LibraryError, files, label, progress, running, scan, token
import rl_inspection
import rl_sources
from rl_imports import ImportSession
from rl_timeline import reader
from rl_timeline.index import Timeline


class SourceBoundary(Case):
    def setUp(self):
        super().setUp()
        self.copy = self.base/(self._testMethodName + ".mp4")
        with self.copy.open("xb") as stream:
            stream.write(files.read(self.source, self.source.stat().st_size))
        self.source = self.copy
        self.create()
        self.session = self.enterContext(closing(ImportSession(self.db)))
        self.pictures = []

    def begin(self, rev=1, head=0):
        return self.session.camera_begin(self.archive, rev, self.fp, head, "edit", running)

    def read(self, ticket):
        def receive(picture):
            self.pictures.append(picture.key)
            return True

        return self.session.camera_observe(ticket, (self.video.key_at(1),), receive, running, progress)

    def test_rewrite_with_same_length(self):
        ticket = self.begin()
        with self.copy.open("r+b") as stream:
            first = stream.read(1)
            stream.seek(0)
            stream.write(bytes([first[0] ^ 1]))
        self.reject("CONFLICT", self.read, ticket)
        self.assertEqual(self.pictures, [])
        self.reject("DENIED", self.read, ticket)
        self.assertEqual(self.db.status()[0], 1)

    def test_missing_mapping(self):
        ticket = self.begin()
        path = self.work/"origins"/self.archive/self.fp/(self.import_op+".json")
        path.rename(self.work/"held-mapping")
        with self.assertRaises(LibraryError):
            self.read(ticket)
        self.assertEqual(self.pictures, [])
        self.reject("DENIED", self.read, ticket)

    def test_global_revision_moved_before_read(self):
        ticket = self.begin()
        self.db.library_annotate(self.archive, 1, token(), label(self.fp))
        self.reject("STALE", self.read, ticket)
        self.assertEqual(self.pictures, [])
        self.reject("DENIED", self.read, ticket)

    def test_changed_rotation_after_commit_or_between_batches(self):
        original = rl_inspection.describe

        def turn(*args, **kwargs):
            video, rotation = original(*args, **kwargs)
            self.assertEqual(rotation, 0)
            return video, 90

        ticket = self.begin()
        self.assertEqual(self.read(ticket), 1)
        with patch.object(rl_inspection, "describe", turn):
            with self.assertRaises(LibraryError):
                self.read(ticket)
        self.reject("DENIED", self.read, ticket)
        op = token()
        raw = self.db.camera_prepare(self.archive, 1, op, self.fp, scan(self.video), running, progress)
        self.save(op, raw, 1)
        with patch.object(rl_inspection, "describe", turn):
            with self.assertRaises(LibraryError):
                self.read(self.begin(2, 2))
        self.assertEqual(self.pictures, [self.video.key_at(1)])

    def test_wrong_decoder_axis_and_key(self):
        original = reader.open_video
        for fault in ("duration", "anchor", "picture", "empty", "truncated"):
            with self.subTest(fault=fault):
                opened = []

                @contextmanager
                def alter(source, *args, **kwargs):
                    with original(source, *args, **kwargs) as real:
                        opened.append(source)
                        index = real.index
                        if fault in ("duration", "anchor"):
                            duration = int(index.duration / index.time_base) - (index._pts[-1] - index._pts[0])
                            anchors = set(memoryview(index._anchors).cast("I"))
                            if fault == "anchor":
                                anchors.symmetric_difference_update({2})
                            else:
                                duration += 1
                            index = Timeline(index.fingerprint, index.stream, index.time_base,
                                             [(pts, i in anchors, duration) for i, pts in enumerate(index._pts)])

                        class Changed:
                            def read(self, key):
                                picture = real.read(key)
                                if fault == "empty":
                                    return replace(picture, height=0, rgb24=b"")
                                if fault == "truncated":
                                    return replace(picture, rgb24=picture.rgb24[:-3])
                                return replace(picture, key=index.key_at(0))

                        proxy = Changed()
                        proxy.index = index
                        yield proxy

                with patch.object(reader, "open_video", alter), self.assertRaises(LibraryError):
                    self.read(self.begin())
                self.assertEqual(len(opened), 1)
                self.assertTrue(opened[0].closed)
                self.assertEqual(self.pictures, [])

    def test_same_handle_and_failed_final_check(self):
        hold, describe, decode = rl_sources._hold, rl_inspection.describe, reader.open_video
        borrowed = []

        def watch(stack, path, changed):
            stream, size, check = hold(stack, path, changed)
            if path != self.copy:
                return stream, size, check
            borrowed.append(stream)

            def guarded():
                check()
                if self.pictures:
                    raise LibraryError("CONFLICT", "changed")

            return stream, size, guarded

        def probing(stream, *args, **kwargs):
            self.assertIs(stream, borrowed[0])
            return describe(stream, *args, **kwargs)

        def decoding(stream, *args, **kwargs):
            self.assertIs(stream, borrowed[0])
            return decode(stream, *args, **kwargs)

        ticket = self.begin()
        with patch.object(rl_sources, "_hold", watch), patch.object(rl_inspection, "describe", probing), \
                patch.object(reader, "open_video", decoding):
            self.reject("CONFLICT", self.read, ticket)
        self.assertEqual(len(self.pictures), 1)
        self.assertTrue(borrowed[0].closed)
        self.reject("DENIED", self.read, ticket)
        self.assertEqual(self.reopen(), 1)
