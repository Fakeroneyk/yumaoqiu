"""109B1 b04–b08. Exercise the actual command, archive, lease and replay code on NTFS."""
from contextlib import chdir, closing
import errno
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/core"))
from main import dispatch
import rl_archive
from rl_archive import Archive
from rl_imports import ImportSession, parse
from rl_labels import to_wire
import rl_library as library
from rl_library import encode, digest


def fields(session="", opponent="", goal=""):
    return dict(session=session, opponent=opponent, goal=goal)


def snap(path):
    return {p.relative_to(path): p.read_bytes() for p in path.rglob("*")
            if p.is_file() and p.name != "writer.lock"}


def query(offset=0, **kwargs):
    return dict(offset=offset, filters=to_wire(fields(**kwargs)))


def change(fp, version, **kwargs):
    return dict(fingerprint=fp, version=version, labels=to_wire(fields(**kwargs)))


class Commands(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".local" / "109b1"
        parent.mkdir(exist_ok=True, parents=True)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=parent)))
        self.fixture = tmp / "虚构 来源"
        self.fixture.mkdir()
        self.work = tmp / "隔离"
        self.work.mkdir()
        self.enterContext(chdir(self.work))
        self.root = self.work / "archive"
        self.open()
        self.archive = self.db.status()[1]["archive"]

    def open(self):
        self.db = self.enterContext(closing(Archive()))
        self.session = self.enterContext(closing(ImportSession(self.db)))

    def reopen(self):
        self.session.close()
        self.db.close()
        self.open()

    def add(self, number=1, name="测试.mp4", managed=False, operation=None):
        data = ("invented-" + str(number)).encode()
        src = self.fixture / name
        src.write_bytes(data)
        fp = digest(data)
        staged = None
        if managed:
            tmp = self.work / "staging" / fp / "source.part"
            tmp.parent.mkdir(parents=True)
            tmp.write_bytes(data)
            staged = str(tmp)
        item = dict(fingerprint=fp, name=name, source=str(src), size=len(data), staged=staged,
                    mode="managed" if managed else "reference")
        op = operation or uuid4().hex
        self.db.library_commit(self.archive, self.db.status()[0], op, digest(op.encode()), item, lambda: False)
        return fp

    def message(self, body, *, op=None, key=None, rev=None):
        action = op or ("annotate" if "labels" in body else "query")
        return encode(dict(v=1, op="library." + action, id=key or uuid4().hex, archive=self.archive,
                           rev=self.db.status()[0] if rev is None else rev, body=body))

    def send(self, body, **kwargs):
        return dispatch(self.db, self.message(body, **kwargs), self.session)

    def rows(self, **filters):
        return self.send(query(**filters))["result"]["rows"]

    def test_schemas(self):
        self.assertEqual(self.rows(), [])
        fp = self.add()
        old = self.send({"offset": 0})["result"]
        self.assertEqual(set(old), {"recordings", "rows", "offset"})
        self.assertEqual(set(old["rows"][0]), {"name", "mode", "size", "fingerprint"})
        self.assertEqual(self.rows()[0], dict(old["rows"][0], version=0, prior=None, labels=fields()))
        request = self.message(query())
        self.assertRaises(ValueError, parse, request.replace(b'"offset":0', b'"offset":0,"offset":0'))
        for bad in (dict(query(), extra=1), dict(query(), filters={"goal": ""}), query(False),
                    dict(query(), filters=fields(goal="not/base64?")), change(fp, True, goal="1"),
                    change(fp, 0.0, goal="1"), change("../path", 0), dict(change(fp, 0), archive=None)):
            self.assertEqual(self.send(bad)["error"], "INVALID")
        self.assertEqual(self.send(change(fp, 0))["error"], "INVALID")
        self.assertEqual(self.send(change("e" * 64, 0, goal="1"))["error"], "MISSING")
        self.assertEqual(self.db.status()[0], 1)

    def test_manual_history(self):
        fp = self.add()
        other = self.add(2)
        before = snap(self.work / "origins")
        a = fields("周六 Ａ２", "小林 / 小陈", "<b>接杀</b>")
        self.assertEqual(self.send(change(fp, 0, **a))["result"], dict(version=3, fingerprint=fp, recordings=2))
        page = self.rows()
        self.assertEqual([r["fingerprint"] for r in page], [other, fp])
        self.assertEqual(page[1]["prior"], fields())
        self.assertEqual(self.rows(session="a2", goal="杀"), [page[1]])
        self.assertEqual(self.send(change(fp, 3, opponent="小李"))["rev"], 4)
        self.assertFalse(self.rows(opponent="小林"))
        self.assertEqual(snap(self.work / "origins"), before)
        self.assertEqual(self.rows()[1]["prior"], to_wire(a))
        self.add(name="别名.mov", managed=True)
        self.add(name="更名.mp4")
        (self.fixture / "更名.mp4").rename(self.fixture / "失联.mp4")
        self.reopen()
        row = self.rows(opponent="李")[0]
        self.assertEqual((row["fingerprint"], row["mode"], row["version"]), (fp, "managed", 4))
        self.assertEqual(self.send(change(fp, 4))["rev"], 7)
        self.assertFalse(self.rows(opponent="李"))
        self.assertEqual(self.send(dict(fingerprint=fp, version=7, labels=self.rows()[0]["prior"]))["rev"], 8)
        self.reopen()
        self.assertEqual(self.rows(opponent="李")[0]["version"], 8)
        self.assertEqual(self.db.status()[1]["recordings"], 2)
        self.assertEqual(len(list((self.root / "videos" / fp / "items").iterdir())), 4)

    def test_operation_replay_and_conflicts(self):
        original = uuid4().hex
        fp = self.add(operation=original)
        op = uuid4().hex
        body = change(fp, 0, goal="多拍")
        saved = self.send(body, key=op)
        self.assertTrue(saved["ok"])
        other = self.add(2)
        self.reopen()
        self.assertEqual(self.send(body, key=op, rev=1), saved)
        for altered in (change(other, 0, goal="多拍"), change(fp, 0, goal="扣杀"), change(fp, 2, goal="多拍")):
            self.assertEqual(self.send(altered, key=op)["error"], "CONFLICT")
        self.assertEqual(self.send(body, key=original)["error"], "CONFLICT")
        self.assertEqual(self.send(dict(selection=uuid4().hex, mode="managed", player=None),
                                   op="import", key=op)["error"], "CONFLICT")
        self.assertEqual(self.send(body, rev=1)["error"], "STALE")
        self.assertEqual(self.send(body)["error"], "STALE")
        self.assertEqual(self.send(query(), rev=2)["error"], "STALE")
        self.assertEqual(self.db.status()[0], 3)

    def test_session_grants_do_not_mask_commits(self):
        from base64 import b64encode
        from types import SimpleNamespace
        content = b"synthetic grant fixture"
        src = self.fixture / "校验.mp4"
        src.write_bytes(content)
        fp = digest(content)
        grant, op, annotation = (uuid4().hex for _ in range(3))
        path = dict(path=b64encode(str(src).encode()).decode())
        self.session.prepare = lambda p: SimpleNamespace(
            name=src.name, size=len(content), free=2**31, copy_bytes=len(content))

        def submit(selected, mode, stopped, progress, publish):
            publish(dict(fingerprint=fp, name=selected.name, size=selected.size,
                         source=str(src), mode=mode, staged=None))

        self.session.ingest = submit
        self.assertTrue(self.send(path, op="prepare", key=grant)["ok"])
        imported = dict(selection=grant, mode="reference", player=None)
        self.assertTrue(self.send(imported, op="import", key=op)["ok"])
        self.assertTrue(self.session.wait(10))
        result = self.send(dict(operation=op), op="progress", rev=0)
        self.assertEqual(result["result"]["state"], "added")
        item = change(fp, 0, goal="网前")
        self.assertEqual(self.send(item, key=grant)["error"], "DENIED")
        self.assertEqual(self.send(item, key=op)["error"], "CONFLICT")
        saved = self.send(item, key=annotation)
        self.assertEqual(saved["rev"], 2)
        self.assertTrue(self.send(path, op="prepare", key=annotation)["ok"])
        self.assertEqual(self.send(item, key=annotation)["error"], "BUSY")
        self.assertTrue(self.send(dict(operation=annotation), op="cancel")["ok"])
        for i in range(2):
            if i:
                self.reopen()
            self.assertEqual(self.send(item, key=annotation, rev=1), saved)
            self.assertEqual(self.send(item, key=op)["error"], "CONFLICT")
            self.assertEqual(self.send(imported, op="import", key=op, rev=0), dict(result, id=op))
            self.assertEqual(self.db.status()[0], 2)

    def test_read_only_and_stale(self):
        fp = self.add()
        with closing(Archive()) as db, closing(ImportSession(db)) as session:
            self.assertTrue(db.status()[1]["readOnly"])
            self.assertEqual(dispatch(db, self.message(query()), session)["result"]["matched"], 1)
            stale = self.message(query())
            msg = self.message(change(fp, 0, goal="步法"))
            self.assertEqual(dispatch(db, msg, session)["error"], "DENIED")
            self.assertTrue(dispatch(self.db, msg, self.session)["ok"])
            self.assertEqual(dispatch(db, stale, session)["error"], "STALE")
            self.assertEqual(dispatch(db, self.message(query(goal="步法")), session)["result"]["matched"], 1)

    def test_no_in_place_upgrade(self):
        self.session.close()
        self.db.close()
        # Reconstruct the exact earlier initialization, without the new capability.
        manifest = encode(dict(archive=self.archive, format=1))
        (self.root / "manifest.json").write_bytes(manifest)
        first = "000000000000.json"
        state = json.loads((self.root / "commits" / first).read_bytes())["state"]
        state["parent"] = digest(manifest)
        data = encode(dict(state=state, sha256=digest(encode(state))))
        (self.root / "commits" / first).write_bytes(data)
        (self.root / "receipts" / first).write_bytes(rl_archive._receipt(self.archive, 0, digest(data)))
        self.open()
        fp = self.add()
        before = snap(self.work)
        self.assertEqual(self.send(change(fp, 0, goal="步法"))["error"], "DENIED")
        self.assertEqual(self.rows()[0]["version"], 0)
        self.assertEqual(snap(self.work), before)

    def test_repair_receipt_and_replay(self):
        fp = self.add()
        original_move = library._move
        key = uuid4().hex
        msg = self.message(change(fp, 0, goal="双打"), key=key)
        target = self.root / "receipts" / "000000000002.json"

        def fail(source, dest):
            if dest == target:
                raise OSError(errno.ENOSPC, "simulated")
            original_move(source, dest)

        with patch.object(library, "_move", fail):
            self.assertEqual(dispatch(self.db, msg, self.session)["error"], "NO_SPACE")
            self.assertFalse(target.exists())
        self.reopen()
        result = dispatch(self.db, msg, self.session)
        self.assertEqual(result["rev"], 2)
        self.assertTrue(target.is_file())
        self.assertEqual(self.rows(goal="双打")[0]["version"], 2)
        self.assertEqual(len(list((self.root / "commits").glob("[0-9]*.json"))), 3)

    def test_orphan_not_visible(self):
        fp = self.add()
        original_move = library._move
        msg = self.message(change(fp, 0, goal="网前"))

        def fail(source, dest):
            if dest.parent.name == "commits":
                raise PermissionError("simulated")
            original_move(source, dest)

        with patch.object(library, "_move", fail):
            self.assertEqual(dispatch(self.db, msg, self.session)["error"], "DENIED")
        self.reopen()
        self.assertFalse(self.rows(goal="网前"))
        self.assertEqual(self.db.status()[0], 1)
        self.assertEqual(dispatch(self.db, msg, self.session)["rev"], 2)

    def test_corrupt_history_not_repaired(self):
        fp = self.add()
        self.send(change(fp, 0, goal="防守"))
        self.send(change(fp, 2, goal="进攻"))
        self.db.close()
        target = self.root / "commits" / "000000000003.json"
        receipt = self.root / "receipts" / target.name
        state = json.loads(target.read_bytes())["state"]
        receipt.rename(self.work / "withheld")
        for body in (dict(fingerprint=fp, version=0, labels=fields(goal="错旧版")),
                     dict(fingerprint=fp, version=2, labels=fields(goal="\n")),
                     dict(fingerprint="0" * 64, version=2, labels=fields(goal="错片"))):
            content = encode(body)
            path = self.root / "videos" / fp / "items" / (digest(content) + ".json")
            path.write_bytes(content)
            revised = dict(state, annotation=digest(content), request=library.annotation_hash(self.archive, body))
            target.write_bytes(encode(dict(state=revised, sha256=digest(encode(revised)))))
            with closing(Archive()) as reader:
                self.assertRaises(ValueError, reader.status)
            self.assertFalse(receipt.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
