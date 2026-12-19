"""Real NTFS and core dispatch for 109B3a. Isolate only media decoding."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from threading import Event
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src/core"), str(ROOT / "tests/relink")]
import test_relink as helpers
from rl_archive import Archive
from rl_imports import ImportSession
from rl_media import IngestError

FACTS = dict(codec="hevc", width=1920, height=1080, rotation="90", frames=321, stream=1, durationMs=9999)


class Inspection(unittest.TestCase):
    def setUp(self):
        # Reuse the committed reference, command encoder and native archive fixture.
        self.h = h = helpers.Relink()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.target = {"fingerprint": h.fp}
        self.calls = []
        self.reader = SimpleNamespace(describe=self.probe)
        self.enterContext(patch.dict(sys.modules, rl_inspection=self.reader))

    def probe(self, source, fingerprint, cancelled, progress):
        self.calls.append(source)
        self.assertFalse(source.writable())
        self.assertEqual(fingerprint, self.h.fp)
        self.assertEqual(source.read(), self.h.raw)
        progress("probe", 0, 0)
        return FACTS.copy()

    def inspect(self, **kwargs):
        return self.h.finish(self.h.send("inspect", self.target, **kwargs), session=kwargs.get("session"))

    def managed(self):
        h = self.h
        h.add(h.path, h.raw, managed=True)
        return h.work / "archive/videos" / h.fp / "source.mp4"

    def assert_ok(self, answer, mode, rev):
        self.assertEqual(answer.get("result"), dict(FACTS, **self.target, state="inspected",
                                                    mode=mode, recordings=1))
        self.assertEqual(answer["rev"], rev)
        self.assertTrue(self.calls[-1].closed)
        self.assertNotIn(self.h.path.name, str(answer))

    def test_read_only_no_writes_or_grant(self):
        h = self.h
        before = helpers.snapshot(h.work)
        ident = helpers.key()
        self.assert_ok(self.inspect(ident=ident), "reference", 1)
        self.assertEqual(self.inspect(ident=ident)["error"], "DENIED")
        self.assertEqual(h.send("relink", dict(self.target, selection=ident))["error"], "DENIED")
        with closing(Archive()) as db, closing(ImportSession(db)) as reader:
            self.assertTrue(db.status()[1]["readOnly"])
            self.assert_ok(self.inspect(session=reader), "reference", 1)
        self.assertEqual(helpers.snapshot(h.work), before)

    def test_strict_command(self):
        h = self.h
        for body in ({}, dict(self.target, path="x"), dict(self.target, mode="reference"),
                     dict(fingerprint=False), dict(fingerprint=h.fp.upper()), dict(fingerprint=h.fp + "\n")):
            self.assertEqual(h.send("inspect", body)["error"], "INVALID")
        other = helpers.key()
        first = h.send("inspect", self.target, archive=other)
        self.assertEqual(first["result"]["phase"], "waiting")
        self.assertTrue(h.session.wait(5))
        wrong = h.send("progress", dict(operation=first["id"]), rev=1, archive=other)
        self.assertEqual(wrong["error"], "DENIED")
        self.assertEqual(self.inspect(rev=0)["error"], "STALE")
        self.target = {"fingerprint": "a" * 64}
        self.assertEqual(self.inspect()["error"], "MISSING")
        self.assertFalse(self.calls)

    def test_managed_no_external_fallback(self):
        h = self.h
        path = self.managed()
        h.path.write_bytes(b"unrelated")
        for f in h.origins.glob("*.json"):
            f.rename(h.files / f.name)
        before = helpers.snapshot(h.work)
        self.assert_ok(self.inspect(), "managed", 2)
        self.assertEqual(helpers.snapshot(h.work), before)
        path.rename(h.files / "displaced.mp4")
        h.path.write_bytes(h.raw)
        self.assertFalse(self.inspect(rev=2)["ok"])
        self.assertEqual(len(self.calls), 1)

    def test_reference_requires_current_mapping(self):
        h = self.h
        moved = h.path.rename(h.files / "新名称.mp4")
        self.assertEqual(self.inspect()["hint"], "missing")
        self.assertFalse(self.calls)
        self.assertEqual(h.finish(h.send("relink", h.pick(moved)))["rev"], 2)
        self.assert_ok(self.inspect(), "reference", 2)
        commit = h.work / "archive/commits/000000000002.json"
        op = helpers.library.read_json(commit)[0]["state"]["operation"]
        (h.origins / (op + ".json")).rename(h.files / "unavailable")
        self.assertEqual(self.inspect()["hint"], "origin")
        self.assertEqual(len(self.calls), 1)

    def test_both_sources_locked_and_released(self):
        h = self.h
        for mode in ("reference", "managed"):
            path = h.path if mode == "reference" else self.managed()

            def read(*args):
                for f in (path, path.parent):
                    with self.assertRaises(OSError):
                        f.rename(f.with_name("held"))
                with self.assertRaises(OSError):
                    with path.open("ab"):
                        self.fail("writable")
                return self.probe(*args)

            self.reader.describe = read
            self.assert_ok(self.inspect(), mode, 1 if mode == "reference" else 2)
            with path.open("ab"):
                pass

    def test_directory_rechecked(self):
        h = self.h
        for managed in (False, True):
            path = self.managed() if managed else h.path
            flags = path.parent.stat().st_file_attributes

            def change(*args):
                data = self.probe(*args)
                self.assertTrue(helpers.set_flags(str(path.parent), flags | helpers.FILE_ATTRIBUTE_HIDDEN))
                return data

            self.reader.describe = change
            try:
                self.assertEqual(self.inspect()["error"], "DENIED")
            finally:
                self.assertTrue(helpers.set_flags(str(path.parent), flags))
            self.assertTrue(self.calls[-1].closed)

    def test_reject_invalid_probe_results(self):
        for field, bad in (("rotation", 0), ("width", True), ("height", 0), ("codec", "vp9"),
                           ("durationMs", 1 << 53), ("frames", 0), ("stream", 32),
                           ("extra", "text"), ("fingerprint", self.h.fp)):
            with self.subTest(field=field):
                self.reader.describe = lambda *_: {**FACTS, field: bad}
                self.assertFalse(self.inspect()["ok"])
        self.reader.describe = lambda *_: dict(FACTS, width=8192, height=8192)
        self.assertFalse(self.inspect()["ok"])
        self.reader.describe = lambda *_: dict(FACTS, durationMs=0, rotation="unknown")
        self.assertEqual(self.inspect()["result"]["durationMs"], 0)

    def test_failures_do_not_write(self):
        h = self.h
        for mode in ("reference", "managed"):
            path = h.path if mode == "reference" else self.managed()
            before = helpers.snapshot(h.work)
            for code, hint in (("CONFLICT", "changed"), ("INVALID", "format"), ("UNAVAILABLE", "tool")):
                def error(source, *_):
                    self.calls.append(source)
                    raise IngestError(code, hint)

                self.reader.describe = error
                answer = self.inspect()
                self.assertEqual((answer["error"], answer["hint"]), (code, hint))
                self.assertTrue(self.calls[-1].closed)
                with path.open("ab"):
                    pass
            self.assertEqual(helpers.snapshot(h.work), before)
        self.reader.describe = self.probe
        self.assert_ok(self.inspect(), "managed", 2)

    def test_reader_new_revision_is_stale(self):
        h = self.h
        with closing(Archive()) as db, closing(ImportSession(db)) as reader:
            self.assertTrue(db.status()[1]["readOnly"])

            def update(*args):
                answer = self.probe(*args)
                h.add(h.files / "新片.mp4", b"new")
                return answer

            self.reader.describe = update
            self.assertEqual(self.inspect(session=reader, rev=1)["error"], "STALE")
            self.assertTrue(self.calls[-1].closed)
            self.assertEqual(db.status()[0], 2)

    def test_no_repair_before_or_during_inspection(self):
        h = self.h
        receipt = h.work / "archive/receipts/000000000001.json"
        original = receipt.read_bytes()
        for mode in ("before", "stale", "during"):
            with self.subTest(mode=mode):
                moved = h.files / mode

                def change(*args):
                    result = self.probe(*args)
                    if mode == "during":
                        receipt.rename(moved)
                    return result

                self.reader.describe = change
                if mode != "during":
                    receipt.rename(moved)
                files = helpers.snapshot(h.work)
                files.pop(receipt.relative_to(h.work), None)
                first = h.send("inspect", self.target, rev=0 if mode == "stale" else 1)
                reply = h.finish(first)
                self.assertEqual(helpers.snapshot(h.work), files)
                self.assertEqual(first["result"]["phase"], "waiting")
                self.assertEqual(reply["hint"], "archive")
                self.assertEqual(h.db.status()[0], 1)
                self.assertEqual(receipt.read_bytes(), original)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0].closed)
        self.reader.describe = self.probe
        self.assert_ok(self.inspect(), "reference", 1)

    def test_no_bootstrap_or_synchronous_status(self):
        h = self.h
        from contextlib import chdir
        empty = h.files / "empty"
        empty.mkdir()
        with chdir(empty), closing(Archive()) as db, closing(ImportSession(db)) as unopened:
            answer = self.inspect(session=unopened, rev=1)
            self.assertEqual(list(empty.iterdir()), [])
            self.assertEqual(answer["hint"], "archive")
        with patch.object(h.db, "status", side_effect=AssertionError) as status:
            reply = h.send("inspect", self.target, rev=1)
            status.assert_not_called()
            self.assertEqual(reply["result"]["phase"], "waiting")
            self.assert_ok(h.finish(reply), "reference", 1)

    def test_cancel_while_replaying_archive(self):
        h = self.h
        import rl_archive
        from threading import current_thread
        primary = current_thread()
        entered, resume = Event(), Event()
        real = rl_archive._check_revision
        revisions = []

        def hold(*args, **kwargs):
            if current_thread() is primary:
                raise AssertionError("synchronous replay")
            revisions.append(args[2])
            entered.set()
            self.assertTrue(resume.wait(5))
            return real(*args, **kwargs)

        with patch.object(rl_archive, "_check_revision", hold):
            first = h.send("inspect", self.target, rev=1)
            try:
                self.assertTrue(first["ok"])
                self.assertTrue(entered.wait(3))
                self.assertTrue(h.send("cancel", dict(operation=first["id"]), rev=1)["ok"])
            finally:
                resume.set()
            self.assertEqual(h.finish(first)["result"]["state"], "cancelled")
        self.assertEqual(revisions, [0])
        self.assertFalse(self.calls)

    def test_immediate_reply_is_waiting(self):
        h = self.h
        from threading import Thread

        def immediate(worker):
            worker.run()
            worker.is_alive = lambda: False
            worker.join = lambda timeout=None: None

        with patch.object(Thread, "start", immediate):
            first = h.send("inspect", self.target)
        self.assertEqual(first["result"], dict(state="running", phase="waiting", done=0, total=0))
        self.assert_ok(h.finish(first), "reference", 1)

    def test_cancel_busy_and_retry(self):
        h = self.h
        started, resume = Event(), Event()
        selection = h.pick(h.path)
        self.assertEqual(self.inspect()["error"], "BUSY")
        h.send("cancel", dict(operation=selection["selection"]))

        def hold(source, fp, cancelled, progress):
            progress("hash", 3, len(h.raw))
            started.set()
            self.assertTrue(resume.wait(8))
            self.assertTrue(cancelled())
            return self.probe(source, fp, cancelled, progress)

        self.reader.describe = hold
        job = h.send("inspect", self.target)
        try:
            self.assertEqual(job["result"]["state"], "running")
            self.assertTrue(started.wait(3))
            body = dict(operation=job["id"])
            current = h.send("progress", body, rev=1)
            self.assertEqual(current["result"]["done"], 3)
            self.assertEqual(h.send("inspect", self.target, rev=1)["error"], "BUSY")
            self.assertEqual(h.send("verify", self.target, rev=1)["error"], "BUSY")
            self.assertEqual(h.send("cancel", body, rev=0)["error"], "DENIED")
            self.assertTrue(h.send("cancel", body, rev=1)["ok"])
        finally:
            resume.set()
        self.assertEqual(h.finish(job)["result"]["state"], "cancelled")
        self.assertTrue(self.calls[-1].closed)
        self.reader.describe = self.probe
        self.assert_ok(self.inspect(), "reference", 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
