"""TEST-227A. Only actual deliveries for this owner may support a manual action."""
from contextlib import closing

from test_transactions import (
    Case, Evidence, Level, Opinion, PLANE, Span, changes, digest, legacy, legacy_check,
    progress, running, scan, token,
)
from rl_camera.intervals import Risk
from rl_imports import ImportSession


class Coverage(Case):
    def setUp(self):
        super().setUp()
        self.create()
        self.rev = 1
        self.head = 0

    def span(self, start, stop):
        return Span.frames(self.video, start, stop)

    def raw(self, op, change):
        return self.db.camera_prepare(self.archive, self.rev, op, self.fp, change, running, progress)

    def seed(self, change):
        # Existing storage path, strictly before opening the observed session.
        op = token()
        rev, _ = self.save(op, self.raw(op, change), self.rev)
        self.assertEqual(rev, self.rev + 1)
        self.rev = self.head = rev
        return rev

    def adopted(self, *, risks=(), opinions=()):
        evidence = Evidence(scans=(self.span(0, len(self.video)),), risks=risks, opinions=opinions)
        number = self.seed(changes.Scan("control", digest(b"v1"), Level.NORMAL, evidence))
        self.seed(changes.Adopt(number))
        return number

    def start(self):
        self.db.close()
        before = legacy_check.snapshot(self.work)
        self.addCleanup(lambda: self.assertTrue(legacy_check.snapshot(self.work) == before,
                                                "unexpected archive or source change"))
        self.assertEqual(self.reopen(), self.rev)
        self.s = self.enterContext(closing(ImportSession(self.db)))

    def begin(self, kind):
        return self.s.camera_begin(self.archive, self.rev, self.fp, self.head, kind, running)

    def observe(self, ticket, indices, *, prefetch=()):
        seen = []

        def deliver(picture):
            i = self.video.ordinal(picture.key)
            seen.append(i)
            return i not in prefetch

        keys = tuple(self.video.key_at(i) for i in indices)
        count = self.s.camera_observe(ticket, keys, deliver, running, progress)
        self.assertEqual(seen, list(indices))
        self.assertEqual(count, sum(i not in prefetch for i in indices))

    def accept(self, ticket, change):
        op = token()
        expected = self.raw(op, change)
        result = self.s.camera_prepare(ticket, op, change, running, progress)
        self.assertTrue(result == expected, "request differs from the canonical event")
        self.reject("DENIED", self.s.camera_prepare, ticket, op, change, running, progress)

    def refuse(self, ticket, change, code="DENIED"):
        op = token()
        self.reject(code, self.s.camera_prepare, ticket, op, change, running, progress)
        self.reject("DENIED", self.s.camera_prepare, ticket, op, change, running, progress)

    def cut(self):
        return changes.Edit(Opinion("manual", self.span(3, 4), Level.MANUAL,
                                    self.video.key_at(3), "cut"))

    def test_cut_without_delivery(self):
        self.start()
        self.refuse(self.begin("edit"), self.cut())

    def test_single_frame_cut_requires_previous_frame_on_same_ticket(self):
        self.start()
        first = self.begin("edit")
        self.observe(first, [2])
        other = self.begin("edit")
        self.observe(other, [3])
        self.refuse(other, self.cut())
        ticket = self.begin("edit")
        self.observe(ticket, [3, 2])
        self.accept(ticket, self.cut())

    def test_dismiss_uses_entire_original_opinion_scope(self):
        scope = self.span(1, 4)
        self.adopted(opinions=(Opinion("prior", scope, Level.NORMAL, self.video.key_at(3), "cut"),))
        change = changes.Edit(Opinion("prior", scope, Level.MANUAL, None, "dismiss"))
        self.start()
        partial = self.begin("edit")
        self.observe(partial, [2, 3])
        self.refuse(partial, change)
        ticket = self.begin("edit")
        self.observe(ticket, [3, 1, 2])
        self.accept(ticket, change)

    def test_stable_span_keeps_holes_and_excludes_prefetch(self):
        self.adopted()
        change = changes.Confirm(self.span(1, 4))
        self.start()
        with_hole = self.begin("confirm")
        self.observe(with_hole, [1, 3, 1])
        self.refuse(with_hole, change)
        prefetched = self.begin("confirm")
        self.observe(prefetched, [1, 2, 3], prefetch=(2,))
        self.refuse(prefetched, change)
        ticket = self.begin("confirm")
        self.observe(ticket, [3, 1, 1])
        self.observe(ticket, [2])
        self.accept(ticket, change)

    def test_shrinking_risk_checks_both_released_ends(self):
        original = self.adopted(risks=(Risk(self.span(2, 5), "motion"),))
        shrink = changes.Adjust(original, 0, self.span(3, 4))
        self.start()
        partial = self.begin("adjust")
        self.observe(partial, [2, 3])
        self.refuse(partial, shrink)
        ticket = self.begin("adjust")
        self.observe(ticket, [4, 2])
        self.accept(ticket, shrink)

    def test_dismiss_current_adjustment_instead_of_raw_risk(self):
        original = self.adopted(risks=(Risk(self.span(2, 3), "lines"),))
        self.seed(changes.Adjust(original, 0, self.span(1, 4)))
        dismiss = changes.Adjust(original, 0, None)
        self.start()
        partial = self.begin("adjust")
        self.observe(partial, [2])
        self.refuse(partial, dismiss)
        ticket = self.begin("adjust")
        self.observe(ticket, [3, 2, 1])
        self.accept(ticket, dismiss)

    def test_expanding_a_risk_does_not_assert_stability(self):
        original = self.adopted(risks=(Risk(self.span(2, 3), "motion"),))
        self.start()
        self.accept(self.begin("adjust"), changes.Adjust(original, 0, self.span(1, 4)))

    def survey(self):
        self.adopted()
        extent = self.span(0, len(self.video))
        self.seed(changes.Confirm(extent))
        return changes.Survey(extent, (self.video.key_at(1),), "left",
                              "baseline-a", PLANE, digest(b"v1"))

    def test_unknown_pixel_aspect_even_with_verified_anchor(self):
        survey = self.survey()
        self.start()
        ticket = self.begin("survey")
        self.observe(ticket, [1])
        self.refuse(ticket, survey)

    def test_link_covers_the_exact_tail_of_the_registered_clip(self):
        first = self.video.key_at(38)
        clip = dict(stream=self.video.stream, firstPts=str(first.pts), frames=3,
                    startTicks=str(first.pts - self.video.key_at(0).pts), stopTicks="205000")
        body = dict(fingerprint=self.fp, clip=clip, version=0, restore=0,
                    answers=legacy_check.ANSWERS, sample=token(), observed=True)
        quality, _ = self.db.quality_save(self.archive, self.rev, token(), body)
        self.rev = quality
        self.adopted()
        self.seed(changes.Confirm(self.span(38, 41)))
        sample, row = legacy.resolve(self.video, self.archive, first, quality,
                                     lambda key, query: self.db.quality_history(key, self.rev, query))
        self.assertEqual(sample.bounds(self.video), (38, 41))
        change = changes.Link(first, quality, row, None)
        self.start()
        partial = self.begin("link")
        self.observe(partial, [38, 39])
        self.refuse(partial, change)
        ticket = self.begin("link")
        self.observe(ticket, [40, 38, 39])
        self.accept(ticket, change)

    def test_adopt_must_target_pending_scan(self):
        old = self.adopted()
        pending = self.seed(scan(self.video))
        self.start()
        self.refuse(self.begin("adopt"), changes.Adopt(old), "INVALID")
        self.accept(self.begin("adopt"), changes.Adopt(pending))

    def test_undo_must_target_last_edit(self):
        self.adopted()
        earlier = self.seed(self.cut())
        latest = self.seed(changes.Edit(Opinion("another", self.span(4, 5), Level.MANUAL,
                                                self.video.key_at(4), "cut")))
        self.start()
        self.refuse(self.begin("undo"), changes.Undo(earlier), "INVALID")
        self.accept(self.begin("undo"), changes.Undo(latest))

    def test_remove_must_target_active_court(self):
        self.seed(self.survey())
        court, = self.rows(self.rev).courts
        self.start()
        self.refuse(self.begin("remove"), changes.Remove(digest(b"inactive")), "INVALID")
        self.accept(self.begin("remove"), changes.Remove(court))
