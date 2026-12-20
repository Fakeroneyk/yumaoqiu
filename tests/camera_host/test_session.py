"""Strict envelope checks and deterministic control of worker races."""
import json
from threading import Event, Thread
import unittest
from unittest.mock import patch

from channel import ROOT, body, request, token
from rl_imports import ImportSession, parse
from rl_library import check_cancel

FP = "ab"*32


class Reader:
    def __init__(self):
        self.ready, self.release = Event(), Event()

    def camera_page(self, archive, rev, data, cancelled):
        self.ready.set()
        while not self.release.wait(.01):
            check_cancel(cancelled)
        return dict(data, state="history")

    def camera_current(self, rev):
        pass


class Session(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()
        self.now = 0
        self.session = ImportSession(self.reader, clock=lambda: self.now)
        self.addCleanup(self.session.close)
        self.req = request(token(), 8, body(FP))

    def poll(self, op="library.progress", **kw):
        return self.session.handle(dict(self.req, op=op, id=token(),
                                        body=dict(operation=self.req["id"]), **kw))

    def start(self):
        self.assertEqual(self.session.handle(self.req)["result"]["state"], "running")
        self.assertTrue(self.reader.ready.wait(3))

    def test_envelope(self):
        self.assertEqual(parse(json.dumps(self.req).encode()), self.req)
        for bad in [dict(offset=-1), dict(offset=True), dict(limit=False), dict(limit=0), dict(limit=21),
                    dict(offset=10**12), dict(offset=3), dict(offset=2.0), dict(view=[]), dict(event=0),
                    dict(fingerprint="A"*64), dict(view="plane"), dict(view="anchors", event=True),
                    dict(view="stable", event=None), dict(view="scans", event=10**12),
                    dict(path="x"), dict(axis=FP), dict(change={}), dict(event=1), dict(matrix=[])]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(json.dumps(dict(self.req, body=dict(body(FP), **bad))).encode())
        valid = json.dumps(self.req)
        for text in (valid.replace('"limit":', '"limit":1,"limit":'), valid.replace("history", "save"),
                     json.dumps(dict(self.req, rev=10**12)), json.dumps(dict(self.req, body=None))):
            with self.assertRaises(ValueError):
                parse(text.encode())

    def test_occupied_and_wrong_identity(self):
        self.session.grant = object()
        self.assertEqual(self.session.handle(self.req)["error"], "BUSY")
        self.session.grant = None
        self.start()
        for req in (dict(self.req, id=token()), dict(self.req, op="sample.open")):
            self.assertEqual(self.session.handle(req)["error"], "BUSY")
        for bad in (dict(rev=7), dict(archive=token())):
            self.assertEqual(self.poll("library.cancel", **bad)["error"], "DENIED")
        self.assertEqual(self.poll()["result"]["state"], "running")
        self.reader.release.set()
        self.assertTrue(self.session.wait(3))
        self.assertEqual(self.poll()["result"]["operation"], self.req["id"])
        self.assertEqual(self.poll()["error"], "DENIED")
        self.assertEqual(self.session.handle(self.req)["error"], "DENIED")

    def test_cancel_complete_but_uncollected(self):
        self.reader.release.set()
        self.start()
        self.assertTrue(self.session.wait(3))
        self.assertEqual(self.poll("library.cancel")["result"], dict(state="cancelled"))
        self.assertEqual(self.poll()["error"], "DENIED")

    def test_late_after_switch(self):
        self.reader.release.set()
        self.start()
        self.assertTrue(self.session.wait(3))
        other = dict(self.req, id=token(), body=body("cd"*32))
        self.assertTrue(self.session.handle(other)["ok"])
        self.assertTrue(self.session.wait(3))
        self.assertEqual(self.poll()["error"], "DENIED")
        self.req = other
        self.assertEqual(self.poll()["result"]["fingerprint"], "cd"*32)

    def test_expired_during_read(self):
        self.start()
        self.now = 120
        self.assertTrue(self.session.wait(3))
        self.assertEqual(self.poll()["hint"], "timeout")
        self.assertEqual(self.poll()["error"], "DENIED")

    def test_timeout_after_work(self):
        self.reader.release.set()
        self.start()
        self.assertTrue(self.session.wait(3))
        self.now = 121
        self.assertEqual(self.poll()["hint"], "timeout")

    def test_expiry_inside_final_revision_probe(self):
        self.reader.release.set()
        self.start()
        self.assertTrue(self.session.wait(3))
        self.reader.camera_current = lambda rev: setattr(self, "now", 120)
        self.assertEqual(self.poll()["hint"], "timeout")

    def test_cancellation_inside_final_revision_probe(self):
        self.reader.release.set()
        self.start()
        self.assertTrue(self.session.wait(3))
        self.reader.camera_current = lambda rev: self.session.stop.set()
        self.assertEqual(self.poll()["result"], dict(state="cancelled"))

    def test_close_inside_final_revision_probe(self):
        self.reader.release.set()
        self.start()
        self.assertTrue(self.session.wait(3))
        self.reader.camera_current = lambda rev: self.session.close()
        self.assertEqual(self.poll()["error"], "DENIED")

    def test_replaced_inside_final_revision_probe(self):
        self.reader.release.set()
        self.start()
        self.assertTrue(self.session.wait(3))
        other = dict(self.req, id=token(), body=body("cd"*32))
        self.reader.camera_current = lambda rev: self.session.handle(other)
        self.assertEqual(self.poll()["error"], "DENIED")
        self.assertTrue(self.session.wait(3))
        self.reader.camera_current = lambda rev: None
        self.req = other
        self.assertEqual(self.poll()["result"]["fingerprint"], "cd"*32)

    def test_exit_joins(self):
        self.start()
        self.session.close()
        self.assertFalse(self.session.busy)
        self.assertEqual(self.poll()["error"], "DENIED")

    def test_worker_fault_is_private(self):
        with patch.object(self.reader, "camera_page", side_effect=RuntimeError("private text")):
            self.assertTrue(self.session.handle(self.req)["ok"])
            self.assertTrue(self.session.wait(3))
            reply = self.poll()
            self.assertEqual(reply["error"], "UNAVAILABLE")
            self.assertNotIn("private", str(reply))

    def test_worker_start_failure(self):
        with patch.object(Thread, "start", side_effect=RuntimeError("no worker")):
            self.assertEqual(self.session.handle(self.req)["error"], "UNAVAILABLE")
        self.assertFalse(self.session.busy)
        self.assertEqual(self.poll()["error"], "DENIED")

    def check_start_error(self):
        self.assertEqual(self.session.handle(self.req)["error"], "UNAVAILABLE")
        self.assertFalse(self.session.busy)
        self.assertEqual(self.poll()["error"], "DENIED")
        self.session.close()

    def test_worker_constructor_failure(self):
        with patch("rl_imports.Thread", side_effect=RuntimeError("no thread")):
            self.check_start_error()

    def test_os_failure_starting_worker(self):
        with patch.object(Thread, "start", side_effect=OSError("start")):
            self.check_start_error()

    def test_failure_just_after_worker_start(self):
        original = Thread.start

        def failed(worker):
            original(worker)
            raise OSError("after start")

        with patch.object(Thread, "start", failed):
            self.check_start_error()

    def test_late_start_error_keeps_published_import(self):
        original = Thread.start
        committed = []

        def commit(archive, rev, op, request_hash, item, cancelled):
            committed.append(op)
            return rev+1, dict(fingerprint=FP, mode="reference", duplicate=False, recordings=1)

        def failed(worker):
            original(worker)
            worker.join(3)
            raise OSError("after commit")

        self.reader.library_commit = commit
        self.session.ingest = lambda selection, mode, cancel, progress, publish: publish({})
        req = dict(self.req, op="library.import", body=dict(mode="reference", selection=token(), player=None))
        with patch.object(Thread, "start", failed):
            reply = self.session._start(req, object(), "cd"*32)
        self.assertEqual(committed, [req["id"]])
        self.assertEqual(reply["result"]["state"], "added")
        self.assertEqual(self.poll()["result"], reply["result"])

    def test_required_production_input(self):
        import sys
        with patch.object(sys, "path", [str(ROOT/"build-support"), *sys.path]):
            import production_inputs
            self.assertIn(ROOT/"src/core/rl_camera_page.py", production_inputs.required_sample(ROOT))
