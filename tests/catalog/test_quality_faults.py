"""109B3d d10a a07. NTFS publication, interrupted writers and invalid history."""
from contextlib import chdir, closing
import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[2]
BASE = ROOT / ".local" / "147-fault"
sys.path.insert(0, str(ROOT / "src/core"))
from rl_archive import Archive
import rl_library as library
from rl_library import LibraryError


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


DATA = b"synthetic quality recovery fixture"
FP = digest(DATA)
OP = "3" * 32
LAST = "000000000003.json"
QUERY = dict(fingerprint=FP, clip=None, offset=0)
SAVED = (3, dict(state="saved", version=3, fingerprint=FP, recordings=1))


def observation(previous):
    clip = dict(stream=1, startTicks="0", stopTicks="3000", firstPts="-500", frames=3)
    answers = dict(court="adjust" if previous else "good", feet="keep", far="keep", shake="keep")
    return dict(fingerprint=FP, clip=clip, version=previous, answers=answers,
                observed=False, sample=("b" if previous else "a") * 32, restore=0)


def request_hash(key, body):
    return digest(encode(dict(op="quality.save", archive=key, body=body)))


def seed(db):
    key = db.status()[1]["archive"]
    src = Path.cwd().parent / "合成.mp4"
    item = dict(fingerprint=FP, name=src.name, size=len(DATA),
                mode="reference", source=str(src), staged=None)
    db.library_commit(key, 0, "1" * 32, digest(b"import"), item, lambda: False)
    db.quality_save(key, 1, "2" * 32, observation(0))
    return key


def interrupt(stage):
    # Only the child seeds this fresh archive. No existing writer is stopped.
    work = Path.cwd().resolve()
    if work.parent.parent != BASE or work.name != "w" or any(work.iterdir()):
        raise ValueError("expected an empty isolated workspace")
    move = library._move
    commit = work / "archive" / "commits" / LAST
    receipt = work / "archive" / "receipts" / LAST

    def publish(source, target):
        if stage == "before" and target == commit:
            os._exit(71)
        move(source, target)
        if (stage == "after" and target == commit) or (stage == "receipt" and target == receipt):
            os._exit(71)

    with closing(Archive()) as db:
        key = seed(db)
        with patch.object(library, "_move", publish):
            db.quality_save(key, 2, OP, observation(2))
    raise AssertionError("publication boundary not reached")


class QualityFaults(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(parents=True, exist_ok=True)
        self.assertEqual(BASE.resolve(), BASE)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=BASE)))
        (folder / "合成.mp4").write_bytes(DATA)
        self.work = folder / "w"
        self.work.mkdir()
        self.enterContext(chdir(self.work))
        self.root = self.work / "archive"
        self.commit = self.root / "commits" / LAST
        self.receipt = self.root / "receipts" / LAST
        self.objects = self.root / "videos" / FP / "quality"
        self.old = self.objects / (digest(encode(observation(0))) + ".json")
        self.new = self.objects / (digest(encode(observation(2))) + ".json")

    def start(self, *, complete=False):
        db = self.enterContext(closing(Archive()))
        self.key = seed(db)
        self.assertEqual(db.status()[0], 2)
        if complete:
            self.assertEqual(db.quality_save(self.key, 2, OP, observation(2)), SAVED)
            db.close()
        return db

    def snapshot(self):
        return {p: (p.stat().st_ino, p.read_bytes()) for p in self.work.parent.rglob("*")
                if p.is_file() and p.name != "writer.lock"}

    def failure(self, expected, fn, *args):
        with self.assertRaises(LibraryError) as caught:
            fn(self.key, *args)
        self.assertEqual(caught.exception.args, expected)

    def check_reopen(self, published):
        # Interrupted writes can leave unrelated private temp files. Only the
        # published chain, source, local mappings and named objects are durable.
        before = {p: value for p, value in self.snapshot().items() if p.suffix != ".tmp"}
        with closing(Archive()) as db:
            hit = db.quality_find(self.key, OP, observation(2))
            self.assertEqual(hit, SAVED if published else None)
            if not published:
                self.assertEqual(db.status()[0], 2)
                rows = db.quality_history(self.key, 2, QUERY)["rows"]
                self.assertEqual([(r["version"], r["answers"]["court"]) for r in rows], [(2, "good")])
                self.assertLessEqual(before.items(), self.snapshot().items())
            # Retry with the same ID and original expected revision, even after repair.
            self.assertEqual(db.quality_save(self.key, 2, OP, observation(2)), SAVED)
            self.assertEqual(db.quality_find(self.key, OP, observation(2)), SAVED)
            self.assertEqual(db.status()[0], 3)
            rows = db.quality_history(self.key, 3, QUERY)["rows"]
            self.assertEqual([(r["version"], r["previous"], r["answers"]["court"]) for r in rows],
                             [(3, 2, "adjust"), (2, 0, "good")])
        self.assertEqual(set(self.objects.glob("*.json")), {self.old, self.new})
        self.assertEqual(self.new.read_bytes(), encode(observation(2)))
        for folder in (self.commit.parent, self.receipt.parent):
            self.assertEqual({p.name for p in folder.glob("*.json")}, {f"{i:012}.json" for i in range(4)})
        parent = self.commit.with_name("000000000002.json")
        state = dict(archive=self.key, format=4, rev=3, parent=digest(parent.read_bytes()), operation=OP,
                     request=request_hash(self.key, observation(2)), fingerprint=FP, quality=self.new.stem)
        self.assertEqual(self.commit.read_bytes(), encode(dict(state=state, sha256=digest(encode(state)))))
        expected = encode(dict(archive=self.key, rev=3, sha256=digest(self.commit.read_bytes())))
        self.assertEqual(self.receipt.read_bytes(), expected)
        self.assertLessEqual(before.items(), self.snapshot().items())

    def full_at_flush(self, directory):
        db = self.start()
        baseline = self.snapshot()
        fsync = os.fsync
        hits = []

        def full(fd):
            # Inject only for this actual NTFS temporary file after write and flush.
            for pending in directory.glob(".*.tmp"):
                if os.path.samestat(os.fstat(fd), pending.stat()):
                    hits.append(pending.stat().st_size)
                    raise OSError(errno.ENOSPC, "injected", str(pending))
            fsync(fd)

        with patch.object(os, "fsync", full):
            self.failure(("NO_SPACE", "space"), db.quality_save, 2, OP, observation(2))
        db.close()
        self.assertEqual(len(hits), 1)
        self.assertGreater(hits[0], 0)
        self.assertLessEqual(baseline.items(), self.snapshot().items())
        self.assertEqual(self.new.exists(), directory != self.objects)
        self.assertFalse(self.commit.exists())
        self.assertFalse(self.receipt.exists())
        self.check_reopen(False)

    def test_object_full(self):
        self.full_at_flush(self.objects)

    def test_commit_full(self):
        self.full_at_flush(self.commit.parent)

    def test_receipt_full_before_commit(self):
        self.full_at_flush(self.receipt.parent)

    def interrupted(self, stage):
        run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(SCRIPT), stage],
                             capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (71, b"", b""))
        self.key = json.loads((self.root / "manifest.json").read_bytes())["archive"]
        self.assertEqual(self.new.read_bytes(), encode(observation(2)))
        self.assertEqual(self.commit.exists(), stage != "before")
        self.assertEqual(self.receipt.exists(), stage == "receipt")
        self.check_reopen(stage != "before")

    def test_exit_before_commit_rename(self):
        self.interrupted("before")

    def test_exit_after_commit_rename(self):
        self.interrupted("after")

    def test_exit_after_receipt_rename(self):
        self.interrupted("receipt")

    def test_wrong_bytes_at_destination_are_not_replaced(self):
        writer = self.start()
        self.new.write_bytes(b"unrelated data")
        before = self.snapshot()
        self.failure(("CONFLICT", "conflict"), writer.quality_save, 2, OP, observation(2))
        self.assertIsNone(writer.quality_find(self.key, OP, observation(2)))
        self.assertEqual(self.snapshot(), before)
        writer.close()
        self.new.rename(self.work / "retained")
        self.check_reopen(False)

    def test_history_changed_during_save_prevents_publication(self):
        writer = self.start()
        old = self.old.read_bytes()
        move = library._move

        def change_prior(source, target):
            move(source, target)
            if target == self.new:
                self.old.write_bytes(old.replace(b'"good"', b'"adjust"'))

        with patch.object(library, "_move", change_prior):
            self.failure(("UNAVAILABLE", "archive"), writer.quality_save, 2, OP, observation(2))
        writer.close()
        self.assertNotEqual(self.old.read_bytes(), old)
        self.assertFalse(self.commit.exists())
        self.assertFalse(self.receipt.exists())
        self.old.write_bytes(old)
        self.check_reopen(False)

    def test_reader_waits_for_writer_repair(self):
        writer = self.start()
        reader = self.enterContext(closing(Archive()))
        self.assertTrue(reader.status()[1]["readOnly"])
        move = library._move
        phases = []

        def protect(source, target):
            if target in (self.commit, self.receipt):
                phases.append(target.parent.name)
                for obj in (self.old, self.new):
                    with self.assertRaises(PermissionError), obj.open("r+b"):
                        pass
                with self.assertRaises(PermissionError):
                    self.objects.rename(self.objects.with_name("moved"))
                if target == self.receipt and len(phases) == 2:
                    raise OSError(errno.ENOSPC, "injected", str(target))
            move(source, target)

        with patch.object(library, "_move", protect):
            self.failure(("NO_SPACE", "space"), writer.quality_save, 2, OP, observation(2))
            self.assertTrue(self.commit.is_file())
            self.assertFalse(self.receipt.exists())
            before = self.snapshot()
            self.blocked_reads(reader)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(writer.quality_find(self.key, OP, observation(2)), SAVED)
        self.assertEqual(phases, ["commits", "receipts", "receipts"])
        self.assertEqual(self.snapshot().keys() - before.keys(), {self.receipt})
        self.assertLessEqual(before.items(), self.snapshot().items())
        self.assertEqual(reader.quality_find(self.key, OP, observation(2)), SAVED)
        self.assertEqual(reader.quality_history(self.key, 3, QUERY)["total"], 2)
        self.assertTrue(reader.status()[1]["readOnly"])

    def blocked_reads(self, db):
        expected = ("UNAVAILABLE", "archive")
        self.failure(expected, db.quality_history, 3, QUERY)
        self.failure(expected, db.quality_find, OP, observation(2))
        self.failure(expected, db.quality_find, "2" * 32, observation(0))

    def reject_damage(self):
        before = self.snapshot()
        with closing(Archive()) as db:
            self.blocked_reads(db)
            self.failure(("UNAVAILABLE", "archive"), db.quality_save, 2, OP, observation(2))
            with self.assertRaises((OSError, ValueError)):
                db.status()
        self.assertEqual(self.snapshot(), before)

    def test_existing_bad_receipt_and_nonfinal_gap_are_not_repaired(self):
        self.start(complete=True)
        original = self.receipt.read_bytes()
        self.receipt.write_bytes(encode(dict(archive=self.key, rev=3, sha256="0" * 64)))
        self.reject_damage()
        self.receipt.write_bytes(original)
        prior = self.receipt.with_name("000000000002.json")
        held = prior.rename(self.work / "prior")
        self.reject_damage()
        held.rename(prior)
        self.check_reopen(True)

    def test_missing_commit_or_object_cannot_fall_back(self):
        self.start(complete=True)
        for target in (self.commit, self.new, self.old):
            with self.subTest(target=target.parent.name, previous=target == self.old):
                held = target.rename(self.work / "held")
                self.reject_damage()
                held.rename(target)
        self.check_reopen(True)

    def test_truncated_manifest_or_commit_blocks_receipt_repair(self):
        self.start(complete=True)
        self.receipt.rename(self.work / "held")
        for target in (self.root / "manifest.json", self.commit):
            with self.subTest(target=target.name):
                raw = target.read_bytes()
                target.write_bytes(raw[:-1])
                self.reject_damage()
                target.write_bytes(raw)
        self.check_reopen(True)

    def test_changed_object_blocks_receipt_repair(self):
        self.start(complete=True)
        self.receipt.rename(self.work / "held")
        for target in (self.new, self.old):
            raw = target.read_bytes()
            target.write_bytes(raw.replace(b'"keep"', b'"good"', 1))
            self.reject_damage()
            target.write_bytes(raw)
        self.check_reopen(True)

    def test_replay_checks_request_and_version_even_with_recomputed_digests(self):
        self.start(complete=True)
        self.receipt.rename(self.work / "held")
        original = self.commit.read_bytes()
        state = json.loads(original)["state"]
        body = observation(2)
        cases = {
            "wrong request": body,
            "wrong fingerprint": dict(body, fingerprint="0" * 64),
            "wrong previous": dict(body, version=0),
            "other clip": dict(body, clip=dict(body["clip"], firstPts="-499")),
            "reused sample": dict(body, sample=observation(0)["sample"]),
            "invalid choice": dict(body, answers=dict(body["answers"], feet="other")),
            "false observation": dict(body, observed=True),
            "restore from import": dict(body, sample=None, restore=1, answers=dict(
                court="adjust", feet="unknown", far="unknown", shake="unknown")),
        }
        for label, forged in cases.items():
            with self.subTest(label=label):
                raw = encode(forged)
                obj = self.objects / (digest(raw) + ".json")
                if not obj.exists():
                    obj.write_bytes(raw)
                request = "0" * 64 if label == "wrong request" else request_hash(self.key, forged)
                revised = dict(state, quality=digest(raw), request=request)
                self.commit.write_bytes(encode(dict(state=revised, sha256=digest(encode(revised)))))
                self.reject_damage()
        self.commit.write_bytes(original)
        with closing(Archive()) as db:
            self.assertEqual(db.quality_find(self.key, OP, body), SAVED)
            self.assertTrue(self.receipt.is_file())


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in ("before", "after", "receipt"):
        interrupt(sys.argv[1])
    else:
        unittest.main(verbosity=2)
