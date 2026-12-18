"""TEST-109A a02,a04,a06-a10. Private synthetic data and real NTFS commits."""
from contextlib import chdir, closing
import ctypes
from ctypes import wintypes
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
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[2]
BASE = PROJECT / ".local" / "109a-library"
sys.path.insert(0, str(PROJECT / "src/core"))
try:
    import rl_library
    from rl_archive import Archive
    from rl_library import LibraryError
finally:
    sys.path.pop(0)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def extended(path):
    # Fixtures and cleanup may themselves cross MAX_PATH. Archive inputs must
    # still be ordinary absolute DOS paths.
    return Path("\\\\?\\" + str(path))


def handles():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    count = wintypes.DWORD()
    if not kernel.GetProcessHandleCount(wintypes.HANDLE(-1), ctypes.byref(count)):
        raise ctypes.WinError(ctypes.get_last_error())
    return count.value


def files(folder):
    # The active writer owns an exclusive byte lock. Verify the identity and
    # length of that file, content for every other file.
    folder = extended(folder)
    return {str(f.relative_to(folder)): (f.read_bytes() if f.name != "writer.lock"
                                         else (f.stat().st_ino, f.stat().st_size))
            for f in folder.rglob("*") if f.is_file()}


def active():
    return False


class Library(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(parents=True, exist_ok=True)
        scratch = self.enterContext(tempfile.TemporaryDirectory(dir=extended(BASE)))
        tmp = Path(scratch.removeprefix("\\\\?\\"))
        self.sources = tmp / "测试 来源"
        self.sources.mkdir()
        self.work = tmp / "临时 档案"
        self.work.mkdir()
        self.enterContext(chdir(self.work))
        self.root = self.work / "archive"
        self.db = self.open()
        rev, res = self.db.status()
        self.assertEqual((rev, res["recordings"], res["readOnly"]), (0, 0, False))
        self.key = res["archive"]

    def open(self):
        return self.enterContext(closing(Archive()))

    def item(self, data=b"synthetic", name="录像 A.mp4", mode="managed"):
        source = self.sources / name
        source.write_bytes(data)
        staged = None
        if mode == "managed":
            dest = self.work / "staging" / sha(uuid4().bytes) / "source.part"
            extended(dest.parent).mkdir(parents=True)
            extended(dest).write_bytes(data)
            staged = str(dest)
        return dict(fingerprint=sha(data), name=name, size=len(data), mode=mode,
                    source=str(source), staged=staged)

    def commit(self, item, rev=0, op=None, cancelled=active):
        op = op or uuid4().hex
        return self.db.library_commit(self.key, rev, op, sha(op.encode()), item, cancelled)

    def error(self, code, fn, *args):
        with self.assertRaises(LibraryError) as fail:
            fn(*args)
        self.assertEqual(fail.exception.code, code)
        self.assertNotIn(str(self.work), str(fail.exception))
        return fail.exception.hint

    def test_managed_copy_local_mapping_and_reopen(self):
        item = self.item()
        fp = item["fingerprint"]
        self.assertEqual(self.commit(item), (1, dict(fingerprint=fp, mode="managed",
                                                     duplicate=False, recordings=1)))
        self.assertEqual((self.root / "videos" / fp / "source.mp4").read_bytes(), b"synthetic")
        self.assertEqual(Path(item["source"]).read_bytes(), b"synthetic")
        self.assertFalse(Path(item["staged"]).exists())
        archive_json = [json.loads(v) for k, v in files(self.root).items() if k.endswith(".json")]
        self.assertNotIn(encode(str(self.sources))[1:-1], encode(archive_json))
        mappings = [json.loads(v) for k, v in files(self.work / "origins").items()
                    if k.endswith(".json")]
        self.assertIn(encode(item["source"]), encode(mappings))
        self.db.close()
        again = self.open()
        self.assertEqual(again.status(), (1, dict(archive=self.key, readOnly=False, recordings=1)))
        self.assertEqual(again.library_rows(self.key, 1, 0, 20),
                         [{k: item[k] for k in ("name", "mode", "fingerprint", "size")}])

    def test_reference_alias_upgrade_without_downgrade(self):
        first = self.item(mode="reference")
        fp = first["fingerprint"]
        self.commit(first)
        folder = self.root / "videos" / fp
        self.assertFalse((folder / "source.mp4").exists())
        alias = self.item(name="练习.mov", mode="reference")
        self.assertTrue(self.commit(alias, rev=1)[1]["duplicate"])
        self.assertEqual(self.db.status()[1]["recordings"], 1)
        all_events = encode([json.loads(b) for b in files(folder).values()])
        for name in (first["name"], alias["name"]):
            self.assertIn(encode(name), all_events)
        promoted = self.item()
        self.assertEqual(self.commit(promoted, rev=2),
                         (3, dict(fingerprint=fp, mode="managed", duplicate=True, recordings=1)))
        stored = folder / "source.mp4"
        before = stored.stat().st_ino
        self.assertEqual(self.commit(alias, rev=3)[1]["mode"], "managed")
        same = self.item(name="又一个.mov")
        self.assertEqual(self.commit(same, rev=4)[1]["mode"], "managed")
        self.assertEqual(stored.stat().st_ino, before)
        self.assertEqual(stored.read_bytes(), Path(same["staged"]).read_bytes())
        self.assertEqual(len(self.db.library_rows(self.key, 5, 0, 10)), 1)

    def test_same_path_changed_content_matches_distinct_identities(self):
        first = self.item(b"1111", mode="reference")
        self.commit(first)
        second = self.item(b"2222", mode="reference")
        self.assertFalse(self.commit(second, rev=1)[1]["duplicate"])
        Path(first["source"]).rename(self.sources / "moved.mp4")
        self.assertEqual([x["fingerprint"] for x in self.db.library_rows(self.key, 2, 0, 2)],
                         [second["fingerprint"], first["fingerprint"]])
        self.assertEqual(self.db.status()[1]["recordings"], 2)

    def test_replay_checked_before_revision_and_does_not_need_stage(self):
        first, op = self.item(), uuid4().hex
        sig = sha(op.encode())
        self.assertIsNone(self.db.library_find(self.key, op, sig))
        res = self.commit(first, op=op)
        self.commit(self.item(data=b"other"), rev=1)
        snap = files(self.work)
        self.assertEqual(self.commit(first, op=op), res)
        self.assertEqual(self.open().library_find(self.key, op, sig), res)
        self.error("CONFLICT", self.db.library_find, self.key, op, "0" * 64)
        self.error("CONFLICT", self.db.library_commit, self.key, 0, op, "0" * 64, first, active)
        self.error("STALE", self.commit, first)
        self.assertEqual(files(self.work), snap)

    def test_reader_refresh_and_block_writes(self):
        self.commit(self.item())
        reader = self.open()
        self.assertTrue(reader.status()[1]["readOnly"])
        second = self.item(b"other")
        self.error("DENIED", reader.library_commit, self.key, 1, uuid4().hex, "1" * 64, second, active)
        self.commit(second, rev=1)
        self.error("STALE", reader.library_rows, self.key, 1, 0, 20)
        self.assertEqual(len(reader.library_rows(self.key, 2, 0, 20)), 2)
        self.db.close()
        self.assertTrue(reader.status()[1]["readOnly"])
        self.error("DENIED", reader.library_commit, self.key, 2, uuid4().hex, "1" * 64, second, active)

    def test_pagination_order_and_strict_types(self):
        fps = []
        for n in range(6):
            item = self.item(bytes([n]), mode="reference")
            self.commit(item, rev=n)
            fps.insert(0, item["fingerprint"])
        self.assertEqual([r["fingerprint"] for r in self.db.library_rows(self.key, 6, 2, 2)], fps[2:4])
        self.assertEqual(self.db.library_rows(self.key, 6, 9, 50), [])
        for rev, off, count in [(6, True, 3), (6, -1, 3), (6, 0, 51), (6, 0, 0), (6, 0, 2.0),
                                (True, 0, 3), (6.0, 0, 3)]:
            self.error("INVALID", self.db.library_rows, self.key, rev, off, count)
        self.error("DENIED", self.db.library_rows, "b" * 32, 6, 0, 20)

    def test_bad_input_does_not_enter_archive(self):
        item = self.item()
        saved = files(self.root)
        for bad in (dict(item, size=True), dict(item, size=0), dict(item, mode="bad"),
                    dict(item, name="../x"), dict(item, name="x:ads"), dict(item, name="NUL.mp4"),
                    dict(item, name="other.mp4"), dict(item, fingerprint="A" * 64),
                    dict(item, mode="reference"), dict(item, extra=True),
                    dict(item, source=r"\\server.invalid\fake\录像 A.mp4"),
                    dict(item, source=r"C:\in\..\录像 A.mp4"),
                    dict(item, staged=item["source"]), dict(item, staged=None),
                    dict(item, staged=str(Path(item["staged"]).parent / ".." / "source.part"))):
            with self.subTest(bad=set(bad)), self.assertRaises(LibraryError):
                self.commit(bad)
            self.assertEqual(files(self.root), saved)
        self.assertEqual(Path(item["source"]).read_bytes(), b"synthetic")

    def test_reject_staged_and_existing_target_corruption(self):
        item = self.item()
        stage = Path(item["staged"])
        stage.write_bytes(b"SYNTHETIC")
        with self.assertRaises(LibraryError):
            self.commit(item)
        self.assertEqual(stage.read_bytes(), b"SYNTHETIC")
        self.assertEqual(self.db.status()[0], 0)
        stage.write_bytes(b"synthetic")
        folder = self.root / "videos" / item["fingerprint"]
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "source.mp4"
        target.write_bytes(b"unrelated")
        self.error("CONFLICT", self.commit, item)
        self.assertEqual(target.read_bytes(), b"unrelated")
        self.assertTrue(stage.exists())
        self.assertEqual(self.db.status()[0], 0)

    def test_cancel_before_and_after_staging_without_revision(self):
        item = self.item()
        self.assertEqual(self.error("DENIED", self.commit, item, 0, None, lambda: True), "cancelled")
        target = self.root / "videos" / item["fingerprint"] / "source.mp4"
        self.assertEqual(self.error("DENIED", self.commit, item, 0, None, target.exists), "cancelled")
        self.assertTrue(target.exists())
        self.assertEqual(self.db.status()[0], 0)
        self.assertEqual(self.db.library_rows(self.key, 0, 0, 20), [])
        self.assertEqual(self.commit(self.item())[1]["recordings"], 1)

    def test_do_not_claim_cancel_after_publication(self):
        target = self.root / "commits" / "000000000001.json"
        self.assertEqual(self.commit(self.item(), cancelled=target.exists)[0], 1)
        self.assertEqual(self.db.status()[0], 1)

    def test_disk_full_prior_to_manifest_publish(self):
        item = self.item()
        with patch("os.fsync", side_effect=OSError(errno.ENOSPC, "simulated")):
            self.error("NO_SPACE", self.commit, item)
        self.assertEqual(self.db.status()[0], 0)
        self.assertEqual(Path(item["source"]).read_bytes(), b"synthetic")
        self.assertEqual(self.commit(self.item())[0], 1)

    def test_tampered_metadata_blocks_repair(self):
        item = self.item()
        self.commit(item)
        receipt = self.root / "receipts" / "000000000001.json"
        prior = receipt.read_bytes()
        receipt.rename(self.work / "retained")
        folder = self.root / "videos" / item["fingerprint"]
        obj, = extended(folder).rglob("*.json")
        raw = obj.read_bytes()
        obj.write_bytes(b"{}")
        self.db.close()
        again = self.open()
        with self.assertRaises((ValueError, OSError)):
            again.status()
        self.assertFalse(receipt.exists())
        obj.write_bytes(raw)
        video = folder / "source.mp4"
        video.write_bytes(b"SYNTHETIC")
        with self.assertRaises((ValueError, OSError)):
            again.status()
        self.assertFalse(receipt.exists())
        video.write_bytes(b"synthetic")
        self.assertEqual(again.status()[0], 1)
        self.assertEqual(receipt.read_bytes(), prior)

    def test_unknown_target_at_publication_is_preserved(self):
        item = self.item()
        target = self.root / "commits" / "000000000001.json"
        original = rl_library._move

        def race(src, dst):
            if dst == target:
                target.write_bytes(b"unknown")
            return original(src, dst)

        with patch.object(rl_library, "_move", race), self.assertRaises(LibraryError):
            self.commit(item)
        self.assertEqual(target.read_bytes(), b"unknown")
        self.assertFalse((self.root / "receipts" / target.name).exists())

    def test_published_objects_held_until_manifest_publication(self):
        item = self.item()
        attempted = set()

        def interfere():
            if not list((self.root / "commits").glob(".*.tmp")):
                return False
            objects = [*extended(self.root).glob("videos/*/*.json"),
                       *extended(self.work).glob("origins/*/*/*.json"),
                       *extended(self.root).glob("commits/.*.tmp"),
                       *extended(self.root).glob("receipts/.*.tmp")]
            for obj in objects:
                attempted.add(obj)
                with self.assertRaises(PermissionError):
                    obj.write_bytes(b"unexpected")
            return False

        self.assertEqual(self.commit(item, cancelled=interfere)[0], 1)
        self.assertEqual(len(attempted), 4)
        self.assertEqual(self.db.status()[0], 1)

    def test_receipt_changed_after_verification_must_not_publish(self):
        import rl_archive
        original = rl_archive._write_new

        def changed(path, data):
            original(path, data)
            if path.parent.name == "receipts":
                path.write_bytes(b"unexpected")

        with patch("rl_archive._write_new", changed):
            self.error("UNAVAILABLE", self.commit, self.item())
        self.assertEqual(self.db.status()[0], 0)

    def test_same_file_name_of_unrelated_origin_cannot_be_replaced(self):
        item, op = self.item(mode="reference"), uuid4().hex
        folder = self.work / "origins" / self.key / item["fingerprint"]
        folder.mkdir(parents=True)
        prior = folder / (op + ".json")
        prior.write_bytes(b"existing")
        self.error("CONFLICT", self.commit, item, 0, op)
        self.assertEqual(self.db.status()[0], 0)
        self.assertEqual(prior.read_bytes(), b"existing")

    def test_failed_receipt_publication_recovers_the_committed_operation(self):
        item, op = self.item(), uuid4().hex
        target = self.root / "receipts" / "000000000001.json"
        original = rl_library._move

        def failure(src, dst):
            if dst == target:
                raise OSError(errno.ENOSPC, "simulated")
            return original(src, dst)

        with patch.object(rl_library, "_move", failure):
            self.error("NO_SPACE", self.commit, item, 0, op)
        self.assertFalse(target.exists())
        self.assertTrue((self.root / "commits" / target.name).is_file())
        found = self.db.library_find(self.key, op, sha(op.encode()))
        self.assertTrue(target.exists())
        self.assertEqual(self.commit(item, op=op), found)
        self.assertEqual(self.db.status()[0], 1)

    def test_protect_history_and_directories_across_both_publications_and_repair(self):
        old = self.item(b"previous")
        self.commit(old)
        new = self.item(b"current", "new.mov")
        commits, receipts = self.root / "commits", self.root / "receipts"
        videos = self.root / "videos"
        previous = videos / old["fingerprint"]
        current = videos / new["fingerprint"]
        name = "000000000002.json"
        move = rl_library._move
        phases = []
        attempts = []

        def pause(handle, target):
            if target.name == name:
                phases.append(target.parent.name)
                for directory in [videos, previous, current]:
                    try:
                        directory.rename(directory.with_name("renamed"))
                    except PermissionError:
                        pass
                    else:
                        directory.with_name("renamed").rename(directory)
                        attempts.append((len(phases), directory.name))
                targets = [self.root / "manifest.json", *commits.glob("*.json"),
                           *receipts.glob("*.json"), previous / "source.mp4", current / "source.mov",
                           *previous.glob("*.json"), *current.glob("*.json")]
                self.assertEqual(len(targets), 9 + int(target.parent == receipts))
                for path in targets:
                    try:
                        with extended(path).open("r+b"):
                            attempts.append((len(phases), path.name))
                    except PermissionError:
                        pass
                if len(phases) == 2:
                    raise OSError(errno.ENOSPC, "temporary receipt failure")
            return move(handle, target)

        with patch.object(rl_library, "_move", pause):
            self.error("NO_SPACE", self.commit, new, 1)
            self.assertFalse((receipts / name).exists())
            self.db.close()
            self.assertEqual(self.open().status()[0], 2)
            self.assertTrue((receipts / name).exists())
        self.assertEqual(phases, ["commits", "receipts", "receipts"])
        self.assertEqual(attempts, [])

    def test_reader_cannot_use_unprotected_commit_during_receipt_publish(self):
        reader = self.open()
        self.assertTrue(reader.status()[1]["readOnly"])
        move = rl_library._move
        seen = []

        def pause(handle, target):
            if target.parent == self.root / "receipts":
                seen.append(self.error("BUSY", reader.library_rows, self.key, 1, 0, 20))
            return move(handle, target)

        with patch.object(rl_library, "_move", pause):
            self.commit(self.item())
        self.assertEqual(seen, ["busy"])
        self.assertEqual(len(reader.library_rows(self.key, 1, 0, 20)), 1)
        self.assertTrue(reader.status()[1]["readOnly"])

    def test_history_over_crt_limit_and_failure_releases_handles(self):
        commits, receipts = self.root / "commits", self.root / "receipts"
        parent = sha((commits / "000000000000.json").read_bytes())
        for rev in range(1, 1031):
            name = f"{rev:012}.json"
            state = dict(archive=self.key, format=1, rev=rev, operation="synthetic",
                         parent=parent, recordings=[])
            record = encode(dict(state=state, sha256=sha(encode(state))))
            (commits / name).write_bytes(record)
            parent = sha(record)
            (receipts / name).write_bytes(encode(dict(archive=self.key, rev=rev, sha256=parent)))
        item = self.item(mode="reference")
        baseline = handles()
        samples = []

        def cancel_last():
            if list(commits.glob(".*.tmp")):
                samples.append(handles())
                return True
            return False

        self.error("DENIED", self.commit, item, 1030, None, cancel_last)
        self.assertLessEqual(handles(), baseline + 2)
        with (receipts / name).open("r+b"):
            self.error("BUSY", self.commit, item, 1030)
        self.assertLessEqual(handles(), baseline + 2)
        self.assertEqual(self.commit(item, 1030)[0], 1031)
        self.assertLessEqual(handles(), baseline + 2)
        self.assertEqual(len(samples), 1)
        self.assertGreater(samples[0] - baseline, 2048)

    def test_long_local_paths_publish_repair_and_reopen(self):
        data = b"long-path"
        work = self.work / ("w" * (229 - len(str(self.work))))
        work.mkdir()
        source = self.sources / ("s" * (265 - len(str(self.sources))) + ".mp4")
        extended(source).write_bytes(data)
        stage = work / "staging" / ("b" * 64) / (uuid4().hex + ".part")
        extended(stage.parent).mkdir(parents=True)
        extended(stage).write_bytes(data)
        item = dict(mode="managed", source=str(source), name=source.name, size=len(data),
                    staged=str(stage), fingerprint=sha(data))
        op = uuid4().hex
        with chdir(work):
            with closing(Archive()) as db:
                key = db.status()[1]["archive"]
                self.assertEqual(db.library_commit(key, 0, op, "a" * 64, item, active)[0], 1)
            root = work / "archive"
            receipt = extended(root / "receipts" / "000000000001.json")
            expected = receipt.read_bytes()
            receipt.rename(extended(work / "retained"))
            with closing(Archive()) as again:
                self.assertEqual(again.status()[0], 1)
                self.assertEqual(again.library_rows(key, 1, 0, 1)[0]["name"], source.name)
                self.assertEqual(receipt.read_bytes(), expected)
            mapping = work / "origins" / key / sha(data) / (op + ".json")
            self.assertEqual(json.loads(extended(mapping).read_bytes())["source"], str(source))
            self.assertEqual(extended(root / "videos" / sha(data) / "source.mp4").read_bytes(), data)
            self.assertEqual(extended(source).read_bytes(), data)
            self.assertFalse(extended(stage).exists())

    def test_duplicate_wrong_existing_content_and_missing_mapping(self):
        item = self.item()
        part = Path(item["staged"])
        other = part.with_name(uuid4().hex + ".part")
        part.rename(other)
        self.commit(dict(item, staged=str(other)))
        (self.work / "origins").rename(self.work / "moved_origins")
        self.assertEqual(self.db.library_rows(self.key, 1, 0, 10)[0]["mode"], "managed")
        stored = self.root / "videos" / item["fingerprint"] / "source.mp4"
        stored.write_bytes(b"SYNTHETIC")
        self.error("CONFLICT", self.commit, self.item(), 1)
        self.assertEqual(stored.read_bytes(), b"SYNTHETIC")
        self.assertEqual(self.db.status()[0], 1)

    def test_legacy_hash_only_snapshots_do_not_gain_invented_rows(self):
        old = self.root / "commits" / "000000000000.json"
        state = dict(archive=self.key, format=1, rev=1, operation="synthetic",
                     parent=sha(old.read_bytes()), recordings=["e" * 64])
        record = encode(dict(state=state, sha256=sha(encode(state))))
        target = old.with_name("000000000001.json")
        target.write_bytes(record)
        receipt = self.root / "receipts" / target.name
        receipt.write_bytes(encode(dict(archive=self.key, rev=1, sha256=sha(record))))
        saved = files(self.root)
        self.assertEqual(self.db.status()[1]["recordings"], 1)
        self.error("UNAVAILABLE", self.db.library_rows, self.key, 1, 0, 20)
        self.error("UNAVAILABLE", self.commit, self.item(), 1)
        self.assertEqual(files(self.root), saved)

    def test_closed_writer_cannot_reenter(self):
        self.db.close()
        writer = self.open()
        self.assertFalse(writer.status()[1]["readOnly"])
        self.error("UNAVAILABLE", self.commit, self.item())
        self.assertEqual(writer.status()[0], 0)

    def test_unsafe_display_names_never_enter_archive(self):
        item = self.item(mode="reference")
        digits = [0x7f, 0x061c, 0x200e, 0x200f, *range(0x202a, 0x202f), *range(0x2066, 0x206a)]
        for name in ["trailing.mp4.", "trailing.mp4 ", *(f"a{chr(n)}b.mp4" for n in digits)]:
            with self.subTest(code=ascii(name)):
                bad = dict(item, name=name, source=str(self.sources / name))
                before = self.db.status()[0]
                self.error("INVALID", self.commit, bad, before)
                self.assertEqual(self.db.status()[0], before)

    def test_reject_malformed_revision_and_hashes(self):
        item = self.item()
        for op, digest in [(None, "f" * 64), ([], "b" * 64), ("a" * 31, "f" * 64),
                           ("A" * 32, "f" * 64), ("a" * 32, []), ("a" * 32, "a" * 63)]:
            self.error("INVALID", self.db.library_commit, self.key, 0, op, digest, item, active)
            self.error("INVALID", self.db.library_find, self.key, op, digest)
        self.error("INVALID", self.commit, item, False)
        self.assertEqual(self.db.status()[0], 0)

    def test_tampered_sealed_event_rejected_on_reopen(self):
        self.commit(self.item())
        self.db.close()
        file = self.root / "commits" / "000000000001.json"
        receipt = self.root / "receipts" / file.name
        state = json.loads(file.read_bytes())["state"]
        for patch_obj in ({"format": 1}, {"format": True}, {"record": "b" * 64},
                          {"request": "C" * 64}, {"operation": "x/y"}, {"extra": 0},
                          {"fingerprint": "../private"}, {"rev": True}):
            with self.subTest(change=patch_obj):
                edited = dict(state, **patch_obj)
                wire = encode(dict(state=edited, sha256=sha(encode(edited))))
                file.write_bytes(wire)
                receipt.write_bytes(encode(dict(archive=self.key, rev=1, sha256=sha(wire))))
                self.assertRaises((ValueError, OSError), self.open().status)

    def test_replaced_object_temp_cannot_poison_a_retry(self):
        item, op = self.item(mode="reference"), uuid4().hex
        original = rl_library.write_new

        def corrupt(path, data):
            original(path, data)
            path.write_bytes(b"replaced")

        with patch.object(rl_library, "write_new", corrupt):
            with self.assertRaises(LibraryError):
                self.commit(item, op=op)
        self.assertEqual(self.db.status()[0], 0)
        self.assertEqual(list((self.root / "videos").glob("*/*.json")), [])
        self.assertEqual(self.commit(item, op=op)[0], 1)

    def test_process_loss_at_object_commit_and_receipt(self):
        self.db.close()
        for stage, expected in [("object", 0), ("commit", 1), ("receipt", 1)]:
            work = self.work / stage
            work.mkdir()
            with self.subTest(stage=stage), chdir(work):
                command = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), stage]
                run = subprocess.run(command, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                     timeout=10)
                self.assertEqual((run.returncode, run.stdout, run.stderr), (71, b"", b""))
                with closing(Archive()) as db:
                    rev, result = db.status()
                    self.assertEqual((rev, result["recordings"]), (expected, expected))
                    self.assertEqual(len(list(Path("archive/receipts").glob("*.json"))), rev + 1)
                    hit = db.library_find(result["archive"], "a" * 32, "b" * 64)
                    self.assertEqual(hit is not None, bool(expected))


def interrupt(stage):
    work = Path.cwd()
    if not work.is_relative_to(BASE) or work.name != stage or any(work.iterdir()):
        raise ValueError("isolated workspace required")
    move = rl_library._move

    def manifest_loss(src, dst):
        move(src, dst)
        if ((stage == "object" and "videos" in dst.parts and dst.suffix == ".json") or
                (stage == "commit" and dst.parent.name == "commits") or
                (stage == "receipt" and dst.parent.name == "receipts")):
            os._exit(71)

    db = Archive()
    key = db.status()[1]["archive"]
    source = work.parent.parent / "测试 来源" / ("test-" + stage + ".mp4")
    data = b"fixture"
    source.write_bytes(data)
    staged = work / "staging" / ("c" * 64) / "source.part"
    extended(staged.parent).mkdir(parents=True)
    extended(staged).write_bytes(data)
    item = dict(mode="managed", name=source.name, size=len(data), fingerprint=sha(data),
                source=str(source), staged=str(staged))
    with patch.object(rl_library, "_move", manifest_loss):
        db.library_commit(key, 0, "a" * 32, "b" * 64, item, active)


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in ("object", "commit", "receipt"):
        interrupt(sys.argv[1])
    else:
        unittest.main()
