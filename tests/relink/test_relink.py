"""109B2. Real NTFS archives and command dispatch. Only synthetic transfers here."""
from base64 import b64encode
from contextlib import chdir, closing
from ctypes import WinDLL, wintypes
import errno
from pathlib import Path
from stat import FILE_ATTRIBUTE_ARCHIVE, FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_NORMAL
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/core"))
from main import dispatch
from rl_archive import Archive
from rl_imports import ImportSession
from rl_labels import to_wire
import rl_ingest as ingest
import rl_library as library
import rl_sources
from rl_library import digest, encode, LibraryError


set_flags = WinDLL("kernel32", use_last_error=True).SetFileAttributesW
set_flags.argtypes = (wintypes.LPCWSTR, wintypes.DWORD)
set_flags.restype = wintypes.BOOL


def key():
    return uuid4().hex


def snapshot(base):
    return {p.relative_to(base): digest(p.read_bytes()) for p in base.rglob("*")
            if p.is_file() and p.name != "writer.lock"}


def path_body(path):
    return dict(path=b64encode(str(path).encode()).decode())


def transfer(selection, mode, cancelled, progress, publish):
    raw = selection.path.read_bytes()
    progress("hash", len(raw), len(raw))
    return publish(dict(name=selection.name, fingerprint=digest(raw), mode=mode,
                        size=len(raw), source=str(selection.path), staged=None))


class Relink(unittest.TestCase):
    def setUp(self):
        area = ROOT / ".local/109b2"
        area.mkdir(parents=True, exist_ok=True)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=area)))
        self.work = tmp / "工作区"
        self.files = tmp / "隔离输入"
        self.work.mkdir()
        self.files.mkdir()
        self.enterContext(chdir(self.work))
        self.clock = 10
        self.open()
        self.archive = self.db.status()[1]["archive"]
        self.raw = b"reference only"
        self.fp = digest(self.raw)
        self.path = self.files / "移动前.mp4"
        self.first = self.add(self.path, self.raw)
        self.origins = self.work / "origins" / self.archive / self.fp

    def open(self):
        self.db = self.enterContext(closing(Archive()))
        self.session = self.enterContext(closing(ImportSession(self.db, clock=lambda: self.clock, ingest=transfer)))

    def reopen(self):
        self.session.close()
        self.db.close()
        self.open()

    def add(self, path, data, managed=False):
        path.write_bytes(data)
        fp = digest(data)
        staged = None
        if managed:
            tmp = self.work / "staging" / fp / "source.part"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(data)
            staged = str(tmp)
        item = dict(name=path.name, size=len(data), source=str(path), staged=staged,
                    fingerprint=fp, mode="managed" if managed else "reference")
        op = key()
        self.db.library_commit(self.archive, self.db.status()[0], op, digest(op.encode()), item, lambda: False)
        return op

    def send(self, op, body, *, ident=None, archive=None, rev=None, session=None):
        active = session or self.session
        msg = dict(v=1, op="library." + op, id=ident or key(), archive=archive or self.archive,
                   rev=self.db.status()[0] if rev is None else rev, body=body)
        reply = dispatch(active.archive, encode(msg), active)
        self.assertNotIn(str(self.files), str(reply))
        return reply

    def finish(self, reply, *, session=None, cancel=False):
        active = session or self.session
        if not reply["ok"] or reply["result"]["state"] != "running":
            return reply
        if cancel:
            self.send("cancel", dict(operation=reply["id"]), rev=reply["rev"], session=active)
        self.assertTrue(active.wait(10))
        return self.send("progress", dict(operation=reply["id"]), rev=reply["rev"], session=active)

    def verify(self, fp=None, **kwargs):
        return self.finish(self.send("verify", dict(fingerprint=fp or self.fp), **kwargs),
                           session=kwargs.get("session"))

    def locate(self, path, **kwargs):
        return self.send("locate", dict(path_body(path), fingerprint=self.fp), **kwargs)

    def pick(self, path):
        result = self.locate(path)
        self.assertEqual(result["result"]["size"], len(self.raw))
        self.assertEqual(result["result"]["copyBytes"], 0)
        return dict(selection=result["id"], fingerprint=self.fp)

    def test_selection_without_change_record(self):
        before = snapshot(self.work)
        def unavailable(*_):
            import ctypes
            ctypes.set_last_error(1179)
            return False

        with patch.object(ingest, "_ioctl", unavailable):
            chosen = self.send("prepare", path_body(self.path))
            self.assertFalse(chosen["ok"])
            self.assertEqual((chosen["error"], chosen["hint"], chosen["retry"]),
                             ("UNAVAILABLE", "unverified", True))
            self.assertIsNone(self.session.grant)
            self.assertEqual(snapshot(self.work), before)
            body = self.pick(self.path)
            self.assertEqual(self.session.grant.selection.expected, self.fp)
            self.assertEqual(body["fingerprint"], self.fp)
            self.assertEqual(snapshot(self.work), before)

    def test_invalid(self):
        body = dict(fingerprint=self.fp)
        before = snapshot(self.work)
        for cmd, item in (("verify", {}), ("verify", dict(body, size=1)), ("verify", dict(fingerprint=1)),
                          ("verify", dict(fingerprint="A"*64)), ("verify", dict(fingerprint=self.fp+"\n")),
                          ("locate", body), ("locate", dict(body, path="!")), ("locate", dict(body, path=False)),
                          ("locate", dict(body, path=b64encode(b"relative").decode())),
                          ("relink", body), ("relink", dict(body, selection=key(), mode="managed")),
                          ("relink", dict(body, selection=1)), ("relink", dict(body, selection="a"))):
            self.assertEqual(self.send(cmd, item)["error"], "INVALID")
        self.assertEqual(self.verify(archive=key())["error"], "DENIED")
        self.assertEqual(self.verify(rev=0)["error"], "STALE")
        self.assertEqual(self.verify("f"*64)["error"], "MISSING")
        self.assertEqual(self.locate(self.path, rev=0)["error"], "STALE")
        self.assertEqual(snapshot(self.work), before)

    def test_latest_only(self):
        self.assertEqual(self.verify()["result"]["state"], "verified")
        newer = self.files / "位置二.mov"
        second = self.add(newer, self.raw)
        old = self.origins / (self.first + ".json")
        item = self.origins / (second + ".json")
        orphan = self.origins / ("f"*32 + ".json")
        orphan.write_bytes(old.read_bytes())
        before = snapshot(self.work)
        self.assertEqual(self.verify()["rev"], 2)
        newer.rename(self.files / "位置三.mov")
        self.assertEqual(self.verify()["hint"], "missing")
        self.assertEqual(snapshot(self.work), before)
        item.rename(self.files / "缺失")
        self.assertEqual(self.verify()["hint"], "origin")
        item.write_bytes(old.read_bytes())
        self.assertEqual(self.verify()["hint"], "origin")
        self.assertEqual(self.db.status()[0], 2)

    def test_managed_cannot_be_relinked(self):
        self.add(self.path, self.raw, managed=True)
        before = snapshot(self.work)
        self.assertEqual(self.verify()["error"], "DENIED")
        self.assertEqual(self.locate(self.path)["error"], "DENIED")
        self.assertEqual(snapshot(self.work), before)

    def test_wrong_target_is_never_imported(self):
        file = self.files / "错片.mov"
        file.write_bytes(self.raw + b"x")
        self.assertEqual(self.locate(file)["hint"], "changed")
        file.write_bytes(b"x"*len(self.raw))
        for existing in (False, True):
            if existing:
                self.add(file, file.read_bytes())
            body = self.pick(file)
            before = snapshot(self.work)
            self.assertEqual(self.finish(self.send("relink", body))["hint"], "changed")
            self.assertEqual(self.send("relink", body)["error"], "DENIED")
            self.assertEqual(snapshot(self.work), before)
        self.assertEqual(self.verify()["result"]["state"], "verified")

    def test_same_name_modified(self):
        stat = self.path.stat()
        self.path.write_bytes(b"x" + self.raw[1:])
        import os
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.verify()["hint"], "changed")
        self.assertEqual(self.db.status()[0], 1)

    def test_move_replay_preserves_labels(self):
        labels = dict(session="周一", opponent="小乔", goal="重心")
        body = dict(fingerprint=self.fp, labels=to_wire(labels), version=0)
        self.assertEqual(self.send("annotate", body)["rev"], 2)
        self.assertEqual(self.verify()["rev"], 2)
        moved = self.path.rename(self.files / "第一次改名.mov")
        requests = []
        for i in range(2):
            self.assertEqual(self.verify()["hint"], "missing")
            payload = self.pick(moved)
            op = key()
            reply = self.finish(self.send("relink", payload, ident=op))
            self.assertEqual(reply["result"], dict(state="relinked", fingerprint=self.fp,
                                                   mode="reference", recordings=1))
            self.assertEqual(reply["rev"], 3+i)
            requests.append((op, payload, dict(reply, id=op)))
            self.reopen()
            self.assertEqual(self.verify()["result"]["state"], "verified")
            page = self.send("query", dict(offset=0, filters=to_wire(labels)))["result"]
            self.assertEqual(page["matched"], 1)
            self.assertEqual(page["rows"][0]["labels"], to_wire(labels))
            self.assertEqual(page["rows"][0]["version"], 2)
            self.assertEqual(page["rows"][0]["name"], b64encode(moved.name.encode()).decode())
            if i == 0:
                moved = moved.rename(self.files / "第二次改名.mp4")
        for op, payload, saved in requests:
            self.assertEqual(self.send("relink", payload, rev=saved["rev"]-1, ident=op), saved)
            for altered in (dict(payload, selection=key()), dict(payload, fingerprint="e"*64)):
                self.assertEqual(self.send("relink", altered, ident=op)["error"], "CONFLICT")
            self.assertEqual(self.send("annotate", body, ident=op)["error"], "CONFLICT")
            original = dict(selection=payload["selection"], player=None, mode="reference")
            self.assertEqual(self.send("import", original, ident=op)["error"], "CONFLICT")
        self.assertEqual(self.db.status()[0], 4)
        self.assertEqual(len(list(self.origins.iterdir())), 3)

    def test_grant_binding(self):
        grant = self.pick(self.path)
        self.assertEqual(self.send("cancel", dict(operation=grant["selection"]))["result"]["state"], "cancelled")
        self.assertEqual(self.send("relink", grant)["error"], "DENIED")
        grant = self.pick(self.path)
        self.clock += 300
        self.assertEqual(self.send("relink", grant)["hint"], "expired")
        choice = self.send("prepare", path_body(self.path))
        forged = dict(fingerprint=self.fp, selection=choice["id"])
        self.assertEqual(self.send("relink", forged)["error"], "DENIED")
        grant = self.pick(self.path)
        ordinary = dict(selection=grant["selection"], mode="reference", player=None)
        self.assertEqual(self.send("import", ordinary)["error"], "DENIED")
        grant = self.pick(self.path)
        self.assertEqual(self.send("relink", dict(grant, fingerprint="f"*64))["error"], "DENIED")
        self.assertEqual(self.send("relink", grant)["error"], "DENIED")
        self.assertEqual(self.db.status()[0], 1)

    def test_read_only_revision_change(self):
        with closing(Archive()) as reader, closing(ImportSession(reader)) as session:
            self.assertTrue(reader.status()[1]["readOnly"])
            self.assertEqual(self.verify(session=session)["result"]["state"], "verified")
            self.assertEqual(self.locate(self.path, session=session)["error"], "DENIED")
            self.assertEqual(self.send("relink", self.pick(self.path), session=session)["error"], "DENIED")
            started, resume = Event(), Event()
            progress = session._progress

            def hold(phase, done, total):
                progress(phase, done, total)
                if phase == "hash":
                    started.set()
                    resume.wait(10)

            session._progress = hold
            req = self.send("verify", dict(fingerprint=self.fp), rev=1, session=session)
            try:
                self.assertTrue(started.wait(4))
                self.assertEqual(self.send("query", dict(offset=0), session=session, rev=1)["error"], "BUSY")
                self.add(self.files / "其他.mp4", b"other")
            finally:
                resume.set()
            self.assertEqual(self.finish(req, session=session)["error"], "STALE")

    def test_cancel_before_publication(self):
        started, resume = Event(), Event()

        def hold(*args):
            started.set()
            resume.wait(10)
            return transfer(*args)

        self.session.ingest = hold
        req = self.send("relink", self.pick(self.path))
        try:
            self.assertTrue(started.wait(3))
            self.send("cancel", dict(operation=req["id"]), rev=1)
        finally:
            resume.set()
        self.assertEqual(self.finish(req)["result"]["state"], "cancelled")
        self.assertEqual(self.db.status()[0], 1)

    def test_missing_receipt_after_commit(self):
        op, body = key(), self.pick(self.path)
        actual_move = library._move
        receipt = self.work / "archive/receipts/000000000002.json"

        def full(stream, dest):
            if dest == receipt:
                raise OSError(errno.ENOSPC, "simulated")
            actual_move(stream, dest)

        with patch.object(library, "_move", full):
            result = self.finish(self.send("relink", body, ident=op))
            self.assertEqual(result["error"], "NO_SPACE")
            self.assertFalse(receipt.exists())
        self.reopen()
        self.assertEqual(self.send("relink", body, rev=1, ident=op)["rev"], 2)
        self.assertTrue(receipt.is_file())
        self.assertEqual(self.db.status()[0], 2)

    def test_relink_refuses_unreadable_mapping(self):
        candidate = self.files / "改名.mp4"
        candidate.write_bytes(self.raw)
        for node in (self.origins.parent.parent, self.origins.parent, self.origins, None):
            with self.subTest(level=node.name if node else "mapping"):
                op = key()
                payload = self.pick(candidate)
                if node is None:
                    node = self.origins / (op + ".json")
                    request = library.relink_hash(self.archive, payload["selection"], self.fp)
                    node.write_bytes(encode(dict(source=str(candidate), fingerprint=self.fp, request=request)))
                flags = node.stat().st_file_attributes
                self.assertTrue(set_flags(str(node), flags | FILE_ATTRIBUTE_HIDDEN))
                try:
                    before = snapshot(self.origins)
                    result = self.finish(self.send("relink", payload, ident=op))
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["error"], "DENIED")
                    self.assertEqual(self.db.status()[0], 1)
                    self.assertEqual(snapshot(self.origins), before)
                finally:
                    self.assertTrue(set_flags(str(node), flags))
        self.assertEqual(self.verify()["result"]["state"], "verified")
        self.assertEqual(self.finish(self.send("relink", self.pick(candidate)))["rev"], 2)
        self.reopen()
        self.assertEqual(self.verify()["result"]["state"], "verified")

    def test_directory_attributes_change_during_operation(self):
        for node in (self.files, self.origins):
            for action in ("verify", "relink"):
                with self.subTest(folder=node.name, command=action):
                    flags = node.stat().st_file_attributes

                    def hide(*_):
                        self.assertTrue(set_flags(str(node), flags | FILE_ATTRIBUTE_HIDDEN))

                    try:
                        if action == "verify":
                            progress = self.session._progress

                            def change(*event):
                                progress(*event)
                                if event[0] == "hash":
                                    hide()

                            with patch.object(self.session, "_progress", change):
                                reply = self.verify()
                        else:
                            self.session.ingest = None
                            with patch.object(ingest, "_wait", side_effect=hide), patch.object(ingest.media, "check"):
                                reply = self.finish(self.send("relink", self.pick(self.path)))
                        self.assertFalse(reply["ok"])
                        self.assertEqual(reply["error"], "DENIED")
                        self.assertEqual(self.db.status()[0], 1)
                    finally:
                        self.assertTrue(set_flags(str(node), flags))
                    self.assertEqual(self.verify()["result"]["state"], "verified")

    def test_new_location_failure_is_not_an_old_origin_error(self):
        moved = self.path.rename(self.files / "新.mp4")
        op = key()
        record = self.origins / (op + ".json")
        decode = rl_sources.decode
        observed = []

        def backup(raw):
            obj = decode(raw)
            flags = record.stat().st_file_attributes
            new = flags ^ FILE_ATTRIBUTE_ARCHIVE
            self.assertTrue(set_flags(str(record), new or FILE_ATTRIBUTE_NORMAL))
            observed.append(record.stat().st_file_attributes != flags)
            return obj

        with patch.object(rl_sources, "decode", backup):
            reply = self.finish(self.send("relink", self.pick(moved), ident=op))
        self.assertEqual(observed, [True])
        self.assertEqual((reply["error"], reply["hint"]), ("UNAVAILABLE", "archive"))
        self.assertEqual(self.db.status()[0], 1)
        self.assertEqual(self.verify()["hint"], "missing")
        self.assertEqual(self.finish(self.send("relink", self.pick(moved)))["rev"], 2)
        self.assertEqual(self.verify()["result"]["state"], "verified")

    def test_archive_guard(self):
        wrong = self.files / "不同内容.mp4"
        wrong.write_bytes(b"z"*len(self.raw))
        item = dict(fingerprint=digest(wrong.read_bytes()), name=wrong.name, source=str(wrong),
                    staged=None, size=len(self.raw), mode="reference")
        before = snapshot(self.work)
        with self.assertRaises(LibraryError) as problem:
            self.db.library_relink(self.archive, 1, key(), key(), self.fp, item, lambda: False)
        self.assertEqual(problem.exception.hint, "changed")
        self.assertEqual(snapshot(self.work), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
