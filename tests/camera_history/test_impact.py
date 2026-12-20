"""Compare prospective effects with independent journal replay and execution."""
from dataclasses import fields, is_dataclass, replace
from fractions import Fraction
from unittest.mock import patch

from test_journal import (ARCHIVE, VIDEO, Fixture, Journal, Level, Risk, claim, court, key, scan, span)
import test_links
from rl_camera.intervals import Cancelled, Span
from rl_camera_history.changes import Adjust, Adopt, Confirm, Edit, Remove, Undo
from rl_timeline.index import FrameKey


class Compare(Fixture):
    def compare(self, action, read=None):
        original = self.book.view, self.book.head, self.book.records(), self.operation
        with patch.object(Journal, "prepare", side_effect=AssertionError), \
                patch.object(Journal, "commit", side_effect=AssertionError), \
                patch.object(Journal, "_encode", side_effect=AssertionError):
            impact = self.book.impact(action, self.context, read_page=read)
        self.assertIs(self.book.view, original[0])
        self.assertEqual(original, (self.book.view, self.book.head, self.book.records(), self.operation))
        self.assertEqual((impact.revision, impact.head), (self.revision, self.book.head.revision))
        self.assertEqual(set(impact.unverified), {"score", "identity", "training", "retest"})
        self.safe(impact)

        other = Journal.replay(VIDEO, ARCHIVE, 90, original[2], original[1], read_page=read)
        raw = other.prepare("f"*32, action, self.context())
        other.commit(raw, self.context, read_page=read)
        index = 0
        for row in impact.bands:
            self.assertEqual((row.start, row.stop), row.span.bounds(VIDEO))
            self.assertEqual(row.start, index)
            self.assertEqual(row.last, key(row.stop-1))
            for actual, expected in ((row.before, original[0]), (row.after, other.view)):
                for i in range(row.start, row.stop):
                    part = expected.chart.at(key(i))
                    self.assertEqual((actual.start, actual.stop), (part.start, part.stop))
                    self.assertEqual(actual.blocked, part.blocked)
                    self.assertEqual(actual.cuts if i == row.start else (),
                                     part.cuts if i == part.start else ())
            index = row.stop
        self.assertEqual(index, len(VIDEO))
        for state, view in ((impact.before, original[0]), (impact.after, other.view)):
            self.assertEqual(state.pending, view.pending)
            self.assertEqual(state.adopted, view.adopted)
            self.assertEqual(state.stable, view.chart.evidence.stable)
            self.assertEqual(state.scanned_ticks, view.chart.scanned_ticks)
            self.assertEqual([c.extent for c in state.courts], [c.extent for c in view.courts])
            self.assertEqual([a.sample for a in state.links], [a.sample for a in view.links])
            self.assertEqual([(r.reason, r.current) for r in state.risks if r.current is not None],
                             [(r.reason, r.span) for r in view.chart.evidence.risks])
        return impact

    def safe(self, value):
        if type(value) in (str, int, bool, Fraction, type(None), FrameKey, Span):
            return
        if type(value) is tuple:
            for item in value:
                self.safe(item)
            return
        self.assertTrue(is_dataclass(value) and value.__dataclass_params__.frozen)
        self.assertEqual(type(value).__module__, "rl_camera_history.impact")
        for field in fields(value):
            self.assertNotIn(field.name, ("operation", "matrix", "seal", "binding", "row_digest"))
            self.safe(getattr(value, field.name))


class Cases(Compare):
    def test_cut_on_same_millisecond_changes_both_sides(self):
        self.ready()
        for i in (2, 3, 5):
            p = self.compare(Edit(claim(i, region=span(i, i+1))))
            self.assertEqual(p.required, (span(i-1, i+1),))
            self.assertEqual([b.span for b in p.bands if b.targeted], [span(i, i+1)])
            self.assertEqual(p.after.stable, ())
            self.assertEqual(p.after.courts, ())
            self.assertTrue(p.rebuilt)
            self.assertEqual(p.after.choices[-1].cut, key(i))
            self.assertEqual(sum(bool(b.after.cuts) for b in p.bands), 1)

    def test_merged_stability_loses_two_courts_and_retains_no_false_seam(self):
        self.send(Adopt(self.send(scan())))
        for a, b in ((0, 3), (3, 6)):
            self.send(Confirm(span(a, b)))
            self.send(court(a, b))
        p = self.compare(Confirm(span(2, 4)))
        self.assertFalse(p.rebuilt)
        self.assertEqual(len(p.before.courts), 2)
        self.assertEqual(p.after.courts, ())
        self.assertEqual([b.span for b in p.bands if not b.targeted], [span(0, 2), span(4, 6)])
        self.assertEqual(p.required, (span(2, 4),))
        self.assertTrue(all(not b.before.blocked and not b.after.blocked for b in p.bands))

    def test_reselect_then_remove_one_of_two_courts(self):
        self.send(Adopt(self.send(scan(claim(3, level=Level.NORMAL)))))
        for a, b in ((0, 3), (3, 6)):
            self.send(Confirm(span(a, b)))
            self.send(court(a, b))
        action = court(1, 3, "right")
        p = self.compare(action)
        self.assertEqual(p.before.courts[-1], p.after.courts[0])
        selected = p.after.courts[-1]
        self.assertIsNone(selected.revision)
        self.assertEqual((selected.target, selected.anchors, selected.corners, selected.net),
                         ("right", (key(1),), action.plane.corners, action.plane.net))
        self.assertEqual(p.required, (span(1, 2),))
        p = self.compare(Remove(self.book.view.courts[0].binding.court))
        self.assertEqual(p.after.courts, p.before.courts[1:])
        self.assertEqual(p.target, p.before.courts[0].revision)

    def test_overlap_and_release_then_undo(self):
        n = self.send(scan(risks=(Risk(span(), "lines"), Risk(span(1, 6), "lines"))))
        self.send(Adopt(n))
        change = Adjust(n, 0, span(2, 4))
        p = self.compare(change)
        self.assertEqual(p.required, (span(0, 2), span(4, 6)))
        self.assertEqual(p.after.risks[0].original, span())
        self.assertEqual(p.after.risks[1], p.before.risks[1])
        self.send(change)
        p = self.compare(Adjust(n, 0, None))
        self.assertEqual(p.required, (span(2, 4),))
        self.assertIsNone(p.after.risks[0].current)
        self.assertIn("lines", p.bands[-1].after.blocked)
        version = self.send(Adjust(n, 0, None))
        p = self.compare(Undo(version))
        self.assertEqual(p.target, version)
        self.assertEqual(p.after.risks[0].current, span(2, 4))
        self.assertEqual(p.required, ())
        self.assertRaises(ValueError, self.book.impact, Undo(version-1), self.context)

    def test_adopt_remaining_pending_manual_priority_and_conflict(self):
        first = self.send(scan(claim(2, level=Level.NORMAL)))
        second = self.send(scan(claim(3, level=Level.NORMAL)))
        last = self.send(scan(claim(4, level=Level.FINE), level=Level.FINE))
        self.send(Adopt(first))
        p = self.compare(Adopt(second))
        self.assertEqual(p.target, second)
        self.assertEqual(p.after.pending, (last,))
        self.assertTrue(all(x.status == "conflict" for x in p.after.choices))
        self.assertIn("conflict", p.bands[0].after.blocked)
        self.send(Adopt(second))
        p = self.compare(Adopt(last))
        self.assertEqual([x.status for x in p.after.choices], ["overridden"]*2+["effective"])
        self.send(Edit(claim(2)))
        p = self.compare(Adopt(last))
        self.assertEqual([x.source for x in p.after.choices if x.status == "effective"], [self.revision])
        self.assertEqual(p.after.choices[-1].level, "MANUAL")
        self.assertEqual(p.scans[-1].coverage, (span(),))

    def test_same_domain_correction_dismissal_and_undo(self):
        self.send(Adopt(self.send(scan(claim(3, level=Level.NORMAL)))))
        self.compare(Edit(claim(2)))
        self.send(Edit(claim(2)))
        p = self.compare(Edit(claim(None)))
        self.assertEqual(p.required, (span(),))
        n = self.send(Edit(claim(None)))
        self.send(Confirm(span()))
        self.send(court())
        p = self.compare(Undo(n))
        self.assertEqual(p.after.choices[-1].cut, key(2))
        self.assertFalse(p.after.courts)

    def test_rejections_including_undone_and_pending_domains(self):
        self.send(Undo(self.send(Edit(claim(2, region=span(2, 3))))))
        self.send(scan(claim(3, event="other", level=Level.NORMAL, region=span(3, 4))))
        for action in (scan(), Edit(claim(3)), Edit(claim(2, event="other")),
                       Edit(claim(3, region=span(2, 3))), Confirm(Span(key(2), key(2))),
                       Adopt(True), Adopt(123), Undo(1), Remove("a"*64)):
            self.assertRaises(ValueError, self.book.impact, action, self.context)

    def test_entire_request_size_and_wrong_source(self):
        self.ready()
        action = court(target="另一场地")
        n = len(self.request(action))
        for limit in (None, n, n+1):
            self.assertEqual(self.book.impact(action, self.context, limit=limit).kind, "survey")
        for limit in (n-1, True):
            self.assertRaises(ValueError, self.book.impact, action, self.context, limit=limit)
        wrong = replace(key(2), stream=0)
        self.assertRaises(ValueError, self.book.impact, replace(action, anchors=(wrong,)), self.context)
        self.assertRaises(ValueError, self.book.impact, Confirm(Span(wrong, None)), self.context)

    def test_pending_partial_scan_holes_and_disjoint_targets(self):
        ranges = span(0, 2), span(4, 6)
        n = self.send(scan(scans=ranges))
        p = self.compare(Adopt(n))
        self.assertEqual(p.after.scanned_ticks, 15000)
        self.assertEqual([b.span for b in p.bands if b.targeted], list(ranges))
        self.assertIn("unscanned", p.bands[1].after.blocked)
        self.assertEqual(p.end_pts, 15000)
        self.send(Adopt(n))
        self.assertRaises(ValueError, self.book.impact, Confirm(span()), self.context)

    def test_partial_last_frame_of_legacy_review_and_missing_second_page(self):
        import test_legacy as data
        from rl_camera_history.changes import Link
        from rl_camera_history.journal import Access
        from rl_camera_history.legacy import resolve
        video, archive = data._VIDEO, data._ARCHIVE
        helper = data.LegacyTests()
        helper.setUp()
        sample, digest = resolve(video, archive, data._FIRST, 2, helper.read)
        book = Journal(video, archive, 90)

        def current():
            return Access(archive, 63+len(book.records()), book.head, video, 90, True)

        whole = Span.frames(video, 0, len(video))
        for i, choice in enumerate((scan(scans=(whole,)), Adopt(64), Confirm(whole))):
            book.commit(book.prepare(f"{i+1:032x}", choice, current()), current)
        action = Link(data._FIRST, 2, digest, None)
        helper.requests.clear()
        p = book.impact(action, current, read_page=helper.read)
        self.assertEqual([q["offset"] for q in helper.requests], [0, 20])
        self.assertEqual(p.required, (sample,))
        self.assertEqual(sample.bounds(video), (1, 5))
        self.assertEqual(p.after.links[0].end_pts, 599821)
        self.assertEqual(p.after.links[0].sample.stop.pts, 610000)
        self.assertRaises(ValueError, book.impact, action, current,
                          read_page=lambda a, q: {} if q["offset"] else helper.read(a, q))
        self.assertRaises(ValueError, book.impact, replace(action, row_digest="0"*64),
                          current, read_page=helper.read)
        self.assertFalse(book.view.links)

    def test_cancel_at_final_authority_check(self):
        self.ready()
        initial = self.book.view, self.book.head, self.book.records()
        for response, error in ((True, Cancelled), (0, ValueError), (None, ValueError),
                                (RuntimeError("stopped"), RuntimeError)):
            with self.subTest(response=response):
                checks = []

                def live():
                    checks.append(True)
                    return self.context()

                def cancelled():
                    if len(checks) < 2:
                        return False
                    if isinstance(response, Exception):
                        raise response
                    return response

                self.assertRaises(error, self.book.impact, Edit(claim(2)), live, cancelled=cancelled)
                self.assertEqual((self.book.view, self.book.head, self.book.records()), initial)
        self.compare(Edit(claim(2)))

    def test_cancellation_stale_and_reentrancy(self):
        self.ready()
        action = Edit(claim(2))
        raw = self.request(action)
        context = self.context()
        for wrong in (replace(context, writable=False), replace(context, archive="b"*32),
                      replace(context, revision=context.revision+1), replace(context, rotation=0),
                      replace(context, head=replace(context.head, seal="0"*64))):
            calls = iter((context, wrong))
            self.assertRaises(ValueError, self.book.impact, action, lambda: next(calls, wrong))
        for value, error in ((0, ValueError), (True, Cancelled), (None, ValueError)):
            self.assertRaises(error, self.book.impact, action, self.context, cancelled=lambda: value)
        for hook in (lambda: self.book.commit(raw, self.context),
                     lambda: self.book.impact(action, self.context)):
            self.assertRaises(ValueError, self.book.impact, action, self.context, cancelled=hook)
        self.assertIsNone(self.book.find(raw))
        self.assertEqual(self.book.head, context.head)
        self.compare(action)


class Associations(Compare):
    def setUp(self):
        super().setUp()
        self.helper = test_links.Links()
        self.helper.setUp()
        self.read, self.link = self.helper.read, self.helper.link
        self.before, self.history = self.helper.before, self.helper.history

    def save(self, action):
        self.book.commit(self.request(action), self.context, read_page=self.read)
        self.revision += 1

    def test_original_and_later_association_remain_distinguishable(self):
        binding = self.ready()
        action = self.link(3, 5, binding)
        p = self.compare(action, self.read)
        self.assertEqual(p.required, (span(3, 6),))
        added = p.after.links[0]
        self.assertEqual((added.version, added.sample, added.original_court), (5, span(3, 6), None))
        self.assertIsNone(added.added)
        self.assertTrue(added.matches)
        self.save(action)
        p = self.compare(Remove(binding.court), self.read)
        self.assertTrue(p.before.links[0].matches)
        self.assertFalse(p.after.links[0].matches)
        self.assertEqual(p.after.links[0].added, self.revision)
        self.assertEqual(p.before.links[0].court, p.after.links[0].court)
        self.assertEqual(self.before, self.read(ARCHIVE, self.history))
        self.assertRaises(ValueError, self.book.impact, action, self.context, read_page=self.read)
        self.assertRaises(ValueError, self.book.impact, self.link(0, 2, None), self.context,
                          read_page=lambda *_: {})
