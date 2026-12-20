"""TEST-232. Compare draft changes on the admitted synthetic recording, without publishing."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from unittest.mock import patch

from test_transactions import (
    Case, Journal, Level, Opinion, PLANE, Span, changes, digest, files, label, legacy, legacy_check,
    progress, running, scan, token,
)
from rl_camera.intervals import Risk
from rl_imports import ImportSession
import rl_camera_archive as camera


class ImpactSession(Case):
    def setUp(self):
        super().setUp()
        self.now = 40.
        self.rev, self.head = 1, 0
        self.whole = self.span(0, len(self.video))
        # Use only a fresh copy of the sealed synthetic source, even for the rewrite case.
        copy = self.base / (self._testMethodName + ".mp4")
        with copy.open("xb") as stream:
            stream.write(files.read(self.source, self.source.stat().st_size))
        self.source = copy
        self.create()

    def seed(self, change):
        op = token()
        raw = self.db.camera_prepare(self.archive, self.rev, op, self.fp, change, running, progress)
        self.rev, _ = self.save(op, raw, self.rev)
        self.head = self.rev
        return self.rev

    def start(self):
        self.db.close()
        before = legacy_check.snapshot(self.work)
        self.addCleanup(lambda: self.assertTrue(before == legacy_check.snapshot(self.work),
                                                "impact changed an archive or local origin"))
        self.assertEqual(self.reopen(), self.rev)
        self.s = self.session()

    def session(self):
        return self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))

    def begin(self, kind, session=None):
        return (session or self.s).camera_begin(self.archive, self.rev, self.fp, self.head, kind, running)

    def span(self, i, j):
        return Span.frames(self.video, i, j)

    def see(self, ticket, *positions, skip=None):
        keys = tuple(self.video.key_at(i) for i in positions)
        accepted = self.s.camera_observe(ticket, keys, lambda p: self.video.ordinal(p.key) != skip,
                                         running, progress)
        self.assertEqual(accepted, sum(i != skip for i in positions))

    def impact(self, ticket, change, cancelled=running, report=progress):
        return self.s.camera_impact(ticket, change, cancelled, report)

    def cut(self, i=3):
        return changes.Edit(Opinion("edge", self.whole, Level.MANUAL, self.video.key_at(i), "cut"))

    def test_repeat_preserves_observations_no_publication(self):
        self.start()
        ticket = self.begin("edit")
        self.see(ticket, 2, 3, 4)
        forbidden = AssertionError("impact attempted to prepare or commit")
        with patch.object(Journal, "prepare", side_effect=forbidden), \
                patch.object(Journal, "commit", side_effect=forbidden), \
                patch.object(self.db, "camera_save", side_effect=forbidden):
            first = self.impact(ticket, self.cut())
            self.assertEqual((first.revision, first.head, first.kind), (1, 0, "edit"))
            self.assertEqual(first.required, (self.span(2, 4),))
            self.assertTrue(first.unverified)
            self.assertEqual(first, self.impact(ticket, self.cut()))
            self.assertEqual(self.impact(ticket, self.cut(4)).required, (self.span(3, 5),))
            self.assertFalse(self.s.issued)
        op = token()
        expected = self.db.camera_prepare(self.archive, self.rev, op, self.fp, self.cut(), running, progress)
        self.assertEqual(self.s.camera_prepare(ticket, op, self.cut(), running, progress), expected)
        self.reject("DENIED", self.impact, ticket, self.cut())
        self.assertIsNone(self.find(op, expected))
        self.assertIsNone(self.rows(1))

    def test_hole_prefetch_and_failure_retire_observations(self):
        self.seed(changes.Adopt(self.seed(scan(self.video))))
        self.start()
        confirm = changes.Confirm(self.span(1, 4))
        for positions in ((1, 3), (1, 2, 3)):
            ticket = self.begin("confirm")
            self.see(ticket, *positions, skip=2)
            self.reject("DENIED", self.impact, ticket, confirm)
            self.reject("DENIED", self.see, ticket, 2)
        ticket = self.begin("confirm")
        self.see(ticket, 2)
        self.reject("DENIED", self.impact, ticket, confirm)
        ticket = self.begin("confirm")
        self.see(ticket, 3, 1, 2)
        self.assertEqual(self.impact(ticket, confirm).required, (confirm.span,))

    def test_adjust_uses_current_risk_and_both_released_ends(self):
        original = changes.Evidence(scans=(self.whole,), risks=(Risk(self.span(2, 3), "lines"),))
        n = self.seed(changes.Scan("control", digest(b"v1"), Level.NORMAL, original))
        self.seed(changes.Adopt(n))
        edit = self.seed(changes.Adjust(n, 0, self.span(1, 4)))
        self.start()
        change = changes.Adjust(n, 0, self.span(2, 3))
        ticket = self.begin("adjust")
        self.see(ticket, 1, 2)
        self.reject("DENIED", self.impact, ticket, change)
        ticket = self.begin("adjust")
        self.see(ticket, 1, 3)
        self.assertEqual(self.impact(ticket, change).required, (self.span(1, 2), self.span(3, 4)))
        self.assertFalse(self.impact(self.begin("undo"), changes.Undo(edit)).required)

    def test_court_needs_geometry_even_with_anchors(self):
        self.seed(changes.Adopt(self.seed(scan(self.video))))
        self.seed(changes.Confirm(self.whole))
        survey = changes.Survey(self.whole, (self.video.key_at(1),), "left",
                                "baseline-a", PLANE, digest(b"v1"))
        self.seed(survey)
        court, = self.rows(self.rev).courts
        self.start()
        ticket = self.begin("survey")
        self.see(ticket, 1)
        self.reject("DENIED", self.impact, ticket, survey)
        self.assertFalse(self.impact(self.begin("remove"), changes.Remove(court)).required)

    def test_link_checks_real_quality_tail_and_exact_digest(self):
        first = self.video.key_at(38)
        clip = dict(stream=self.video.stream, firstPts=str(first.pts), frames=3,
                    startTicks=str(first.pts - self.video.key_at(0).pts), stopTicks="205000")
        body = dict(fingerprint=self.fp, clip=clip, version=0, restore=0,
                    answers=legacy_check.ANSWERS, sample=token(), observed=True)
        self.rev, _ = self.db.quality_save(self.archive, self.rev, token(), body)
        quality = self.rev
        self.seed(changes.Adopt(self.seed(scan(self.video))))
        self.seed(changes.Confirm(self.span(38, 41)))
        _, row = legacy.resolve(self.video, self.archive, first, quality,
                                lambda key, query: self.db.quality_history(key, self.rev, query))
        self.start()
        change = changes.Link(first, quality, row, None)
        ticket = self.begin("link")
        self.see(ticket, 38, 39)
        self.reject("DENIED", self.impact, ticket, change)
        ticket = self.begin("link")
        self.see(ticket, 40, 39, 38)
        self.assertEqual(self.impact(ticket, change).required, (self.span(38, 41),))
        self.reject("INVALID", self.impact, ticket, changes.Link(first, quality, digest(b"wrong"), None))

    def test_stale_ticket_wrong_kind_or_scan_never_previewed(self):
        self.start()
        self.reject("DENIED", self.impact, self.begin("scan"), scan(self.video))
        self.reject("DENIED", self.impact, self.begin("edit"), changes.Undo(2))
        self.reject("INVALID", self.impact, self.begin("edit"), b"{}")
        old = self.begin("edit")
        self.begin("edit")
        self.reject("DENIED", self.impact, old, self.cut())

    def test_no_expiry_extension_after_success(self):
        change = changes.Adopt(self.seed(scan(self.video)))
        self.db.library_annotate(self.archive, self.rev, token(), label(self.fp))
        self.rev += 1
        self.start()
        ticket = self.begin("adopt")
        self.now += 119
        impact = self.impact(ticket, change)
        self.assertEqual((impact.revision, impact.head), (3, 2))
        self.now += 1
        self.reject("DENIED", self.impact, ticket, change)
        self.now -= 1
        self.reject("DENIED", self.impact, ticket, change)

    def test_wrong_connection_foreign_thread_and_reentry(self):
        change = changes.Adopt(self.seed(scan(self.video)))
        self.start()
        other = self.session()
        ticket = self.begin("adopt")
        self.reject("DENIED", other.camera_impact, ticket, change, running, progress)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(self.reject, "DENIED", self.impact, ticket, change).result(timeout=10)
        calls = []

        def progress_hook(*args):
            if not calls:
                calls.append(True)
                self.reject("BUSY", self.impact, ticket, change)
                self.reject("BUSY", self.begin, "adopt", other)

        self.assertFalse(self.impact(ticket, change, report=progress_hook).required)
        self.assertTrue(calls)

    def test_same_length_rewrite_after_observation(self):
        self.start()
        ticket = self.begin("edit")
        self.see(ticket, 2, 3)
        with self.source.open("r+b") as stream:
            first = stream.read(1)
            stream.seek(0)
            stream.write(bytes([first[0] ^ 1]))
        self.reject("CONFLICT", self.impact, ticket, self.cut())
        self.reject("DENIED", self.impact, ticket, self.cut())

    def test_archive_changed_since_begin(self):
        change = changes.Adopt(self.seed(scan(self.video)))
        self.s = self.session()
        ticket = self.begin("adopt")
        self.db.library_annotate(self.archive, self.rev, token(), label(self.fp))
        self.reject("STALE", self.impact, ticket, change)
        self.assertEqual(self.db.status()[0], self.rev+1)

    def protected(self, method, operation, *, owner=None):
        owner = self.db if owner is None else owner
        run = getattr(owner, method)
        events = []

        def watch(*args, **kwargs):
            result = run(*args, **kwargs)
            events.append("computed")
            return result

        def cancelled():
            if events == ["computed"]:
                with self.assertRaises(PermissionError):
                    self.source.open("r+b").close()
                events.append("protected")
            return False

        with patch.object(owner, method, watch):
            result = operation(cancelled)
        self.assertEqual(events, ["computed", "protected"])
        with self.source.open("r+b") as stream:
            self.assertTrue(stream.writable())
        return result

    def test_source_protected_until_impact_delivery(self):
        change = changes.Adopt(self.seed(scan(self.video)))
        self.start()
        ticket = self.begin("adopt")
        result = self.protected("camera_impact", lambda stop: self.impact(ticket, change, stop))
        self.assertEqual(result.kind, "adopt")

    def test_direct_archive_source_pinned_to_last_check(self):
        change = changes.Adopt(self.seed(scan(self.video)))
        self.start()
        ticket = self.db.camera_admit(self.archive, self.rev, self.fp, self.head, "adopt", running)
        result = self.protected("impact", lambda stop: self.db.camera_impact(
            ticket, change, stop, progress), owner=camera)
        self.assertEqual(result.kind, "adopt")

    def test_direct_archive_scan_pinned_to_last_check(self):
        self.start()
        ticket = self.db.camera_admit(self.archive, self.rev, self.fp, self.head, "scan", running)
        result = self.protected("scan", lambda stop: self.db.camera_scan(ticket, stop, progress),
                                owner=camera)
        self.assertIs(type(result), object)

    def test_direct_archive_observation_pinned_to_last_check(self):
        self.start()
        ticket = self.db.camera_admit(self.archive, self.rev, self.fp, self.head, "edit", running)
        result = self.protected("observe", lambda stop: self.db.camera_observe(
            ticket, (self.video.key_at(3),), lambda _: True, stop, progress), owner=camera)
        self.assertEqual(result, 1)

    def test_direct_archive_preparation_pinned_to_last_check(self):
        change = changes.Adopt(self.seed(scan(self.video)))
        self.start()
        ticket = self.db.camera_admit(self.archive, self.rev, self.fp, self.head, "adopt", running)
        result = self.protected("prepare", lambda stop: self.db.camera_prepare_admitted(
            ticket, token(), change, stop, progress), owner=camera)
        self.assertIs(type(result), bytes)

    def test_direct_archive_caller_cannot_release_the_internal_lease(self):
        change = changes.Adopt(self.seed(scan(self.video)))
        self.start()

        def admit():
            return self.db.camera_admit(self.archive, self.rev, self.fp, self.head, "adopt", running)

        with ExitStack() as foreign:
            self.reject("INVALID", self.db.camera_impact, admit(), change, running, progress, foreign)

        def compare(stop):
            with closing(camera.SourceLease()) as lease:
                def early_close():
                    lease.close()
                    return stop()

                return self.db.camera_impact(admit(), change, early_close, progress, lease)

        self.assertEqual(self.protected("impact", compare, owner=camera).kind, "adopt")

    def test_source_protected_until_candidate_delivery(self):
        self.start()
        ticket = self.begin("scan")
        result = self.protected("camera_scan", lambda stop: self.s.camera_scan(ticket, stop, progress))
        self.assertIs(type(result), object)

    def test_source_protected_until_observation_and_preparation_delivery(self):
        self.start()
        ticket = self.begin("edit")
        keys = tuple(self.video.key_at(i) for i in (2, 3))
        count = self.protected("camera_observe", lambda stop: self.s.camera_observe(
            ticket, keys, lambda _: True, stop, progress))
        self.assertEqual(count, 2)
        result = self.protected("camera_prepare_admitted", lambda stop: self.s.camera_prepare(
            ticket, token(), self.cut(), stop, progress))
        self.assertIs(type(result), bytes)

    def test_revoked_during_last_callback(self):
        change = changes.Adopt(self.seed(scan(self.video)))
        self.start()
        other = self.session()
        run = self.db.camera_impact
        for intervene in (self.s.camera_cancel, lambda: self.begin("adopt", other), self.db.close):
            ticket = self.begin("adopt")
            events = []

            def watch(*args, **kwargs):
                result = run(*args, **kwargs)
                events.append("computed")
                return result

            def cancelled():
                if events == ["computed"]:
                    events.append("revoked")
                    intervene()
                return False

            with patch.object(self.db, "camera_impact", watch):
                self.reject("DENIED", self.impact, ticket, change, cancelled)
            self.assertEqual(events, ["computed", "revoked"])
            self.reject("DENIED", self.impact, ticket, change)
            with self.source.open("r+b") as stream:
                self.assertTrue(stream.writable())
