"""Bounded display rows for real read-only camera comparisons."""
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("src/core", "components", "tests/camera_history")]
import rl_wire
from test_journal import (ARCHIVE, Fixture, Journal, Level, Opinion, Risk, Span, VIDEO,
                          claim, court, key, scan, span, timeline)
from rl_camera_history.changes import Adjust, Adopt, Confirm, Edit
from rl_camera_history.journal import Access


def query(view="bands", side=None, parent=None, offset=0, limit=20):
    return dict(view=view, side=side, parent=parent, offset=offset, limit=limit)


def many(count, start):
    video = timeline(range(start, start+count+1), last=1)
    book = Journal(video, ARCHIVE, 0)

    def current():
        return Access(ARCHIVE, 1+len(book.records()), book.head, video, 0, True)

    opinions = tuple(Opinion(f"c{i}", Span.frames(video, i, i+1), Level.NORMAL, video.key_at(i), "cut")
                     for i in range(1, count+1))
    raw = book.prepare("1"*32, scan(*opinions, scans=(Span.frames(video, 0, len(video)),)), current())
    assert len(raw) < 1048576
    book.commit(raw, current)
    return book.impact(Adopt(2), current)


class Projection(Fixture):
    def project(self, impact, body, check=lambda: False):
        from rl_camera_impact_page import Index
        if getattr(self, "_preview", None) is not impact:
            self.index = Index(impact, check)
            self._preview = impact
        return self.index.page(impact, body, check)

    def encoded(self, event, body):
        result = self.project(event, body)
        out = BytesIO()
        rl_wire.send(out, result)
        data = out.getvalue()
        self.assertLessEqual(len(data), rl_wire.RESPONSE_LIMIT+1)
        self.assertEqual(rl_wire.decode(data), result)
        for k, value in body.items():
            self.assertEqual(result[k], value)
        return result

    def collect(self, event, total, view, side=None, parent=None, limit=20):
        rows = []
        memo = None
        for offset in range(0, max(1, total), limit):
            body = query(view, side, parent, offset, limit)
            result = self.encoded(event, body)
            self.assertEqual(result["total"], total)
            self.assertEqual(len(result["rows"]), min(limit, total-offset))
            if memo is None:
                memo = result["summary"]
            self.assertEqual(result["summary"], memo)
            rows.extend(result["rows"])
        self.assertEqual([r["position"] for r in rows], list(range(total)))
        return rows

    def test_large_claims_keep_full_precision_and_origin(self):
        start = 2**53+11
        for count, limit in ((1024, 1), (1024, 7), (4096, 20)):
            result = many(count, start)
            rows = self.collect(result, count+1, "bands", limit=limit)
            opinions = self.collect(result, count, "choices", "after", limit=limit)
            self.assertEqual(self.collect(result, 0, "choices", "before"), [])
            self.assertEqual(rows[-1]["last"], str(start+count))
            self.assertIsNone(rows[-1]["span"]["stop"])
            for i, row in enumerate(opinions, 1):
                self.assertEqual((row["cut"], row["event"], row["source"], row["level"]),
                                 (str(start+i), i, 2, "NORMAL"))
                self.assertEqual(rows[i]["after"]["cuts"], ["cut"])
                self.assertEqual(rows[i]["before"]["cuts"], [])
            self.assertEqual(self.collect(result, 1, "pending", "before")[0]["revision"], 2)
            self.assertEqual(self.collect(result, 1, "adopted", "after")[0]["revision"], 2)

    def test_nested_coverage_and_selected_court(self):
        coverage = tuple(span(i, i+1) for i in range(6))
        self.send(Adopt(self.send(scan(scans=coverage))))
        self.send(Confirm(span()))
        self.send(court())
        action = replace(court(target="一号场"), anchors=tuple(key(i) for i in (2, 3, 4, 5)))
        result = self.book.impact(action, self.context)
        shots = self.collect(result, 1, "scans")
        self.assertEqual(shots[0]["coverage"], 6)
        ranges = self.collect(result, 6, "coverage", parent=0, limit=2)
        self.assertEqual([r["span"]["first"] for r in ranges], [str(key(i).pts) for i in range(6)])
        self.assertEqual(self.collect(result, 1, "anchors", "before", 0)[0]["pts"], "-6000")
        anchors = self.collect(result, 4, "anchors", "after", 0, 3)
        self.assertEqual([r["pts"] for r in anchors], ["0", "1", "6000", "12000"])
        court_row = self.collect(result, 1, "courts", "after")[0]
        self.assertEqual(court_row["anchors"], 4)
        self.assertEqual(court_row["target"], 2)
        self.assertNotIn("一号场", str(court_row))
        self.assertIsNone(court_row["revision"])
        self.assertEqual(court_row["net"], [["0/1", "1/2"], ["1/1", "1/2"]])
        self.assertNotIn("matrix", str(court_row))
        self.assertEqual(len(self.collect(result, 4, "required", limit=1)), 4)
        self.assertEqual(self.collect(result, 1, "stable", "after")[0]["span"]["first"], "-6000")
        self.assertEqual(self.collect(result, 0, "links", "before"), [])

    def test_risk_projection_and_unchanged_source(self):
        version = self.send(scan(risks=(Risk(span(1, 5), "motion"), Risk(span(1, 6), "motion"))))
        self.send(Adopt(version))
        result = self.book.impact(Adjust(version, 0, None), self.context)
        one = self.collect(result, 2, "risks", "before")
        two = self.collect(result, 2, "risks", "after")
        self.assertEqual(one[1], two[1])
        self.assertEqual(one[0]["current"], two[0]["original"])
        self.assertIsNone(two[0]["current"])
        self.assertEqual(two[0]["scan"], version)
        self.assertEqual(two[0]["index"], 0)
        self.assertEqual(two[0]["reason"], "motion")
        page = self.encoded(result, query())
        summary = page["summary"]
        self.assertEqual((summary["archive"], summary["revision"], summary["head"]),
                         (ARCHIVE, self.revision, self.book.head.revision))
        self.assertEqual(summary["fingerprint"], VIDEO.fingerprint)
        self.assertEqual(summary["unverified"], list(result.unverified))
        self.assertTrue(summary["rebuilt"])
        self.assertEqual(summary["riskIndex"], 0)
        self.assertEqual(summary["kind"], "adjust")
        summary["unverified"].clear()
        page["rows"].clear()
        restored = self.encoded(result, query())
        self.assertEqual(restored["summary"]["unverified"], list(result.unverified))
        self.assertEqual(len(restored["rows"]), len(result.bands))

    def test_invalid_cursor_and_cancellation(self):
        result = self.book.impact(Edit(claim(3)), self.context)
        for bad in (None, [], {}, dict(query(), operation="x"), query("events"),
                    query("bands", "before"), query("choices"), query("coverage", parent=True),
                    query("anchors", "after", 2), query("links", "before", 0),
                    query("scans", offset=20), query(offset=1), query(limit=True),
                    query(limit=0), query(limit=21), query(offset=-20), query(offset=1.0),
                    query(offset=False), query(side=[]), query(["stable"])):
            with self.subTest(body=bad):
                self.assertRaises(ValueError, self.project, result, bad)
        self.assertRaises(ValueError, self.project, self.book.view, query())
        for state in (True, 0, None):
            with self.subTest(cancel=state):
                self.assertRaises(ValueError, self.project, result, query(), lambda: state)

    def test_reference_restored_scope_and_display_ids(self):
        import test_links
        source = test_links.Links()
        source.setUp()
        binding = self.ready()
        link = source.link(3, 5, binding)
        impact = self.book.impact(link, self.context, read_page=source.read)
        rows = self.collect(impact, 1, "links", "after")
        self.assertEqual(rows, [dict(position=0, version=5, sample=dict(first="1", stop=None), end="15000",
                                     originalCamera=None, originalCourt=None, added=None, camera=14,
                                     court=16, matches=True)])
        self.book.commit(self.request(link), self.context, read_page=source.read)
        self.revision += 1
        p = self.book.impact(Edit(claim(2)), self.context)
        lost = self.collect(p, 1, "links", "after")[0]
        self.assertFalse(lost["matches"])
        self.assertEqual(lost["added"], self.revision)
        self.assertEqual(lost["court"], 16)
        self.assertEqual(lost["camera"], 14)

    def test_replacing_or_copying_a_preview_invalidates_its_index(self):
        from rl_camera_impact_page import Index
        result = self.book.impact(Edit(claim(3)), self.context)
        index = Index(result, lambda: False)
        for other in (replace(result), self.book.impact(Edit(claim(2)), self.context)):
            self.assertRaises(ValueError, index.page, other, query(), lambda: False)
        body = query()
        original = index.page(result, body, lambda: False)

        def mutate():
            body.update(view="scans", side="after")
            return False

        self.assertEqual(index.page(result, body, mutate), original)
        calls = []

        def stop_on_last():
            calls.append(1)
            return len(calls) == len(result.bands)+2

        self.assertRaises(ValueError, index.page, result, query(), stop_on_last)
        self.assertEqual(len(calls), len(result.bands)+2)

    def test_equal_events_share_display_number_across_sides_and_aliases_do_not_leak(self):
        event = "本机球馆-甲"
        original = replace(scan(claim(2, event=event, level=Level.NORMAL),
                                claim(2, event="同一帧另一事件", level=Level.NORMAL)),
                           engine="private-engine")
        self.send(Adopt(self.send(original)))
        result = self.book.impact(Edit(claim(3, event=event)), self.context)
        summary = self.encoded(result, query())["summary"]
        self.assertEqual(summary["target"], 1)
        old = self.collect(result, 2, "choices", "before")
        new = self.collect(result, 3, "choices", "after")
        self.assertEqual([item["event"] for item in old], [1, 2])
        self.assertEqual([item["event"] for item in new], [1, 2, 1])
        self.assertEqual([item["status"] for item in new], ["overridden", "effective", "effective"])
        scans = self.collect(result, 1, "scans")
        for hidden in (event, "同一帧另一事件", original.engine, original.parameters, self.book.head.seal):
            self.assertNotIn(hidden, str((summary, old, new, scans)))

    def test_ordered_fragments_include_all_parent_anchors_and_coverage(self):
        # More than one maximum-size page of coverage and anchors.
        video = timeline(range(-40, 41))
        book = Journal(video, ARCHIVE, 90)

        def current():
            return Access(ARCHIVE, len(book.records())+1, book.head, video, 90, True)

        points = tuple(video.key_at(i) for i in range(len(video)))
        spans = tuple(Span.frames(video, i, i+1) for i in range(len(video)))
        whole = Span.frames(video, 0, len(video))
        for i, action in enumerate((scan(scans=spans), Adopt(2), Confirm(whole))):
            book.commit(book.prepare(f"{i+1:032x}", action, current()), current)
        action = replace(court(), extent=whole, anchors=points)
        result = book.impact(action, current)
        anchors = self.collect(result, 81, "anchors", "after", 0, limit=20)
        coverage = self.collect(result, 81, "coverage", parent=0, limit=20)
        self.assertEqual([x["pts"] for x in anchors], [str(i) for i in range(-40, 41)])
        self.assertEqual([x["span"]["first"] for x in coverage], [str(i) for i in range(-40, 41)])
        self.assertIsNone(coverage[-1]["span"]["stop"])
        last = query("anchors", "after", 0, 80, 20)
        self.assertEqual(self.encoded(result, last)["rows"], anchors[80:])
        for wrong in (query("coverage", parent=1), query("anchors", "before", 0),
                      query("anchors", "after", 0, 100, 20), query("anchors", "after", True),
                      query("coverage", "before", 0)):
            self.assertRaises(ValueError, self.project, result, wrong)

    def test_oversize_exact_court_rows_can_be_repaged_without_rounding(self):
        from fractions import Fraction as F
        from rl_camera.plane import Plane
        from rl_camera_history.changes import Remove
        scale = 10**2300
        start = F(2*scale+1, 9*scale+1)
        end = start+F(1, 2)
        center = start+F(1, 4)
        plane = Plane(((start, start), (end, start), (end, end), (start, end)),
                      ((F(2), F(0), -2*start), (F(0), F(2), -2*start), (F(0), F(0), F(1))),
                      ((start, center), (end, center)),
                      (((center, center), (F(1, 2), F(1, 2))),), F(0))
        video = timeline(range(20))
        book = Journal(video, ARCHIVE, 90)

        def current():
            return Access(ARCHIVE, len(book.records())+1, book.head, video, 90, True)

        def apply(action):
            raw = book.prepare(f"{current().revision:032x}", action, current())
            self.assertLess(len(raw), 1048576)
            book.commit(raw, current)

        apply(scan(scans=(Span.frames(video, 0, 20),)))
        apply(Adopt(2))
        for i in range(20):
            segment = Span.frames(video, i, i+1)
            apply(Confirm(segment))
            apply(replace(court(), plane=plane, extent=segment, anchors=(video.key_at(i),)))
        result = book.impact(Remove(book.view.courts[-1].binding.court), current)
        self.assertRaisesRegex(ValueError, "impact page size", self.project, result, query("courts", "before"))
        rows = self.collect(result, 20, "courts", "before", limit=7)
        self.assertTrue(all(F(r["corners"][0][0]) == start for r in rows))

    def test_review_end_inside_its_last_frame(self):
        import test_legacy as old
        from rl_camera_history.changes import Link
        from rl_camera_history.legacy import resolve
        helper = old.LegacyTests()
        helper.setUp()
        video = old._VIDEO
        sample, digest = resolve(video, old._ARCHIVE, old._FIRST, 2, helper.read)
        book = Journal(video, old._ARCHIVE, 0)

        def status():
            return Access(old._ARCHIVE, 63+len(book.records()), book.head, video, 0, True)

        whole = Span.frames(video, 0, len(video))
        for i, action in enumerate((scan(scans=(whole,)), Adopt(64), Confirm(whole))):
            book.commit(book.prepare(f"{i+1:032x}", action, status()), status)
        result = book.impact(Link(old._FIRST, 2, digest, None), status, read_page=helper.read)
        item, = self.collect(result, 1, "links", "after")
        self.assertEqual(item["sample"], dict(first=str(sample.start.pts), stop="610000"))
        self.assertEqual(item["end"], "599821")
        self.assertEqual(self.collect(result, 1, "required")[0]["span"], item["sample"])
        self.assertIsNone(item["court"])
        self.assertIsNone(item["originalCamera"])
