"""d08.7a. Control the timing of the owner without launching a media tool."""
from base64 import b64decode
from contextlib import contextmanager
from fractions import Fraction as F
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("components", "src/core")]
from main import dispatch
import rl_capture as capture
from rl_imports import ImportSession, parse
from rl_library import LibraryError
from rl_timeline.index import FrameKey
from rl_wire import RESPONSE_LIMIT

FP = "a" * 64
ARCHIVE = "b" * 32
OPEN = dict(fingerprint=FP, positionMs=1001)


def request(op, body, **fields):
    return dict(v=1, id=uuid4().hex, archive=ARCHIVE, rev=7, op="sample." + op, body=body) | fields


def wire(obj):
    return json.dumps(obj, separators=(",", ":")).encode("ascii")


class Protocol(unittest.TestCase):
    def test_strict_shape(self):
        for op, extra in (("open", OPEN), ("poll", {}), ("close", {}),
                          ("read", dict(offset=2**63-1, count=1)), ("frame", dict(ticks=1200000))):
            command = request(op, extra if op == "open" else dict(operation="c" * 32, **extra))
            self.assertEqual(parse(wire(command)), command)
            body = command["body"]
            for key in body:
                with self.subTest(op=op, key=key), self.assertRaises(ValueError):
                    parse(wire(command | {"body": {k: v for k, v in body.items() if k != key}}))
            for changes in (dict(id="f" * 31), dict(rev=10**12), dict(rev=False), dict(v=1.0),
                            dict(archive="A" * 32), dict(body=dict(body, path="forbidden"))):
                with self.subTest(op=op, change=changes), self.assertRaises(ValueError):
                    parse(wire(command | changes))
            with self.assertRaises(ValueError):
                parse(b'{"v":1,' + wire(command)[1:])

    def test_position_and_block_bounds(self):
        for pos in (0, 2**53 - 1, "end"):
            cmd = request("open", dict(OPEN, positionMs=pos))
            self.assertEqual(parse(wire(cmd)), cmd)
        for op, body, key, bad in (
            ("open", OPEN, "positionMs", [True, None, 0.1, -1, 2**53, "0", "End"]),
            ("open", OPEN, "fingerprint", [True, "A" * 64, FP[:-1], "g" * 64]),
            ("read", dict(offset=0, count=1), "count", [0, True, 1.0, 262145]),
            ("read", dict(offset=0, count=1), "offset", [-1, 1.0, True, 2**63]),
            ("frame", dict(ticks=0), "ticks", [False, -1, 0.0, 1200001]),
            ("poll", {}, "operation", ["A" * 32, "", None])):
            if op != "open":
                body = dict(body, operation="c" * 32)
            for value in bad:
                with self.subTest(op=op, key=key, value=value), self.assertRaises(ValueError):
                    parse(wire(request(op, body | {key: value})))

    def test_no_bootstrap(self):
        result = dispatch(None, wire(request("open", OPEN)))
        self.assertFalse(result["ok"])


class Jobs(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.app = ImportSession(object(), clock=lambda: self.now)
        self.stop = threading.Event()
        self.entered = threading.Event()
        self.exited = threading.Event()
        self.hold = self.fault = self.hook = None
        self.log = []
        self.addCleanup(self.app.close)
        self.addCleanup(self.stop.set)
        self.enterContext(patch.object(capture, "open_sample", self.open_sample))

    def trace(self, name):
        self.log.append((name, threading.get_ident()))

    @contextmanager
    def open_sample(self, db, archive, revision, fingerprint, position, cancelled, *, at_end=False):
        self.trace("open")
        self.params = archive, revision, fingerprint, position, at_end
        self.cancelled = cancelled
        self.entered.set()
        try:
            if self.hold == "open":
                while not cancelled() and not self.stop.wait(.005):
                    pass
            if cancelled():
                raise LibraryError("DENIED", "cancelled")
            if self.fault:
                raise self.fault
            yield self
        finally:
            self.trace("close")
            self.exited.set()

    @property
    def info(self):
        self.trace("info")
        if self.fault:
            raise self.fault
        return capture.Info(F(1), F(11), F(10), 2, 262145)

    def frame_at(self, position):
        self.trace("frame")
        if position > F(10):
            raise LibraryError("INVALID", "invalid")
        return FrameKey(FP, 1, -7 if position < F(1, 2) else 29993, F(1, 60000))

    def read(self, offset, count):
        self.trace("block")
        if offset + count > 262145:
            raise LibraryError("INVALID", "invalid")
        if self.hook:
            self.hook()
        return bytes([offset % 256]) * count

    def send(self, op, **body):
        req = request(op, dict(body, operation=self.operation))
        reply = dispatch(self.app.archive, wire(req), self.app)
        self.assertEqual(reply["id"], req["id"])
        if reply["ok"]:
            self.assertEqual(reply["rev"], req["rev"])
            self.assertEqual(reply["result"]["operation"], self.operation)
        return reply

    def begin(self, start=1001):
        req = request("open", dict(OPEN, positionMs=start))
        self.operation = req["id"]
        answer = dispatch(self.app.archive, wire(req), self.app)
        self.assertEqual(answer, dict(id=self.operation, ok=True, rev=7,
                                      result=dict(state="running", operation=self.operation)))
        return req

    def poll(self):
        deadline = time.monotonic() + 4
        while True:
            result = self.send("poll")
            if not result["ok"] or result["result"]["state"] not in ("running", "closing"):
                return result
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.002)

    def ready(self):
        self.begin()
        self.assertEqual(self.poll()["result"], dict(state="ready", operation=self.operation,
                         fingerprint=FP, size=262145, frames=2, stream=1, startTicks="60000",
                         stopTicks="660000", firstPts="-7"))

    def finish(self):
        self.assertIn(self.send("close")["result"]["state"], ("closing", "closed"))
        self.assertEqual(self.poll()["result"]["state"], "closed")
        self.assertTrue(self.app.wait(2))
        self.assertTrue(self.exited.is_set())
        self.assertFalse(self.app.busy)

    def test_owner_roundtrip_and_eof(self):
        self.ready()
        self.assertEqual(self.params, (ARCHIVE, 7, FP, F(1001, 1000), False))
        result = self.send("read", offset=1, count=262144)
        self.assertLess(len(wire(result)), RESPONSE_LIMIT)
        self.assertEqual(b64decode(result["result"]["data"], validate=True), b"\1" * 262144)
        self.assertEqual(self.send("frame", ticks=1200000)["result"],
                         dict(state="frame", operation=self.operation, stream=1, fingerprint=FP,
                              ticks=1200000, pts="29993"))
        self.app.close()
        self.assertEqual(self.log[-1][0], "close")
        self.assertEqual(len({i for _, i in self.log}), 1)
        self.assertNotEqual(self.log[0][1], threading.get_ident())
        self.assertFalse(self.app.busy)

    def test_exact_end_and_request_binding(self):
        original = self.begin("end")
        self.assertEqual(self.poll()["result"]["state"], "ready")
        self.assertTrue(self.params[-1])
        for change in (dict(archive="e"*32), dict(rev=8), dict(body=dict(operation="e"*32))):
            answer = self.app.handle(request("close", dict(operation=self.operation)) | change)
            self.assertEqual(answer["error"], "DENIED")
        self.assertEqual(self.send("read", offset=262145, count=1)["error"], "INVALID")
        self.assertEqual(self.send("read", offset=262144, count=1)["result"]["count"], 1)
        self.finish()
        self.assertEqual(self.app.handle(original)["error"], "DENIED")
        self.assertEqual(self.send("read", offset=0, count=1)["error"], "DENIED")
        previous = self.operation
        self.ready()
        self.assertEqual(self.app.handle(request("poll", dict(operation=previous)))["error"], "DENIED")
        self.finish()

    def test_cancellation_during_preparation(self):
        self.hold = "open"
        self.begin()
        self.assertTrue(self.entered.wait(2))
        self.assertEqual(self.send("poll")["result"]["state"], "running")
        for req in (request("open", OPEN), request("query", {"offset": 0}) | {"op": "library.query"}):
            self.assertEqual(self.app.handle(req)["error"], "BUSY")
        self.assertEqual(self.send("read", offset=0, count=1)["error"], "BUSY")
        self.finish()
        self.assertFalse(any(name == "block" for name, _ in self.log))

    def test_no_overwrite_of_pending_selection_or_job(self):
        self.app.grant = marker = object()
        self.assertEqual(self.app.handle(request("open", OPEN))["error"], "BUSY")
        self.assertIs(self.app.grant, marker)
        self.app.grant = None
        self.ready()
        status = dict(v=1, op="archive.status", archive=None, rev=None, id="status", body={})
        self.assertEqual(dispatch(self.app.archive, wire(status), self.app)["error"], "BUSY")
        self.assertEqual(self.app.handle(request("open", OPEN))["error"], "BUSY")
        self.finish()

    def test_error_paths_and_reopen(self):
        self.fault = RuntimeError("private-marker")
        self.begin()
        answer = self.poll()
        self.assertEqual(answer["error"], "UNAVAILABLE")
        self.assertNotIn("private-marker", str(answer))
        self.assertTrue(self.app.wait(1))
        self.fault = None
        self.ready()
        self.fault = LibraryError("STALE", "stale")
        self.assertEqual(self.poll()["error"], "STALE")
        self.assertTrue(self.app.wait(1))
        self.assertEqual(self.send("read", offset=0, count=1)["error"], "DENIED")

    def test_expiry_before_and_after_read(self):
        self.ready()
        self.now += 30
        self.assertEqual(self.send("read", offset=0, count=1)["hint"], "expired")
        self.assertTrue(self.app.wait(2))
        self.ready()
        for _ in range(4):
            self.now += 25
            self.assertEqual(self.poll()["result"]["state"], "ready")
        self.hook = lambda: setattr(self, "now", self.now+20)
        answer = self.send("read", offset=0, count=1)
        self.assertEqual(answer["hint"], "expired")
        self.assertNotIn("data", answer)
        self.assertTrue(self.app.wait(2))

    def test_idle_job_expires_without_polling(self):
        import rl_sample_job as jobs
        self.app.clock = time.monotonic
        with patch.object(jobs, "_IDLE", .12):
            self.begin()
            self.assertTrue(self.entered.wait(1))
            self.assertTrue(self.exited.wait(3))
            self.assertTrue(self.app.wait(1))
            self.assertEqual(self.send("poll")["hint"], "expired")
            self.assertEqual(self.send("read", offset=0, count=1)["error"], "DENIED")

    def test_writer_revision_during_reply_assembly(self):
        self.ready()
        job = self.app.sample
        state = job.state

        def changed(name, **values):
            result = state(name, **values)
            if name == "block":
                self.fault = LibraryError("STALE", "stale")
            return result

        with patch.object(job, "state", changed):
            reply = self.send("read", offset=1, count=262144)
        self.assertEqual((reply.get("error"), reply.get("hint")), ("STALE", "stale"))
        self.assertNotIn("result", reply)
        self.assertTrue(self.app.wait(2))
        self.assertTrue(self.exited.is_set())

    def test_reacquired_after_deadline_discards_completed_block(self):
        for delay, error in ((14.99, None), (15, "timeout"), (15.01, "timeout"),
                             (29.99, "timeout"), (30, "expired")):
            with self.subTest(delay=delay):
                self.ready()
                self.hook = lambda: setattr(self, "now", self.now + delay)
                reply = self.send("read", offset=0, count=1)
                try:
                    if error:
                        self.assertEqual(reply.get("hint"), error)
                        self.assertNotIn("result", reply)
                        self.assertTrue(self.app.wait(2))
                    else:
                        self.assertEqual(reply["result"]["state"], "block")
                finally:
                    self.finish()

    def test_idle_deadline_while_handing_over_a_block(self):
        self.ready()
        self.now += 29

        def last_tick():
            readings = iter((129.9,))
            self.app.sample._clock = lambda: next(readings, 130.0)

        self.hook = last_tick
        reply = self.send("read", offset=0, count=1)
        self.assertEqual(reply.get("hint"), "expired")
        self.assertNotIn("result", reply)
        self.assertTrue(self.app.wait(2))

    def test_timeout_does_not_publish_a_late_block(self):
        import rl_sample_job as jobs
        self.ready()
        blocked = threading.Event()

        def slow():
            blocked.set()
            self.stop.wait(4)

        self.hook = slow
        with patch.object(jobs, "_REPLY_TIMEOUT", .1):
            answer = self.send("read", offset=0, count=1)
        self.assertTrue(blocked.is_set())
        self.assertEqual((answer["error"], answer["hint"]), ("UNAVAILABLE", "timeout"))
        self.assertTrue(self.app.busy)
        self.stop.set()
        self.assertTrue(self.app.wait(2))
        self.assertTrue(self.exited.is_set())
        self.assertEqual(self.send("read", offset=0, count=1)["error"], "DENIED")
        self.assertEqual(self.send("poll")["result"]["state"], "closed")

    def test_cancel_during_worker_delivery(self):
        self.ready()
        self.hook = self.app.sample.cancel
        result = self.send("read", offset=0, count=1)
        self.assertFalse(result["ok"])
        self.assertNotIn("data", result)
        self.assertTrue(self.app.wait(2))
        self.assertTrue(self.exited.is_set())
        self.assertEqual(self.send("poll")["result"]["state"], "closed")

    def test_rapid_alternating_replies(self):
        self.ready()
        for i in range(120):
            reply = self.send("read", offset=i, count=1)["result"]
            self.assertEqual(b64decode(reply["data"], validate=True), bytes([i]))
            pts = self.send("frame", ticks=60000 - i)["result"]["pts"]
            self.assertEqual(pts, "-7" if i else "29993")
        self.finish()

    def test_worker_start_failure(self):
        original = request("open", OPEN)
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("private-marker")):
            answer = self.app.handle(original)
        self.assertEqual(answer["error"], "UNAVAILABLE")
        self.assertFalse(self.app.busy)
        self.assertEqual(self.app.handle(original)["error"], "DENIED")
        self.ready()
        self.finish()


if __name__ == "__main__":
    unittest.main(verbosity=2)
