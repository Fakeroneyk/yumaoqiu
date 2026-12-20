"""TEST-216-06. Real publication boundaries on disposable synthetic archives."""
from contextlib import ExitStack, closing
import errno
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve()
sys.path.insert(0, str(SCRIPT.parent))
from test_transactions import (
    Archive, Case, LibraryError, ROOT, digest, encode, files, prepared, progress,
    read_json, register, rl_media, running,
)
import rl_library as library


_OP = "c"*32
_LAST = "000000000002.json"
_STAGES = ("axis", "event", "commit", "receipt")
_INTERRUPTS = {side+"_"+stage for stage in _STAGES[:3] for side in ("before", "after")} | {"after_receipt"}


def _stage(root, fp, target):
    if target.parent == root/"videos"/fp/"camera" and re.fullmatch("[0-9a-f]{64}", target.stem):
        return {".axis": "axis", ".json": "event"}.get(target.suffix)
    if target == root/"commits"/_LAST:
        return "commit"
    if target == root/"receipts"/_LAST:
        return "receipt"
    return None


def _interrupt(point):
    """This child may only create its own empty test fixture, never open a prior one."""
    import fixtures

    work = Path.cwd().resolve()
    if (point not in _INTERRUPTS or work.parent.parent != ROOT/".local"/"216-archive"
            or not re.fullmatch(r"tmp[a-z0-9_]{8}", work.parent.name)
            or work.name != "test_exit_"+point or any(work.iterdir())):
        raise ValueError("expected fresh interrupt fixture")
    with ExitStack() as stack:
        stack.enter_context(files.pin(work.parent))
        stack.enter_context(files.pin(work))
        stack.enter_context(patch.object(rl_media, "_BIN", ROOT/"out/app/ddadca0cf491/core/media"))
        source, video = fixtures.sources(stack)[0]
        db = stack.enter_context(closing(Archive(create_camera=True)))
        rev, info = db.status()
        if rev or info["readOnly"]:
            raise ValueError("unexpected initial state")
        archive = info["archive"]
        register(db, archive, 0, source, video, work)
        raw = prepared(video, archive, 1, _OP)
        move = library._move

        def stop(pending, target):
            stage = _stage(work/"archive", video.fingerprint, target)
            if stage and point == "before_"+stage:
                os._exit(71)
            move(pending, target)
            if stage and point == "after_"+stage:
                os._exit(71)

        with patch.object(library, "_move", stop):
            db.camera_save(archive, 1, _OP, video.fingerprint, raw, running, progress)
    raise AssertionError("publication boundary not reached")


class CameraFaults(Case):
    def setUp(self):
        super().setUp()
        self.objects = self.root/"videos"/self.fp/"camera"
        self.commit = self.root/"commits"/_LAST
        self.receipt = self.root/"receipts"/_LAST

    def snapshot(self):
        # The one-byte lease remains locked during concurrent reads.
        return {p.relative_to(self.root): digest(files.read(p, 1048576))
                for p in self.root.rglob("*") if files.native(p).is_file() and p.name != "writer.lock"}

    def publication(self, count):
        """Inspect physical evidence before any reopen can repair the last receipt."""
        for i, suffix in enumerate(("axis", "json")):
            objects = list(self.objects.glob("*."+suffix))
            self.assertEqual(len(objects), int(count > i), suffix)
            for path in objects:
                self.assertEqual(path.stem, digest(files.read(path, 1048576)))
        for folder, visible in (("commits", count >= 3), ("receipts", count >= 4)):
            self.assertEqual({p.name for p in (self.root/folder).glob("*.json")},
                             {f"{i:012}.json" for i in range(2+visible)})
        if count >= 3:
            envelope, commit_sha = read_json(self.commit)
            state = envelope["state"]
            self.assertEqual(envelope["sha256"], digest(encode(state)))
            self.assertEqual((state["archive"], state["format"], state["rev"], state["operation"],
                              state["fingerprint"]), (self.archive, 5, 2, _OP, self.fp))
            if count >= 4:
                self.assertEqual(read_json(self.receipt)[0], dict(archive=self.archive, rev=2, sha256=commit_sha))

    def finish(self, count):
        self.publication(count)
        before = self.snapshot()
        visible = count >= 3
        self.assertEqual(self.reopen(), 2 if visible else 1)
        result = self.find(_OP, self.raw)
        if visible:
            self.assertEqual(result[0], 2)
            self.assertEqual([e.revision for e in self.rows(2).events], [2])
        else:
            self.assertIsNone(result)
            self.assertIsNone(self.rows(1))
        after = self.snapshot()
        self.assertLessEqual(before.items(), after.items())
        self.assertEqual(after.keys()-before.keys(),
                         {self.receipt.relative_to(self.root)} if count == 3 else set())
        # A user retry before publication saves once. After publication it may
        # only return the already committed result for this exact request.
        retry = self.save(_OP, self.raw, 1)
        if visible:
            self.assertEqual(result, retry)
        self.assertEqual(retry[0], 2)
        self.assertEqual(retry[1]["version"], 2)
        self.assertEqual(self.save(_OP, self.raw, 1), retry)
        self.assertEqual(self.reopen(), 2)
        self.assertEqual(self.find(_OP, self.raw), retry)
        self.assertEqual([e.revision for e in self.rows(2).events], [2])
        self.publication(4)
        self.assertLessEqual(after.items(), self.snapshot().items())

    def interrupted(self, point):
        child = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(SCRIPT), "--cut", point],
            cwd=self.work, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
        self.assertEqual((child.returncode, child.stdout, child.stderr), (71, b"", b""))
        self.archive = read_json(self.root/"manifest.json")[0]["archive"]
        self.raw = prepared(self.video, self.archive, 1, _OP)
        self.db = self.enterContext(closing(Archive()))
        side, stage = point.split("_")
        self.finish(_STAGES.index(stage) + int(side == "after"))

    def test_exit_before_axis(self):
        self.interrupted("before_axis")

    def test_exit_after_axis(self):
        self.interrupted("after_axis")

    def test_exit_before_event(self):
        self.interrupted("before_event")

    def test_exit_after_event(self):
        self.interrupted("after_event")

    def test_exit_before_commit(self):
        self.interrupted("before_commit")

    def test_exit_after_commit(self):
        self.interrupted("after_commit")

    def test_exit_after_receipt(self):
        self.interrupted("after_receipt")

    def full(self, phase):
        move = library._move
        attempts = []

        def inject(pending, target):
            stage = _stage(self.root, self.fp, target)
            if stage:
                attempts.append(stage)
                if stage == phase:
                    self.assertGreater(os.fstat(pending.fileno()).st_size, 0)
                    raise OSError(errno.ENOSPC, "injected full volume")
            move(pending, target)

        self.raw = prepared(self.video, self.archive, 1, _OP)
        before = self.snapshot()
        with patch.object(library, "_move", inject), self.assertRaises(LibraryError) as caught:
            self.save(_OP, self.raw, 1)
        self.assertEqual((caught.exception.code, caught.exception.hint), ("NO_SPACE", "space"))
        self.assertEqual(tuple(attempts), _STAGES[:_STAGES.index(phase)+1])
        self.assertLessEqual(before.items(), self.snapshot().items())
        self.publication(_STAGES.index(phase))

    def test_full_at_axis(self):
        self.create()
        self.full("axis")
        self.finish(0)

    def test_full_at_event(self):
        self.create()
        self.full("event")
        self.finish(1)

    def test_full_at_commit(self):
        self.create()
        self.full("commit")
        self.finish(2)

    def test_full_at_receipt(self):
        self.create()
        self.full("receipt")
        self.finish(3)

    def blocked(self, db):
        for method, args in ((db.camera_find, (_OP, self.fp, self.raw)), (db.camera_history, (2, self.fp))):
            with self.assertRaises(LibraryError) as caught:
                method(self.archive, *args)
            self.assertEqual((caught.exception.code, caught.exception.hint), ("UNAVAILABLE", "archive"))

    def test_reader_cannot_repair_then_sees_writer_receipt(self):
        self.create()
        with closing(Archive()) as reader:
            self.assertTrue(reader.status()[1]["readOnly"])
            self.full("receipt")
            before = self.snapshot()
            self.blocked(reader)
            self.assertEqual(self.snapshot(), before)
            saved = self.find(_OP, self.raw)
            self.assertEqual(saved[0], 2)
            self.publication(4)
            after = self.snapshot()
            self.assertEqual(after.keys()-before.keys(), {self.receipt.relative_to(self.root)})
            self.assertLessEqual(before.items(), after.items())
            self.assertEqual(reader.camera_find(self.archive, _OP, self.fp, self.raw), saved)
            self.assertEqual(reader.camera_history(self.archive, 2, self.fp), self.rows(2))
            self.assertTrue(reader.status()[1]["readOnly"])
        self.finish(4)

    def damaged(self, suffix):
        self.create()
        self.full("receipt")
        self.db.close()
        path, = self.objects.glob("*."+suffix)
        raw = files.read(path, 1048576)
        # Only the newly created, unreceipted test object is altered. Keep the
        # same length and preserve the original separately for manual review.
        library.write_new(self.work/("original."+suffix), raw)
        with files._file(path, writable=True) as stream:
            stream.seek(len(raw)//2)
            self.assertEqual(stream.write(bytes([raw[len(raw)//2] ^ 1])), 1)
            os.fsync(stream.fileno())
        changed = files.read(path, 1048576)
        self.assertEqual(len(raw), len(changed))
        self.assertNotEqual(raw, changed)
        before = self.snapshot()
        with closing(Archive()) as db:
            self.blocked(db)
            with self.assertRaises((OSError, ValueError)):
                db.status()
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.snapshot(), before)

    def test_bad_axis_prevents_repair(self):
        self.damaged("axis")

    def test_bad_event_prevents_repair(self):
        self.damaged("json")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--cut":
        _interrupt(sys.argv[2])
    else:
        unittest.main(verbosity=2)
