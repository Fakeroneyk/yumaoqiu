"""Import command/state tests. No file I/O except the Python modules."""
import base64
import json
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"src/core"))
from rl_imports import ImportSession, parse

ARCHIVE = "1" * 32
PICK = "2" * 32
OP = "3" * 32
PATH = base64.b64encode("D:\\隔离 片段\\样本.mp4".encode()).decode()


def message(op, body, key=OP, rev=0, archive=ARCHIVE):
    return json.dumps(dict(v=1, op="library."+op, id=key, archive=archive, rev=rev, body=body)).encode()


def begin(mode="managed", **opts):
    return message("import", dict(selection=PICK, mode=mode, player=None), **opts)


def action(cmd, target=OP):
    return message(cmd, dict(operation=target), key="a"*32)


class Selection:
    size, free, name, copy_bytes = 32768, 65536, "样本.mp4", 16384


class Store:
    read_only = False

    def __init__(self):
        self.rev, self.records = 0, {}

    def status(self):
        return self.rev, dict(archive=ARCHIVE, readOnly=self.read_only, recordings=self.rev)

    def library_find(self, archive, op, request_hash):
        if op not in self.records:
            return None
        saved, result = self.records[op]
        if saved != request_hash:
            raise ValueError("do not echo D:\\private")
        return result

    def library_commit(self, archive, rev, op, request_hash, item, cancelled):
        if cancelled():
            raise AssertionError("cancelled before publication")
        self.rev += 1
        result = self.rev, dict(fingerprint="7"*64, mode=item["mode"], duplicate=False, recordings=self.rev)
        self.records[op] = request_hash, result
        return result

    def library_rows(self, archive, rev, offset, limit):
        return []


class Service(unittest.TestCase):
    def setUp(self):
        self.archive = Store()
        self.started, self.resume, self.published = Event(), Event(), Event()
        self.clock = 12
        self.calls = []
        self.session = ImportSession(self.archive, clock=lambda: self.clock,
                                     prepare=self.select, ingest=self.transfer)

    def tearDown(self):
        self.resume.set()
        self.session.close()

    def select(self, path):
        self.calls.append(path)
        return Selection()

    def transfer(self, source, mode, cancelled, progress, publish):
        progress("copy", 128, source.size)
        self.started.set()
        if not self.resume.wait(3):
            raise AssertionError("stalled")
        result = publish(dict(mode=mode))
        self.published.set()
        return result

    def call(self, data):
        return self.session.handle(parse(data))

    def choose(self, **opts):
        return self.call(message("prepare", dict(path=PATH), key=PICK, **opts))

    def finish(self):
        self.resume.set()
        self.assertTrue(self.session.wait(3))
        return self.call(action("progress"))

    def test_invalid_schema_before_any_io(self):
        requests = [
            message("import", dict(selection=PICK, mode="managed", player=False)),
            message("import", dict(selection=PICK, mode="managed", player=None, path=PATH)),
            begin("copy"), begin(rev=True), begin(rev=-1), begin(rev=9007199254740992),
            begin(key="x"), begin(archive="X"*32), message("prepare", dict(path="D:\\direct")),
            message("progress", dict(operation=42)), message("query", dict(offset=False)),
            message("query", dict(offset=1.0)), message("cancel", {}), message("other", {}),
            begin().replace(b'"v": 1', b'"v": 1, "v": 1'), begin().replace(b'"v": 1',b'"v": true'),
        ]
        for data in requests:
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse(data)
        self.assertFalse(self.calls)

    def test_grant_bound_to_revision_and_writable_archive(self):
        self.assertEqual(self.call(begin())["error"], "DENIED")
        self.assertEqual(self.choose(archive="f"*32)["error"], "DENIED")
        self.assertEqual(self.choose(rev=1)["error"], "STALE")
        self.archive.read_only = True
        self.assertEqual(self.choose()["error"], "DENIED")
        self.assertFalse(self.calls)
        self.assertEqual(self.call(message("query", dict(offset=0)))["result"]["rows"], [])

    def test_ttl_exact_and_single_consumption(self):
        selected = self.choose()
        self.assertEqual(self.calls, ["D:\\隔离 片段\\样本.mp4"])
        self.assertNotIn(PATH, str(selected))
        self.assertNotIn("隔离", str(selected))
        self.clock += 300
        self.assertEqual(self.call(begin())["hint"], "expired")
        self.assertFalse(self.started.is_set())
        self.assertFalse(self.call(begin())["ok"])

    def test_copy_estimate(self):
        encoded = base64.b64encode(Selection.name.encode()).decode()
        self.assertEqual(self.choose()["result"], dict(name=encoded, size=Selection.size,
                                                       free=Selection.free, copyBytes=16384))
        for i, value in enumerate((-1, 32769, 1.0, "0", True, 1 << 53, None)):
            with self.subTest(value=value), patch.object(Selection, "copy_bytes", value):
                msg = message("prepare", dict(path=PATH), key=f"{i+1:032x}")
                self.assertFalse(self.call(msg)["ok"])
                self.assertIsNone(self.session.grant)
        self.session.prepare = lambda _: type("Legacy", (), dict(size=1, free=2, name="x.mp4"))()
        self.assertFalse(self.call(message("prepare", dict(path=PATH), key="d"*32))["ok"])
        self.assertIsNone(self.session.grant)

    def test_explicit_cancel_of_selection(self):
        self.choose()
        self.assertEqual(self.call(action("cancel", PICK))["result"]["state"], "cancelled")
        self.assertFalse(self.call(begin())["ok"])
        self.assertFalse(self.started.is_set())

    def test_cancel_running_without_file_lock(self):
        self.choose()
        self.clock += 299.999
        self.assertTrue(self.call(begin())["ok"])
        self.assertTrue(self.started.wait(3))
        self.assertEqual(self.call(action("progress"))["result"]["done"], 128)
        self.assertFalse(self.call(action("cancel", PICK))["ok"])
        self.assertEqual(self.call(begin(key="f"*32))["error"], "BUSY")
        for _ in range(2):
            self.assertTrue(self.call(action("cancel"))["ok"])
        self.assertEqual(self.finish()["result"]["state"], "cancelled")
        self.assertEqual(self.archive.rev, 0)
        self.assertFalse(self.call(begin(key="f"*32))["ok"])

    def test_publish_wins_replay_before_stale(self):
        self.choose()
        self.call(begin())
        self.assertTrue(self.started.wait(3))
        first = self.finish()
        self.assertEqual(first["result"]["state"], "added")
        self.assertEqual(self.call(action("cancel"))["result"], first["result"])
        self.assertEqual(self.call(begin())["result"], first["result"])
        self.assertEqual(self.archive.rev, 1)
        self.assertEqual(len(self.calls), 1)

    def test_commit_published_before_receipt_failure(self):
        commit = self.archive.library_commit

        def interrupted(*args):
            commit(*args)
            raise OSError("receipt unavailable")

        with patch.object(self.archive, "library_commit", side_effect=interrupted):
            self.choose()
            self.call(begin())
            self.assertEqual(self.finish()["result"]["state"], "added")
            self.assertEqual(self.archive.rev, 1)
            self.assertEqual(self.call(begin())["result"]["state"], "added")
            self.assertEqual(self.archive.rev, 1)

    def test_terminal_reply_means_next_query_can_run(self):
        # Pause between storing a terminal result and Thread.is_alive() turning false.
        stored, release = Event(), Event()
        run = self.session._run

        def delayed_return(*args):
            run(*args)
            stored.set()
            release.wait(4)

        with patch.object(self.session, "_run", side_effect=delayed_return):
            self.choose()
            self.call(begin())
            self.resume.set()
            try:
                self.assertTrue(stored.wait(3))
                for op in ("progress", "cancel"):
                    reply = self.call(action(op))
                    self.assertEqual(reply["result"]["state"], "running")
            finally:
                release.set()
            self.assertEqual(self.finish()["result"]["state"], "added")
            self.assertTrue(self.call(message("query", dict(offset=0), rev=1))["ok"])

    def test_long_local_file_boundary_after_authorization(self):
        import rl_files as files
        for count in (239, 240, 259, 260, 398):
            long = Path("D:/")/("测"*170)/("x"*(count-176)+"🏸")
            self.assertEqual(len(str(long).encode("utf-16le")), count*2)
            self.assertEqual(str(files.native(long)), ("\\\\?\\" if count >= 240 else "")+str(long))
        for bad in (r"\\server\share\test", r"\\?\C:\test", "C:relative", r"C:\a\..\b",
                    r"C:\test:ads", r"C:\bad.\test", r"C:\bad \test"):
            with self.subTest(bad=bad), self.assertRaises(files.UnsafePath):
                files.native(Path(bad))

    def test_sanitized_background_failure(self):
        with patch.object(self.archive, "library_commit", side_effect=OSError("D:\\private")):
            self.choose()
            self.call(begin())
            failure = self.finish()
            self.assertFalse(failure["ok"])
            self.assertNotIn("private", str(failure))
            self.assertEqual(self.archive.rev, 0)
