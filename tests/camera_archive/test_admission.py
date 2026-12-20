"""TEST-225A A01–02. Admission and preparation must never publish or repair."""
from contextlib import closing, contextmanager
from copy import copy

from test_transactions import (
    Archive, Case, changes, digest, encode, files, label, prepared, progress,
    register, running, scan, token,
)


class Admission(Case):
    def snapshot(self):
        # The one-byte writer lease is exclusively held. Include local origins
        # and all other files, including unexpected temporary publications.
        return {p.relative_to(self.work).as_posix(): digest(files.read(p, 1048576))
                for p in self.work.rglob("*")
                if files.native(p).is_file() and p != self.root/"writer.lock"}

    @contextmanager
    def unchanged(self):
        before = self.snapshot()
        print("inventory", self._testMethodName, len(before), digest(encode(before)), flush=True)
        try:
            yield
        finally:
            self.assertEqual(self.snapshot(), before)

    def admit(self, rev=1, head=0, kind="scan", cancelled=running):
        return self.db.camera_admit(self.archive, rev, self.fp, head, kind, cancelled)

    def prepare(self, intent, change=None, cancelled=running, notify=progress):
        return self.db.camera_prepare_admitted(
            intent, self.op, scan(self.video) if change is None else change, cancelled, notify)

    def setUp(self):
        super().setUp()
        self.op = token()

    def test_admit_and_prepare_once(self):
        self.create()
        with self.unchanged():
            expected = self.db.camera_prepare(self.archive, 1, self.op, self.fp, scan(self.video),
                                              running, progress)
            intent = self.admit()
            self.assertEqual(self.prepare(intent), expected)
            self.reject("DENIED", self.prepare, intent)
            self.assertIsNone(self.find(self.op, expected))
            self.assertIsNone(self.rows(1))

    def test_never_initialize(self):
        with closing(Archive(create_camera=True)) as db, self.unchanged():
            self.reject("DENIED", db.camera_admit, token(), 0, self.fp, 0, "scan", running)
            self.assertFalse(self.root.exists())

    def test_no_camera_capability(self):
        with closing(Archive()) as db:
            archive = db.status()[1]["archive"]
            register(db, archive, 0, self.source, self.video, self.work)
            with self.unchanged():
                self.reject("DENIED", db.camera_admit, archive, 1, self.fp, 0, "scan", running)

    def test_reader_does_not_inherit_writer(self):
        self.create()
        with closing(Archive()) as reader, self.unchanged():
            self.assertTrue(reader.status()[1]["readOnly"])
            intent = self.admit()
            for _ in range(2):
                self.reject("DENIED", reader.camera_admit, self.archive, 1, self.fp, 0, "scan", running)
                self.reject("DENIED", reader.camera_prepare_admitted,
                            intent, self.op, scan(self.video), running, progress)
                self.db.close()
            self.reject("DENIED", self.prepare, intent)
            self.reject("DENIED", self.admit)
            self.assertEqual(self.reopen(), 1)
            self.reject("DENIED", self.prepare, intent)
            self.assertEqual(self.prepare(self.admit()), prepared(self.video, self.archive, 1, self.op))

    def test_wrong_archive_unregistered_recording_and_stale_head(self):
        self.create()
        with self.unchanged():
            self.reject("DENIED", self.db.camera_admit, token(), 1, self.fp, 0, "scan", running)
            self.reject("MISSING", self.db.camera_admit, self.archive, 1,
                        self.examples[1][1].fingerprint, 0, "scan", running)
            self.reject("STALE", self.admit, 1, 1)
            self.reject("STALE", self.admit, 0)

    def test_strict_inputs(self):
        self.create()
        valid = [self.archive, 1, self.fp, 0, "scan", running]
        bad = (("", "A"*32, None), (False, 1.0, -1, 10**12), ("a", "A"*64, None),
               (False, 0.0, -1, 10**12), ("", "Scan", "scan ", "save", "preview", [], None), (True,))
        with self.unchanged():
            for i, values in enumerate(bad):
                for value in values:
                    args = valid.copy()
                    args[i] = value
                    with self.subTest(field=i, value=value):
                        self.reject("INVALID", self.db.camera_admit, *args)

    def test_exact_action_types(self):
        self.create()
        with self.unchanged():
            for kind in ("adopt", "edit", "adjust", "undo", "confirm", "survey", "remove", "link"):
                with self.subTest(kind=kind):
                    intent = self.admit(kind=kind)
                    self.reject("DENIED", self.prepare, intent, scan(self.video))
                    self.reject("DENIED", self.prepare, intent)
            intent = self.admit()
            self.reject("DENIED", self.prepare, intent, changes.Adopt(1))
            self.reject("DENIED", self.prepare, intent)
            for bad in (b"{}", {"kind": "scan"}, object()):
                intent = self.admit()
                self.reject("INVALID", self.prepare, intent, bad)
                self.reject("DENIED", self.prepare, intent)

    def test_only_latest_original_object(self):
        self.create()
        with self.unchanged():
            old = self.admit()
            current = self.admit()
            for invalid in (old, copy(current), object(), None, b"preview"):
                self.reject("DENIED", self.prepare, invalid)
            self.assertEqual(self.prepare(current), prepared(self.video, self.archive, 1, self.op))

    def test_two_recordings_and_global_head(self):
        self.create(managed=True)
        other, video = self.examples[1]
        register(self.db, self.archive, 1, other, video, self.work)
        op = token()
        self.save(op, prepared(self.video, self.archive, 2, op), 2)
        with self.unchanged():
            self.reject("STALE", self.admit, 3, 0)
            self.reject("STALE", self.db.camera_admit, self.archive, 3, video.fingerprint, 3, "scan", running)
            first = self.admit(3, 3, "adopt")
            second = self.db.camera_admit(self.archive, 3, video.fingerprint, 0, "scan", running)
            self.reject("DENIED", self.prepare, first, changes.Adopt(3))
            self.assertEqual(self.prepare(second, scan(video)), prepared(video, self.archive, 3, self.op))
            first = self.admit(3, 3, "adopt")
        self.db.library_annotate(self.archive, 3, token(), label(video.fingerprint))
        with self.unchanged():
            self.assertEqual(self.rows(4).head.revision, 3)
            self.reject("STALE", self.prepare, first, changes.Adopt(3))
            self.reject("STALE", self.admit, 3, 3, "adopt")
            change = changes.Adopt(3)
            expected = self.db.camera_prepare(self.archive, 4, self.op, self.fp, change, running, progress)
            self.assertEqual(self.prepare(self.admit(4, 3, "adopt"), change), expected)

    def test_no_missing_receipt_repair(self):
        self.create()
        intent = self.admit()
        receipt = self.root/"receipts/000000000001.json"
        receipt.rename(self.work/"held-receipt.json")
        with self.unchanged():
            self.reject("UNAVAILABLE", self.prepare, intent)
            self.reject("UNAVAILABLE", self.admit)
            self.assertFalse(receipt.exists())

    def test_broken_axis_not_an_empty_history(self):
        self.create()
        op = token()
        self.save(op, prepared(self.video, self.archive, 1, op), 1)
        intent = self.admit(2, 2, "adopt")
        axis, = (self.root/"videos"/self.fp/"camera").glob("*.axis")
        original = files.read(axis, 1048576)
        files.native(axis).rename(files.native(self.work/"held.axis"))
        with files.native(axis).open("xb") as stream:
            stream.write(original[:-1] + bytes([original[-1] ^ 1]))
        with self.unchanged():
            self.reject("UNAVAILABLE", self.prepare, intent, changes.Adopt(2))
            self.reject("UNAVAILABLE", self.admit, 2, 2, "adopt")

    def test_cancellation(self):
        self.create()
        with self.unchanged():
            self.reject("DENIED", self.admit, 1, 0, "scan", lambda: True)
            intent = self.admit()
            self.reject("DENIED", self.prepare, intent, None, lambda: True)
            self.reject("DENIED", self.prepare, intent)

    def test_callback_reentry(self):
        self.create()
        seen = []

        def notify(phase, *args):
            if phase == "probe":
                seen.append(phase)
                self.reject("BUSY", self.admit)
                self.reject("BUSY", self.db.library_annotate, self.archive, 1, token(), label(self.fp))

        with self.unchanged():
            result = self.prepare(self.admit(), notify=notify)
            self.assertEqual(seen, ["probe"])
            self.assertEqual(result, prepared(self.video, self.archive, 1, self.op))

    def test_close_during_prepare(self):
        self.create()
        seen = []

        def notify(phase, *args):
            if phase == "probe":
                seen.append(phase)
                self.db.close()

        with self.unchanged():
            self.reject("DENIED", self.prepare, self.admit(), None, running, notify)
            self.assertEqual(seen, ["probe"])
            self.assertEqual(self.reopen(), 1)
