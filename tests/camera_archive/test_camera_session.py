"""TEST-225A. Per-connection camera ownership, no external save protocol."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import copy
from io import BytesIO
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from test_transactions import (
    changes, encode, label, legacy_check, prepared, progress, register, running, token,
)
from scan_reference import ScanCase
from main import dispatch, serve
from rl_capture import open_sample
from rl_imports import ImportSession
from rl_sample_job import _Review
from rl_wire import error


def status():
    return dict(v=1, op="archive.status", id=token(), archive=None, rev=None, body={})


class SessionCase(ScanCase):
    def setUp(self):
        super().setUp()
        self.create()
        source, self.other_video = self.examples[1]
        register(self.db, self.archive, 1, source, self.other_video, self.work)
        self.db.close()
        self.before = legacy_check.snapshot(self.work)
        # Registered before the new lease and all sessions, runs after their close.
        self.addCleanup(self.check_files)
        self.rev = self.reopen()
        self.assertEqual(self.rev, 2)
        self.now = 100.
        self.s = self.session()
        self.op = token()
        self.expected = prepared(self.video, self.archive, self.rev, self.op, self.references[self.fp])

    def check_files(self):
        self.assertTrue(self.before == legacy_check.snapshot(self.work),
                        "preparation changed archive or origin")

    def session(self, **kwargs):
        return self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now, **kwargs)))

    def command(self, op, **body):
        return dict(v=1, op=op, id=token(), archive=self.archive, rev=self.rev, body=body)

    def begin(self, cancelled=running):
        ticket = self.s.camera_begin(self.archive, self.rev, self.fp, 0, "scan", cancelled)
        self.candidate = self.s.camera_scan(ticket, cancelled, progress)
        return ticket

    def prepare(self, ticket, report=progress):
        return self.s.camera_prepare(ticket, self.op, self.candidate, running, report)

    def accept_once(self, ticket):
        result = self.prepare(ticket)
        self.assertIs(type(result), bytes)
        self.assertTrue(result == self.expected, "not the original canonical request")
        self.reject("DENIED", self.prepare, ticket)

    def before_delivery(self, intervene, code, *, final_callback=False):
        ticket = self.begin()
        prepare = self.db.camera_prepare_admitted
        seen = []

        def delayed(*args, **kwargs):
            result = prepare(*args, **kwargs)
            self.assertTrue(result == self.expected)
            seen.append("prepared")
            if not final_callback:
                intervene()
                seen.append("intervened")
            return result

        def cancelled():
            if final_callback and seen == ["prepared"]:
                intervene()
                seen.append("intervened")
            return False

        with patch.object(self.db, "camera_prepare_admitted", delayed):
            self.reject(code, self.s.camera_prepare, ticket, self.op, self.candidate, cancelled, progress)
        self.assertEqual(seen, ["prepared", "intervened"])


class CameraSession(SessionCase):
    def test_connection_and_current_thread(self):
        other = self.session()
        ticket = self.begin()
        self.reject("DENIED", other.camera_prepare, ticket, token(), self.candidate, running, progress)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(self.reject, "DENIED", self.prepare, ticket).result(timeout=10)
        self.accept_once(ticket)

    def test_replaced_ticket_old_sample_and_copy_do_not_consume_new(self):
        old = self.begin()
        current = self.begin()
        self.assertIsNot(old, current)
        review = _Review(self.archive, self.rev, token(), self.fp, {}, self.now + 120)
        for wrong in (old, copy(current), review, review.operation, self.expected, object(), None):
            self.reject("DENIED", self.prepare, wrong)
        with self.assertRaises(TypeError):
            encode(current)
        self.accept_once(current)

    def test_switch_recording_while_both_heads_are_empty(self):
        old = self.begin()
        second = self.other_video
        new = self.s.camera_begin(self.archive, self.rev, second.fingerprint, 0, "scan", running)
        self.reject("DENIED", self.prepare, old)
        result = self.s.camera_scan(new, running, progress)
        raw = self.s.camera_prepare(new, self.op, result, running, progress)
        action = self.references[second.fingerprint]
        self.assertTrue(raw == prepared(second, self.archive, self.rev, self.op, action))
        self.assertNotEqual(json.loads(raw)["axis"], json.loads(self.expected)["axis"])

    def test_wrong_action_consumes_only_its_attempt(self):
        ticket = self.begin()
        self.reject("DENIED", self.s.camera_prepare, ticket, self.op, changes.Adopt(1), running, progress)
        self.reject("DENIED", self.prepare, ticket)

    def test_clock_before_at_beyond_deadline_and_rollback(self):
        ticket = self.begin()
        self.now += 119.999
        self.accept_once(ticket)
        for change in (120., 1200., -1.):
            self.now = 100.
            ticket = self.begin()
            self.now += change
            self.reject("DENIED", self.prepare, ticket)
            self.now = 101.
            self.reject("DENIED", self.prepare, ticket)

    def test_admission_time_counts_towards_expiry(self):
        def delayed():
            self.now = 220.
            return False

        self.reject("DENIED", self.s.camera_begin, self.archive, self.rev, self.fp, 0, "scan", delayed)

    def test_other_requests_status_and_explicit_cancel(self):
        ticket = self.begin()
        self.assertTrue(self.s.handle(self.command("library.query", offset=0))["ok"])
        self.reject("DENIED", self.prepare, ticket)
        ticket = self.begin()
        self.assertTrue(dispatch(self.db, encode(status()), self.s)["ok"])
        self.reject("DENIED", self.prepare, ticket)
        ticket = self.begin()
        self.s.camera_cancel()
        self.reject("DENIED", self.prepare, ticket)
        self.accept_once(self.begin())

    def test_wrong_archive_and_client_close(self):
        self.reject("DENIED", self.s.camera_begin, token(), self.rev, self.fp, 0, "scan", running)
        ticket = self.begin()
        self.s.close()
        self.reject("DENIED", self.prepare, ticket)
        self.reject("DENIED", self.begin)

    def select_file(self):
        # Only the picker metadata is synthetic. Issue the ordinary file grant.
        picker = self.session(prepare=lambda path: SimpleNamespace(
            name="sample.mp4", size=10, free=100, copy_bytes=10))
        selection = self.command("library.prepare", path=str(self.source))
        self.assertTrue(picker.handle(selection)["ok"])
        return picker, selection["id"]

    def test_active_file_selection(self):
        picker, _ = self.select_file()
        self.reject("BUSY", picker.camera_begin, self.archive, self.rev, self.fp, 0, "scan", running)

    def test_cancelled_file_selection_id_cannot_be_used_for_camera(self):
        picker, prior = self.select_file()
        closed = picker.handle(self.command("library.cancel", operation=prior))
        self.assertTrue(closed["ok"] and closed["result"]["state"] == "cancelled")
        self.assertIn(prior, picker.issued)
        ticket = picker.camera_begin(self.archive, self.rev, self.fp, 0, "scan", running)
        candidate = picker.camera_scan(ticket, running, progress)
        self.reject("DENIED", picker.camera_prepare, ticket, prior, candidate, running, progress)

    def test_live_sample_blocks_admission(self):
        # Hold the actual sample worker before its first source access.
        entered, release = Event(), Event()

        def hold(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise TimeoutError()
            return open_sample(*args, **kwargs)

        with patch("rl_capture.open_sample", hold):
            try:
                command = self.command("sample.open", fingerprint=self.fp, positionMs=0)
                self.assertTrue(self.s.handle(command)["ok"])
                self.assertTrue(entered.wait(5) and self.s.busy)
                self.reject("BUSY", self.begin)
            finally:
                if self.s.sample is not None:
                    self.s.sample.cancel()
                release.set()
                self.assertTrue(self.s.wait(10))

    def test_cancel_close_or_expire_during_probe(self):
        for cause in ("cancel", "expire", "close"):
            with self.subTest(cause=cause):
                seen = []

                def report(phase, *args):
                    if phase != "probe":
                        return
                    seen.append(phase)
                    if cause == "cancel":
                        self.s.camera_cancel()
                    elif cause == "expire":
                        self.now += 120.
                    else:
                        self.s.close()

                ticket = self.begin()
                self.reject("DENIED", self.prepare, ticket, report)
                self.assertEqual(seen, ["probe"])
                self.reject("DENIED", self.prepare, ticket)

    def test_reentry_cannot_replace_running_preparation(self):
        ticket = self.begin()
        seen = []

        def report(phase, *args):
            if phase == "probe":
                seen.append(phase)
                self.reject("BUSY", self.begin)
                self.reject("BUSY", self.prepare, ticket)

        self.assertTrue(self.prepare(ticket, report) == self.expected)
        self.assertEqual(seen, ["probe"])

    def test_revocation_after_real_prepare_before_delivery(self):
        self.before_delivery(self.s.camera_cancel, "DENIED")

    def test_archive_closed_before_delivery(self):
        self.before_delivery(self.db.close, "DENIED")

    def test_archive_closed_in_final_callback(self):
        self.before_delivery(self.db.close, "DENIED", final_callback=True)

    def interrupt_probe(self, action):
        # Stop the worker at a real source probe, while its writer remains pinned.
        entered, resume = Event(), Event()

        def hold(phase, *args):
            if phase == "probe":
                entered.set()
                self.assertTrue(resume.wait(12))

        def worker():
            ticket = self.begin()
            self.reject("DENIED", self.prepare, ticket, hold)

        with ThreadPoolExecutor(max_workers=2) as pool:
            job = pool.submit(worker)
            try:
                self.assertTrue(entered.wait(8) and self.s.busy)
                self.assertFalse(self.s.wait(0))
                action(pool)
                self.assertTrue(self.s.busy)
                self.assertFalse(self.s.wait(0))
            finally:
                resume.set()
            self.assertTrue(self.s.wait(8))
            job.result(timeout=8)
        self.assertFalse(self.s.busy)

    def test_external_cancel_then_drain_and_retry(self):
        self.interrupt_probe(lambda pool: self.s.camera_cancel())
        self.accept_once(self.begin())

    def test_external_close_waits_for_drain(self):
        waiting = Event()
        original = self.s.wait
        closing_tasks = []

        def observe_wait(timeout=None):
            if timeout is None:
                waiting.set()
            return original(timeout)

        def close(pool):
            closing_tasks.append(pool.submit(self.s.close))
            self.assertTrue(waiting.wait(3))
            self.assertFalse(closing_tasks[0].done())

        with patch.object(self.s, "wait", observe_wait):
            self.interrupt_probe(close)
        closing_tasks[0].result(timeout=1)
        self.reject("DENIED", self.begin)

    def test_status_and_query_report_busy_until_worker_drains(self):
        for request in (status(), self.command("library.query", offset=0)):
            def interrupt(pool):
                reply = dispatch(self.db, encode(request), self.s)
                self.assertEqual(reply, error(request["id"], "BUSY"))

            self.interrupt_probe(interrupt)
            self.assertTrue(dispatch(self.db, encode(request), self.s)["ok"])

    def test_real_service_rejects_write_commands_and_stays_usable(self):
        self.s.close()
        self.db.close()
        requests = [status()]
        for op in ("camera.begin", "camera.prepare", "camera.save", "camera.admit"):
            requests.append(self.command(op, fingerprint=self.fp, change=json.loads(self.expected)))
        requests.append(self.command("library.query", offset=0))
        channel = BytesIO(b"".join(encode(req) + b"\n" for req in requests))
        replies = BytesIO()
        self.assertEqual(serve(channel, replies), 0)
        rows = [json.loads(row) for row in replies.getvalue().splitlines()]
        self.assertEqual(len(rows), len(requests))
        self.assertTrue(rows[0]["ok"] and not rows[0]["result"]["readOnly"])
        self.assertEqual(rows[1:-1], [error(None, "INVALID")] * (len(rows) - 2))
        self.assertTrue(rows[-1]["ok"] and rows[-1]["rev"] == self.rev)


class AdvancedConnection(SessionCase):
    def check_files(self):
        after = legacy_check.snapshot(self.work)
        self.assertTrue(self.before.items() <= after.items(), "prior files changed")
        item, = (name for name in after.keys() - self.before.keys()
                 if name.startswith(f"archive/videos/{self.other_video.fingerprint}/items/"))
        self.assertTrue(after.keys() - self.before.keys() == {
            item, "archive/commits/000000000003.json", "archive/receipts/000000000003.json"
        }, "unexpected files beyond the one B annotation")

    def annotate(self):
        saved, _ = self.db.library_annotate(self.archive, self.rev, token(),
                                            label(self.other_video.fingerprint))
        self.assertEqual(saved, self.rev + 1)

    def test_other_recording_advanced_before_delivery(self):
        self.before_delivery(self.annotate, "STALE")

    def test_other_recording_advanced_in_final_callback(self):
        self.before_delivery(self.annotate, "STALE", final_callback=True)
