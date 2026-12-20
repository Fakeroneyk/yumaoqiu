"""TEST-229A. Only the current complete scan may reach a private preparation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import copy
from dataclasses import replace
import json
from unittest.mock import patch

from test_transactions import (
    Case, Evidence, Level, Opinion, Span, changes, encode, label, legacy_check, progress,
    running, scan, token,
)
from rl_camera.intervals import Risk
from rl_imports import ImportSession
from rl_timeline import sequential


class Task(Case):
    def setUp(self):
        super().setUp()
        self.source, self.video = self.examples[1]
        self.fp = self.video.fingerprint
        self.create()
        self.db.close()
        before = legacy_check.snapshot(self.work)
        self.addCleanup(lambda: self.assertTrue(legacy_check.snapshot(self.work) == before,
                                                "unexpected new archive or source content"))
        self.assertEqual(self.reopen(), 1)
        self.now = 1.
        self.s = self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))

    def begin(self, kind="scan"):
        return self.s.camera_begin(self.archive, 1, self.fp, 0, kind, running)

    def run_scan(self, ticket, report=progress):
        return self.s.camera_scan(ticket, running, report)

    def prepare(self, ticket, result):
        return self.s.camera_prepare(ticket, token(), result, running, progress)

    def test_new_admission_at_handoff_invalidates_prepared_bytes(self):
        other = self.enterContext(closing(ImportSession(self.db)))
        original = self.db.camera_prepare_admitted
        for finish_second in (False, True):
            trace = []
            first = self.begin()
            result = self.run_scan(first)

            def checked(*args):
                raw = original(*args)
                trace.append("prepared")
                return raw

            def at_delivery():
                if trace == ["prepared"]:
                    second = other.camera_begin(self.archive, 1, self.fp, 0, "scan", running)
                    trace.append("replaced")
                    if finish_second:
                        saved = other.camera_scan(second, running, progress)
                        raw = other.camera_prepare(second, token(), saved, running, progress)
                        self.assertIs(type(raw), bytes)
                return False

            with self.subTest(second_consumed=finish_second), patch.object(self.db, "camera_prepare_admitted", checked):
                self.reject("DENIED", self.s.camera_prepare, first, token(), result, at_delivery, progress)
                self.assertEqual(trace, ["prepared", "replaced"] + ["prepared"] * finish_second)

    def test_only_admitting_thread_can_run_the_scan(self):
        ticket = self.db.camera_admit(self.archive, 1, self.fp, 0, "scan", running)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(self.reject, "DENIED", self.db.camera_scan, ticket, running, progress).result(timeout=15)
        result = self.db.camera_scan(ticket, running, progress)
        raw = self.db.camera_prepare_admitted(ticket, token(), result, running, progress)
        self.assertIs(type(raw), bytes)

    def test_wrong_thread_cannot_burn_the_original_archive_result(self):
        ticket = self.db.camera_admit(self.archive, 1, self.fp, 0, "scan", running)
        result = self.db.camera_scan(ticket, running, progress)
        args = (ticket, token(), result, running, progress)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(self.reject, "DENIED", self.db.camera_prepare_admitted, *args).result(timeout=10)
        self.assertIs(type(self.db.camera_prepare_admitted(*args)), bytes)
        self.reject("DENIED", self.db.camera_prepare_admitted, *args)

    def test_identity_owner_and_whole_evidence(self):
        events = []
        ticket = self.begin()
        result = self.run_scan(ticket, lambda phase, i, n: events.append((i, n)) if phase == "scan" else None)
        self.assertEqual(events, [(i, 41) for i in range(1, 42)])
        self.assertIsNot(result, ticket)
        with self.assertRaises(TypeError):
            encode(result)
        other = self.enterContext(closing(ImportSession(self.db)))
        self.reject("DENIED", other.camera_prepare, ticket, token(), result, running, progress)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(self.reject, "DENIED", self.prepare, ticket, result).result(timeout=10)
        raw = self.prepare(ticket, result)
        change = changes.load(self.video, json.loads(raw)["change"])
        self.assertEqual(change.engine, "rgb-pairs-1")
        self.assertEqual(change.evidence.scans, (Span.frames(self.video, 0, 41),))
        self.assertEqual(change.evidence.stable, ())
        self.assertEqual([self.video.ordinal(o.cut) for o in change.evidence.opinions], [7, 8])
        self.assertIsNone(self.find(json.loads(raw)["operation"], raw))
        self.reject("DENIED", self.prepare, ticket, result)

    def test_token_substitution_and_replay(self):
        old = self.run_scan(self.begin())
        for transform in (copy, lambda x: old, lambda x: scan(self.video)):
            ticket = self.begin()
            actual = self.run_scan(ticket)
            self.reject("DENIED", self.prepare, ticket, transform(actual))
            self.reject("DENIED", self.prepare, ticket, actual)

    def test_wrong_kind_or_repeat_cannot_extend_ticket(self):
        self.reject("DENIED", self.run_scan, self.begin("edit"))
        ticket = self.begin()
        result = self.run_scan(ticket)
        self.reject("DENIED", self.run_scan, ticket)
        self.reject("DENIED", self.prepare, ticket, result)
        ticket = self.begin()
        self.reject("DENIED", self.s.camera_observe, ticket, (self.video.key_at(0),),
                    lambda p: True, running, progress)
        self.reject("DENIED", self.run_scan, ticket)

    def test_long_task_then_independent_lifetime(self):
        def advance(phase, done, total):
            if phase == "scan":
                self.now += 5.

        for delay in (119.999, 120., -1.):
            ticket = self.begin()
            result = self.run_scan(ticket, advance)
            self.now += delay
            if 0 <= delay < 120:
                self.assertIs(type(self.prepare(ticket, result)), bytes)
            else:
                self.reject("DENIED", self.prepare, ticket, result)
        ticket = self.begin()
        self.now += 120
        self.reject("DENIED", self.run_scan, ticket)

    def test_cancel_close_and_timeout_at_different_points(self):
        for cause, stop in (("cancel", 1), ("expire", 10), ("close", 41)):
            visited = []

            def stop_at(phase, i, n):
                if phase == "scan":
                    visited.append(i)
                    if i == stop:
                        if cause == "cancel":
                            self.s.camera_cancel()
                        elif cause == "expire":
                            self.now += 21600
                        else:
                            self.s.close()

            ticket = self.begin()
            self.reject("DENIED", self.run_scan, ticket, stop_at)
            self.assertEqual(visited, list(range(1, stop + 1)))
            self.assertFalse(self.s.busy)
            self.reject("DENIED", self.run_scan, ticket)

    def test_active_reentry_and_interrupted_report(self):
        ticket = self.begin()

        def report(phase, i, n):
            if phase == "scan" and i == 2:
                self.reject("BUSY", self.begin)
                self.reject("BUSY", self.run_scan, ticket)
                self.reject("BUSY", self.prepare, ticket, object())
                raise RuntimeError("interrupted")

        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.run_scan(ticket, report)
        self.reject("DENIED", self.run_scan, ticket)
        self.assertFalse(self.s.busy)

    def test_incomplete_or_repeated_real_decode_never_grants(self):
        original = sequential.decode
        for fault in ("skip", "repeat", "count", "wrong"):
            def corrupt(source, video, receive, cancelled):
                def forward(picture):
                    if video.ordinal(picture.key) == 7:
                        if fault == "skip":
                            return
                        if fault == "repeat":
                            receive(picture)
                        if fault == "wrong":
                            picture = replace(picture, key=self.examples[0][1].key_at(7))
                    receive(picture)

                count = original(source, video, forward, cancelled)
                return count - int(fault == "count")

            ticket = self.begin()
            with patch.object(sequential, "decode", corrupt):
                self.reject("INVALID", self.run_scan, ticket)
            self.reject("DENIED", self.run_scan, ticket)

    def test_scan_prepared_against_same_axis_only(self):
        import rl_inspection
        original = rl_inspection.describe
        ticket = self.begin()
        result = self.run_scan(ticket)

        def turn(*args, **kwargs):
            video, _ = original(*args, **kwargs)
            return video, 90

        with patch.object(rl_inspection, "describe", turn):
            self.reject("DENIED", self.prepare, ticket, result)
        self.reject("DENIED", self.prepare, ticket, result)


class Rescan(Case):
    def setUp(self):
        super().setUp()
        self.source, self.video = self.examples[1]
        self.fp = self.video.fingerprint
        self.create(managed=True)
        self.s = self.enterContext(closing(ImportSession(self.db)))

    def test_new_revision_makes_result_stale(self):
        ticket = self.s.camera_begin(self.archive, 1, self.fp, 0, "scan", running)
        result = self.s.camera_scan(ticket, running, progress)
        self.db.library_annotate(self.archive, 1, token(), label(self.fp))
        self.reject("STALE", self.s.camera_prepare, ticket, token(), result, running, progress)
        self.assertIsNone(self.rows(2))

    def test_adoption_respects_manual_dismissal_and_an_independent_risk(self):
        def submit(rev, action=None):
            op = token()
            if action is None:
                ticket = self.s.camera_begin(self.archive, rev, self.fp, rev if rev > 1 else 0, "scan", running)
                result = self.s.camera_scan(ticket, running, progress)
                raw = self.s.camera_prepare(ticket, op, result, running, progress)
            else:
                raw = self.db.camera_prepare(self.archive, rev, op, self.fp, action, running, progress)
            self.assertEqual(self.save(op, raw, rev)[0], rev + 1)

        submit(1)
        initial = self.rows(2)
        self.assertEqual(initial.pending, (2,))
        self.assertEqual(initial.adopted, ())
        self.assertFalse(any(part.cuts for part in initial.sections))
        submit(2, changes.Adopt(2))
        original = self.rows(3)
        self.assertEqual([part.start for part in original.sections if part.cuts], [7, 8])
        first = original.events[0].detail.evidence.opinions[0]
        dismiss = changes.Edit(Opinion(first.event, first.scope, Level.MANUAL, None, "dismiss"))
        submit(3, dismiss)
        risk = Risk(Span.frames(self.video, 6, 9), "motion")
        seed = scan(self.video)
        submit(4, replace(seed, evidence=Evidence(scans=seed.evidence.scans, risks=(risk,))))
        submit(5, changes.Adopt(5))
        before = self.rows(6)
        submit(6)
        self.assertEqual(self.rows(7).sections, before.sections)
        submit(7, changes.Adopt(7))
        self.s.close()
        self.assertEqual(self.reopen(), 8)
        after = self.rows(8)
        self.assertEqual(after.pending, ())
        self.assertEqual(after.adopted, (2, 5, 7))
        self.assertEqual(after.active_edits, (4,))
        self.assertEqual(after.events[0].detail, after.events[5].detail)
        self.assertEqual([part.start for part in after.sections if part.cuts], [8])
        self.assertTrue(any("motion" in part.blocked and part.start <= 7 < part.stop for part in after.sections))
        self.assertTrue(all("unstable" in part.blocked for part in after.sections))
