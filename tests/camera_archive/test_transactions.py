"""TEST-216. Real NTFS single-writer archives and pinned synthetic sources."""
from contextlib import ExitStack, chdir, closing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / folder) for folder in
                ("src/core", "components", "tests/camera_history", "tests/camera_history_compat")]

import legacy_check
import rl_files as files
import rl_media
from rl_archive import Archive
from rl_library import LibraryError, digest, encode, read_json
from rl_camera.intervals import Evidence, Level, Opinion, Span
from rl_camera_history import changes, legacy
from rl_camera_history.journal import Access, Journal
from test_journal import PLANE


def token():
    return uuid4().hex


def running():
    return False


def progress(*args):
    pass


def scan(video):
    return changes.Scan("control", digest(b"v1"), Level.NORMAL,
                        Evidence(scans=(Span.frames(video, 0, len(video)),)))


def prepared(video, archive, base, op, change=None, rotation=0):
    book = Journal(video, archive, rotation)
    status = Access(archive, base, book.head, video, rotation, True)
    return book.prepare(op, change or scan(video), status)


def label(fp):
    return dict(fingerprint=fp, version=0, labels=legacy_check.LABELS)


def register(db, archive, rev, source, video, work, managed=False):
    staged = None
    if managed:
        directory = work / "staging" / video.fingerprint
        directory.mkdir(parents=True)
        part = directory / "source.part"
        with part.open("xb") as output:
            output.write(files.read(source, source.stat().st_size))
        staged = str(part)
    op = token()
    item = dict(fingerprint=video.fingerprint, name=source.name, source=str(source),
                size=source.stat().st_size, mode="managed" if managed else "reference", staged=staged)
    db.library_commit(archive, rev, op, digest(op.encode()), item, running)
    return op


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import fixtures

        stack = cls.enterClassContext(ExitStack())
        stack.enter_context(patch.object(rl_media, "_BIN", ROOT/"out/app/ddadca0cf491/core/media"))
        cls.examples = fixtures.sources(stack)
        cls.lab = ROOT/".local"/"216-archive"
        stack.enter_context(files.pin(ROOT))
        stack.enter_context(files.pin(ROOT/".local"))
        cls.lab.mkdir(exist_ok=True)
        stack.enter_context(files.pin(cls.lab))
        cls.base = Path(tempfile.mkdtemp(dir=cls.lab))
        stack.enter_context(files.pin(cls.base))
        print("batch", cls.__name__, cls.base.name, flush=True)

    def setUp(self):
        self.work = self.base / self._testMethodName
        self.work.mkdir()
        self.enterContext(files.pin(self.work))
        self.enterContext(chdir(self.work))
        self.root = self.work/"archive"
        self.source, self.video = self.examples[0]
        self.fp = self.video.fingerprint

    def create(self, managed=False):
        self.db = self.enterContext(closing(Archive(create_camera=True)))
        rev, info = self.db.status()
        self.archive = info["archive"]
        self.assertEqual(rev, 0)
        self.assertFalse(info["readOnly"])
        self.import_op = register(self.db, self.archive, 0, self.source, self.video, self.work, managed)

    def reopen(self):
        self.db.close()
        self.db = self.enterContext(closing(Archive()))
        return self.db.status()[0]

    def reject(self, code, func, *args):
        with self.assertRaises(LibraryError) as cm:
            func(*args)
        self.assertEqual(cm.exception.code, code)

    def save(self, op, raw, rev, fp=None, cancel=running):
        return self.db.camera_save(self.archive, rev, op, fp or self.fp, raw, cancel, progress)

    def rows(self, rev, fp=None):
        return self.db.camera_history(self.archive, rev, fp or self.fp)

    def find(self, op, raw):
        return self.db.camera_find(self.archive, op, self.fp, raw)


class Transactions(Case):
    def test_existing_features_never_upgrade_on_open(self):
        for key, features in legacy_check.FEATURES:
            work = self.work / key
            work.mkdir()
            with files.pin(work), chdir(work):
                archive = legacy_check.initialize(work, features)
                with closing(Archive()) as db:
                    register(db, archive, 0, self.source, self.video, work)
                before = legacy_check.snapshot(work)
                with closing(Archive(create_camera=True)) as db:
                    op = token()
                    raw = prepared(self.video, archive, 1, op)
                    self.assertEqual(db.status()[0], 1)
                    self.reject("DENIED", db.camera_save, archive, 1, op, self.fp, raw, running, progress)
                    self.reject("DENIED", db.camera_history, archive, 1, self.fp)
                    self.assertEqual(db.library_rows(archive, 1, 0, 20)[0]["fingerprint"], self.fp)
                self.assertEqual(legacy_check.snapshot(work), before)

    def test_interleaved_and_legacy_association(self):
        self.create(managed=True)
        archive = self.archive
        video = self.video
        fp = self.fp
        second, other = self.examples[1]
        register(self.db, archive, 1, second, other, self.work)
        body = dict(fingerprint=fp, clip=dict(stream=0, firstPts="9000", frames=41,
                    startTicks="0", stopTicks="205000"), version=0, restore=0,
                    answers=legacy_check.ANSWERS, sample=token(), observed=True)
        q = token()
        old = self.db.quality_save(archive, 2, q, body)
        self.assertIsNone(self.rows(3))

        def append(rev, v, action):
            operation = token()
            raw = self.db.camera_prepare(archive, rev, operation, v.fingerprint, action, running, progress)
            result = self.save(operation, raw, rev, v.fingerprint)
            self.assertEqual(result[0], rev+1)
            self.assertEqual(self.reopen(), rev+1)
            self.assertEqual(self.db.camera_find(archive, operation, v.fingerprint, raw), result)
            self.assertEqual(self.rows(rev+1, v.fingerprint).head.revision, rev+1)
            return result[1]["version"]

        a = append(3, video, scan(video))
        b = append(4, other, scan(other))
        self.db.library_annotate(archive, 5, token(), label(fp))
        append(6, other, changes.Adopt(b))
        append(7, video, changes.Adopt(a))
        full = Span.frames(video, 0, len(video))
        append(8, video, changes.Confirm(full))
        append(9, video, changes.Survey(full, (video.key_at(0),), "left", "baseline-a", PLANE, digest(b"v1")))
        court = self.rows(10).courts[0]
        _, row = legacy.resolve(video, archive, video.key_at(0), 3,
                                lambda key, query: self.db.quality_history(key, 10, query))
        append(10, video, changes.Link(video.key_at(0), 3, row, court))
        edit = changes.Edit(Opinion("manual", full, Level.MANUAL, video.key_at(3), "cut"))
        v = append(11, video, edit)
        append(12, video, changes.Undo(v))
        result = self.rows(13)
        self.assertEqual([e.revision for e in result.events], [4, 8, 9, 10, 11, 12, 13])
        self.assertEqual([e.revision for e in self.rows(13, other.fingerprint).events], [5, 7])
        self.assertEqual(result.courts, ())
        self.assertEqual(result.links[0].court, court)
        self.assertEqual(self.db.quality_find(archive, q, body), old)
        page = self.db.quality_history(archive, 13, dict(fingerprint=fp, clip=None, offset=0))
        self.assertIsNone(page["rows"][0]["courtVersion"])
        self.assertIsNone(page["rows"][0]["cameraVersion"])
        self.assertEqual(len(list(self.root.rglob("*.axis"))), 2)
        self.assertEqual(len(list((self.root/"receipts").glob("*.json"))), 14)

    def test_exact_receipt_and_cross_command_reuse(self):
        self.create()
        op = token()
        raw = prepared(self.video, self.archive, 1, op)
        self.assertIsNone(self.find(op, raw))
        result = self.save(op, raw, 1)
        self.assertEqual(result, self.save(op, raw, 1))
        self.assertEqual(result, self.find(op, raw))
        self.reject("CONFLICT", self.find, op, raw+b" ")
        self.reject("CONFLICT", self.db.library_annotate, self.archive, 2, op, label(self.fp))
        self.reject("CONFLICT", self.find, self.import_op, raw)
        state = read_json(self.root/"commits/000000000002.json")[0]["state"]
        self.assertEqual(state["format"], 5)
        self.reject("CONFLICT", self.db.library_find, self.archive, op, state["request"])
        self.reject("STALE", self.rows, 1)
        self.reject("STALE", self.save, token(), raw, 1)
        self.assertEqual(self.reopen(), 2)

    def test_reader_cannot_write_or_promote_itself(self):
        self.create()
        op = token()
        raw = prepared(self.video, self.archive, 1, op)
        with closing(Archive()) as reader:
            self.assertTrue(reader.status()[1]["readOnly"])
            for _ in range(2):
                self.reject("DENIED", reader.camera_save, self.archive, 1, op, self.fp, raw, running, progress)
                self.db.close()
            self.assertEqual(self.reopen(), 1)
            result = self.save(op, raw, 1)
            self.assertEqual(reader.camera_find(self.archive, op, self.fp, raw), result)
            self.assertEqual(reader.camera_history(self.archive, 2, self.fp), self.rows(2))

    def test_mismatched_source_identity_and_rejected_changes(self):
        self.create()
        op = token()
        for raw in (prepared(self.video, self.archive, 1, op, rotation=90),
                    prepared(self.examples[1][1], self.archive, 1, op),
                    prepared(self.video, self.archive, 1, token()),
                    prepared(self.video, self.archive, 1, op, changes.Adopt(1)),
                    prepared(self.video, self.archive, 2, op),
                    prepared(self.video, token(), 1, op)):
            self.reject("INVALID", self.save, op, raw, 1)
            self.assertIsNone(self.find(op, raw))
        self.assertEqual(self.reopen(), 1)
        self.assertIsNone(self.rows(1))
