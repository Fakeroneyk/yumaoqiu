"""d10a. Exercise the real command reader and sample worker with controlled media and storage."""
from contextlib import contextmanager
from fractions import Fraction as F
import json
from pathlib import Path
import sys
from threading import Event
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


ARCHIVE = "a" * 32
FP = "b" * 64
CLIP = dict(stream=1, startTicks="60000", stopTicks="660000", firstPts="-7", frames=2)
HISTORY = dict(fingerprint=FP, clip=None, offset=0)
SAVE = dict(fingerprint=FP, clip=CLIP, version=0, sample="c" * 32, restore=0, observed=True,
            answers=dict(court="keep", feet="adjust", far="keep", shake="good"))
RESTORE = dict(SAVE, version=6, restore=5, sample=None, observed=False,
               answers=dict(court="unknown", feet="good", far="unknown", shake="unknown"))


def request(op, body, **fields):
    return json.dumps(dict(v=1, archive=ARCHIVE, id=uuid4().hex, rev=7,
                           op=op, body=body) | fields).encode("ascii")


class Protocol(unittest.TestCase):
    def test_shape_and_nested_validation(self):
        for op, body in (("quality.history", HISTORY), ("quality.save", SAVE),
                         ("quality.lookup", SAVE), ("quality.save", RESTORE)):
            self.assertEqual(parse(request(op, body))["body"], body)
            bad = [dict(body, extra=0), dict(body, clip=dict(CLIP, frames=True)),
                   dict(body, clip=dict(CLIP, firstPts="-0"))]
            bad.extend({k: v for k, v in body.items() if k != field} for field in body)
            if op == "quality.history":
                bad.extend((dict(body, offset=1), dict(body, offset=False)))
            else:
                bad.extend((dict(body, version=True), dict(body, observed=1),
                            dict(body, answers=dict(body["answers"], court=None))))
            for invalid in bad:
                with self.subTest(op=op, invalid=invalid), self.assertRaises(ValueError):
                    parse(request(op, invalid))
            with self.assertRaises(ValueError):
                parse(request(op, body, rev=10**12))
        for op in ("quality.save", "quality.lookup"):
            with self.assertRaises(ValueError):
                parse(request(op, SAVE, id=SAVE["sample"]))
        self.assertFalse(dispatch(None, request("quality.save", SAVE))["ok"])


class Storage:
    """A commit point and a separately fallible acknowledgement."""

    def __init__(self):
        self.rev = 7
        self.saved = {}
        self.read_only = False
        self.fault = None
        self.writes = 0

    def status(self):
        return self.rev, dict(archive=ARCHIVE, readOnly=self.read_only, recordings=1)

    def quality_history(self, archive, rev, body):
        return dict(fingerprint=FP, offset=body["offset"], supported=True, total=0, rows=[])

    def quality_find(self, archive, op, body):
        if op in self.saved:
            target, result = self.saved[op]
            if target != body:
                raise LibraryError("CONFLICT", "conflict")
            return result

    def quality_save(self, archive, rev, op, body):
        self.writes += 1
        if self.fault == "before":
            raise LibraryError("NO_SPACE", "space")
        self.rev += 1
        result = self.rev, dict(state="saved", fingerprint=FP, version=self.rev, recordings=1)
        self.saved[op] = body, result
        if self.fault == "after":
            raise RuntimeError("private-marker")
        return result


class Session(unittest.TestCase):
    def setUp(self):
        self.db = Storage()
        self.now = 100.
        self.app = ImportSession(self.db, clock=lambda: self.now)
        self.release = Event()
        self.release.set()
        self.fail_release = False
        self.frames = 2
        self.addCleanup(self.app.close)
        self.addCleanup(self.release.set)
        self.enterContext(patch.object(capture, "open_sample", self.media))

    @contextmanager
    def media(self, *args, **kwargs):
        yield self
        if not self.release.wait(4) or self.fail_release:
            raise RuntimeError("private-marker")

    @property
    def info(self):
        return capture.Info(F(1), F(11), F(10), self.frames, 10)

    def read(self, offset, count):
        if offset + count > 10:
            raise LibraryError("INVALID", "invalid")
        return b"x" * count

    def frame_at(self, position):
        first = self.frames == 1 or position < F(1, 2)
        return FrameKey(FP, 1, -7 if first else 29993, F(1, 60000))

    def send(self, op="quality.save", body=SAVE, **fields):
        return dispatch(self.db, request(op, body, **fields), self.app)

    def sample(self, op, **body):
        return self.send("sample." + op, dict(operation=self.operation, **body))

    def view(self, *, ready=True, read=True, frame=0, operation=SAVE["sample"]):
        self.operation = operation
        start = self.send("sample.open", dict(fingerprint=FP, positionMs=1000), id=operation)
        self.assertEqual(start["result"]["state"], "running")
        deadline = time.monotonic() + 2
        while self.app.sample._end is None:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.001)
        if ready:
            self.assertEqual(self.sample("poll")["result"]["state"], "ready")
        if read:
            self.assertTrue(self.sample("read", offset=0, count=1)["result"]["data"])
        if frame is not None:
            self.assertTrue(self.sample("frame", ticks=frame)["ok"])

    def finish(self):
        self.assertTrue(self.sample("close")["ok"])
        self.assertTrue(self.app.wait(2))
        self.assertEqual(self.sample("poll")["result"]["state"], "closed")

    def test_save_once_replay_and_conflict(self):
        self.view()
        self.assertEqual(self.send()["error"], "BUSY")
        self.assertTrue(self.sample("poll")["ok"])
        self.finish()
        op = uuid4().hex
        self.assertEqual(self.send("quality.lookup", id=op)["result"],
                         dict(state="absent", fingerprint=FP))
        self.assertTrue(self.send("quality.history", HISTORY)["ok"])
        self.assertEqual(self.db.writes, 0)
        self.now += 119.99
        saved = self.send(id=op)
        self.assertEqual(saved, dict(id=op, ok=True, rev=8,
                                     result=dict(state="saved", version=8, recordings=1, fingerprint=FP)))
        self.assertEqual(self.send(rev=8)["error"], "DENIED")
        self.now += 10
        for command in ("quality.save", "quality.lookup"):
            self.assertEqual(self.send(command, id=op), saved)
            self.assertEqual(self.send(command, dict(SAVE, version=1), id=op)["error"], "CONFLICT")
        self.assertEqual(self.send("quality.lookup")["rev"], 8)
        self.assertEqual(self.send()["error"], "STALE")
        self.assertEqual(self.db.writes, 1)

    def test_no_self_report_or_changes_to_sample_identity(self):
        self.assertEqual(self.send()["error"], "DENIED")
        self.view()
        self.finish()
        for name, value in (("startTicks", "60001"), ("stopTicks", "659999"), ("firstPts", "-6"),
                            ("stream", 0), ("frames", 3)):
            with self.subTest(field=name):
                body = dict(SAVE, clip=CLIP | {name: value})
                self.assertEqual(self.send(body=body)["error"], "DENIED")
        self.assertEqual(self.send(body=dict(SAVE, sample=uuid4().hex))["error"], "DENIED")
        self.assertEqual(self.send(body=dict(SAVE, fingerprint="d"*64))["error"], "DENIED")
        self.assertEqual(self.send(archive="d"*32)["error"], "DENIED")
        self.db.rev += 1
        self.assertEqual(self.send(rev=8)["error"], "DENIED")
        self.assertEqual(self.db.writes, 0)

    def test_incomplete_or_failed_observation(self):
        for scenario in ("no ready", "no read", "no frame", "different frame", "expired",
                         "invalid read", "cancel", "failed release"):
            with self.subTest(scenario=scenario):
                op = uuid4().hex
                self.view(ready=scenario != "no ready", read=scenario != "no read",
                          frame={"no frame": None, "different frame": 60000}.get(scenario, 0), operation=op)
                if scenario == "expired":
                    self.now += 30
                if scenario == "invalid read":
                    self.assertEqual(self.sample("read", offset=10, count=1)["error"], "INVALID")
                if scenario == "cancel":
                    self.app.sample.cancel()
                self.fail_release = scenario == "failed release"
                self.finish()
                self.assertEqual(self.send(body=dict(SAVE, sample=op))["error"], "DENIED")
        self.assertEqual(self.db.writes, 0)

    def test_only_handoffs_after_ready_count(self):
        self.view(ready=False)
        self.assertEqual(self.sample("poll")["result"]["state"], "ready")
        self.finish()
        self.assertEqual(self.send()["error"], "DENIED")
        op = uuid4().hex
        self.view(operation=op, read=False)
        with patch.object(self, "read", return_value=b""):
            reply = self.sample("read", offset=0, count=1)
        self.finish()
        self.assertEqual(self.send(body=dict(SAVE, sample=op))["error"], "DENIED")
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(self.db.writes, 0)

    def test_changed_frame_identity_is_not_a_clean_observation(self):
        for stream, pts, request_op in ((2, -7, "frame"), (1, -6, "frame"), (1, -6, "poll")):
            with self.subTest(stream=stream, pts=pts, request_op=request_op):
                op = uuid4().hex
                self.view(operation=op)
                with patch.object(self, "frame_at", return_value=FrameKey(FP, stream, pts, F(1, 60000))):
                    reply = self.sample("frame", ticks=0) if request_op == "frame" else self.sample("poll")
                self.finish()
                saved = self.send(body=dict(SAVE, sample=op))
                self.assertEqual(saved.get("error"), "DENIED", saved)
                self.assertFalse(reply["ok"], reply)
        self.assertEqual(self.db.writes, 0)

    def test_cross_reply_consistency(self):
        # Each answer fits the isolated timestamp. No one timeline can
        # explain the pairs, even when the caller seeks out of order.
        for frames, first, last in (
                (2, (12, 5), (12, 0)), (2, (12, 5), (13, 0)),
                (2, (14, 0), (10, 5)), (2, (10, 5), (14, 7)),
                (3, (14, 0), (18, 7)), (3, (18, 7), (14, 0)),
                (3, (1199998, 8), (14, 0))):
            with self.subTest(frames=frames, first=first, last=last):
                op = uuid4().hex
                self.frames = frames
                self.view(operation=op)
                for ticks, offset in (first, last):
                    past = FrameKey(FP, 1, -7 + offset, F(1, 60000))
                    with patch.object(self, "frame_at", return_value=past):
                        reply = self.sample("frame", ticks=ticks)
                    if (ticks, offset) == first:
                        self.assertTrue(reply["ok"])
                        self.assertEqual(self.sample("poll")["result"]["state"], "ready")
                self.finish()
                self.assertEqual(self.send(body=dict(SAVE, sample=op, clip=dict(CLIP, frames=frames))).get(
                    "error"), "DENIED")
                self.assertEqual((reply.get("error"), reply.get("hint")), ("INVALID", "format"))
        self.assertEqual(self.db.writes, 0)

    def test_reverse_repeated_and_adjacent_ranges(self):
        self.frames = 3
        self.view(frame=None)
        for ticks, offset in ((1200000, 8), (16, 8), (14, 7), (15, 7), (13, 0), (0, 0), (16, 8)):
            key = FrameKey(FP, 1, -7 + offset, F(1, 60000))
            with patch.object(self, "frame_at", return_value=key):
                self.assertTrue(self.sample("frame", ticks=ticks)["ok"])
        self.finish()
        self.assertEqual(self.send(body=dict(SAVE, clip=dict(CLIP, frames=3)))["result"]["state"], "saved")

    def test_nonzero_frame_bounds(self):
        # One preview tick is half a source tick. At the exact end only the
        # last in-range tick can still hold a frame.
        for frames, ticks, stream, offset in (
                (2, 1, 1, 1), (2, 60000, 2, 30000), (2, 60000, 1, -1),
                (2, 60001, 1, 30001), (1, 60000, 1, 1), (2, 1200000, 1, 0),
                (3, 1199999, 1, 1), (2, 1200000, 1, 600000)):
            with self.subTest(frames=frames, ticks=ticks, stream=stream, offset=offset):
                op = uuid4().hex
                self.frames = frames
                self.view(operation=op)
                bad = FrameKey(FP, stream, -7 + offset, F(1, 60000))
                with patch.object(self, "frame_at", return_value=bad):
                    reply = self.sample("frame", ticks=ticks)
                self.finish()
                self.assertEqual((reply.get("error"), reply.get("hint")), ("INVALID", "format"), reply)
                body = dict(SAVE, sample=op, clip=dict(CLIP, frames=frames),
                            answers=dict(SAVE["answers"], shake="keep"), observed=False)
                self.assertEqual(self.send(body=body)["error"], "DENIED")
        self.assertEqual(self.db.writes, 0)

    def test_valid_held_frame_boundary_and_exact_end(self):
        self.view(frame=1)
        for ticks, pts in ((59999, "-7"), (60000, "29993"), (1200000, "29993")):
            self.assertEqual(self.sample("frame", ticks=ticks)["result"]["pts"], pts)
        self.finish()
        self.assertEqual(self.send()["result"]["state"], "saved")

    def test_disk_lookup_cannot_extend_authorization(self):
        self.view()
        self.finish()

        def lookup(*args):
            self.now += 120

        with patch.object(self.db, "quality_find", lookup):
            self.assertEqual(self.send()["hint"], "expired")
        self.assertEqual(self.db.writes, 0)

    def test_explicit_close_can_finish_after_the_idle_limit(self):
        self.view()
        self.now += 29
        self.release.clear()
        self.assertEqual(self.sample("close")["result"]["state"], "closing")
        self.now += 2
        self.release.set()
        self.assertTrue(self.app.wait(2))
        self.assertEqual(self.send()["result"]["state"], "saved")

    def test_close_only_hands_off_after_release_and_does_not_extend_deadline(self):
        self.view()
        self.release.clear()
        self.assertEqual(self.sample("close")["result"]["state"], "closing")
        self.assertEqual(self.send()["error"], "BUSY")
        self.now += 2
        self.release.set()
        self.assertTrue(self.app.wait(2))
        self.now += 118
        self.finish()
        self.assertEqual(self.send()["error"], "DENIED")
        self.assertEqual(self.db.writes, 0)

    def test_new_sample_or_other_task_revokes_previous_evidence(self):
        self.view()
        self.finish()
        other = uuid4().hex
        self.view(operation=other)
        self.finish()
        self.assertEqual(self.send()["error"], "DENIED")
        with patch.object(self.db, "library_verify", create=True, return_value={}):
            self.send("library.verify", dict(fingerprint=FP))
            self.assertTrue(self.app.wait(2))
        self.assertEqual(self.send(body=dict(SAVE, sample=other))["error"], "DENIED")
        self.assertEqual(self.db.writes, 0)

    def test_failures_before_and_after_publication(self):
        self.view()
        self.finish()
        op = uuid4().hex
        self.db.fault = "before"
        self.assertEqual(self.send(id=op)["error"], "NO_SPACE")
        self.assertEqual(self.send("quality.lookup", id=op)["result"]["state"], "absent")
        self.db.fault = "after"
        self.assertEqual(self.send(id=op)["result"]["state"], "saved")
        self.assertEqual(self.send(id=op)["rev"], 8)
        self.assertEqual(self.db.writes, 2)

    def test_lookup_after_lost_acknowledgement_retires_old_evidence(self):
        self.view()
        self.finish()
        op = uuid4().hex
        self.db.fault = "after"
        with patch.object(self.db, "quality_find", side_effect=[None, LibraryError("NO_SPACE", "space")]):
            self.assertEqual(self.send(id=op)["error"], "NO_SPACE")
        self.assertEqual(self.send("quality.lookup", id=op)["result"]["state"], "saved")
        self.assertIsNone(self.app.review)
        self.assertEqual(self.db.writes, 1)

    def test_restore_read_only_and_pending_selection(self):
        self.app.grant = marker = object()
        for command in ("quality.save", "quality.lookup", "quality.history"):
            body = HISTORY if command == "quality.history" else RESTORE
            self.assertEqual(self.send(command, body)["error"], "BUSY")
            self.assertIs(self.app.grant, marker)
        self.app.grant = None
        op = uuid4().hex
        saved = self.send(body=RESTORE, id=op)
        self.assertEqual(saved["rev"], 8)
        self.db.read_only = True
        self.assertEqual(self.send(body=RESTORE, id=op)["error"], "DENIED")
        self.assertTrue(self.send("quality.history", HISTORY, rev=8)["ok"])
        self.assertEqual(self.send("quality.history", HISTORY)["error"], "STALE")
        self.assertEqual(self.send("quality.lookup", RESTORE, id=op), saved)
        self.assertEqual(self.db.writes, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
