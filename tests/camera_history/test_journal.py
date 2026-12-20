"""d11c. Regression across manual edits, camera changes and archive replay."""
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"components"))
from rl_timeline.index import Timeline
from rl_camera.intervals import Evidence, Level, Opinion, Risk, Span
from rl_camera.plane import Plane
from rl_camera_history.changes import Scan, Adopt, Edit, Undo, Confirm, Survey, Remove
from rl_camera_history.journal import Access, Journal


def timeline(pts=(-6000, -3000, 0, 1, 6000, 12000), last=3000, anchor=0):
    return Timeline("ab"*32, 1, F(1, 60000),
                    [(x, i in (0, anchor), last) for i, x in enumerate(pts)])


VIDEO = timeline()
key = VIDEO.key_at
ARCHIVE = "a"*32
PARAMS = "b"*64
ZERO, HALF, ONE = F(0), F(1, 2), F(1)
PT = F(1, 3), F(1, 4)
PLANE = Plane(((ZERO, ZERO), (ONE, ZERO), (ONE, ONE), (ZERO, ONE)),
              ((ONE, ZERO, ZERO), (ZERO, ONE, ZERO), (ZERO, ZERO, ONE)),
              ((ZERO, HALF), (ONE, HALF)), ((PT, PT),), ZERO)


def span(a=0, b=6):
    return Span.frames(VIDEO, a, b)


def claim(i, event="main", level=Level.MANUAL, reason="cut", region=span()):
    return Opinion(event, region, level, None if i is None else key(i), "dismiss" if i is None else reason)


def scan(*opinions, level=Level.NORMAL, scans=(span(),), risks=()):
    return Scan("rgb-check-1", PARAMS, level, Evidence(scans, (), risks, opinions))


def court(a=0, b=6, target="left"):
    return Survey(span(a, b), (key(a),), target, "baseline-a", PLANE, PARAMS)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.book = Journal(VIDEO, ARCHIVE, 90)
        self.revision = 12
        self.operation = 0

    def context(self, **kw):
        return replace(Access(ARCHIVE, self.revision, self.book.head, VIDEO, 90, True), **kw)

    def request(self, action):
        self.operation += 1
        return self.book.prepare(f"{self.operation:032x}", action, self.context())

    def send(self, action):
        receipt = self.book.commit(self.request(action), self.context)
        self.revision += 1
        self.assertEqual(receipt.revision, self.revision)
        return self.revision

    def bad(self, action):
        before = self.book.view, self.book.records()
        with self.assertRaises(ValueError):
            self.send(action)
        self.assertEqual(before, (self.book.view, self.book.records()))

    def ready(self):
        self.send(Adopt(self.send(scan())))
        self.send(Confirm(span()))
        self.send(court())
        return self.book.view.courts[0].binding

    def project(self, binding, i=0, access=None):
        return self.book.project(access or self.context(), binding, key(i), "landing", PT)


class Manual(Fixture):
    def test_pending_never_replaces_adopted_decisions(self):
        first = self.ready()
        self.assertEqual(self.project(first), PT)
        old = self.book.view
        n = self.send(scan(claim(3, level=Level.NORMAL)))
        self.assertEqual(self.book.view.camera, old.camera)
        self.assertEqual(self.book.view.chart, old.chart)
        self.assertEqual(self.book.view.courts, old.courts)
        self.assertIsNone(self.project(first))
        self.bad(court())
        preview = self.book.preview(n)
        self.assertEqual(preview.chart.at(key(3)).cuts, ("cut",))
        self.assertEqual(len(self.book.view.chart.sections), 1)
        self.send(Adopt(n))
        self.assertEqual(self.book.view.chart, preview.chart)
        self.assertIsNone(self.project(first))
        self.bad(Adopt(n))
        self.bad(Adopt(True))
        self.bad(Confirm(span()))
        self.send(Confirm(span(0, 3)))
        self.send(court(0, 3))
        new = self.book.view.courts[0].binding
        self.assertEqual(self.project(new, 2), PT)
        self.assertIsNone(self.project(new, 3))
        self.assertTrue(self.book.refusals(self.context(), new, span(2, 4)))
        self.assertIsNone(self.project(first))

    def test_undo_never_reactivates_former_calibration(self):
        old = self.ready()
        a = self.send(Edit(claim(3)))
        b = self.send(Edit(claim(2)))
        self.assertEqual(VIDEO.display_ms(key(3)), VIDEO.display_ms(key(2)))
        self.assertEqual(self.book.view.chart.at(key(2)).cuts, ("cut",))
        self.bad(Undo(a))
        self.send(Undo(b))
        self.assertEqual(self.book.view.chart.at(key(3)).cuts, ("cut",))
        self.send(Undo(a))
        self.assertEqual(len(self.book.view.chart.sections), 1)
        self.assertEqual(self.book.view.courts, ())
        self.assertIsNone(self.project(old))
        self.send(Confirm(span()))
        self.send(court())
        self.assertIsNone(self.project(old))
        self.assertEqual(self.project(self.book.view.courts[0].binding), PT)
        self.assertEqual(len(self.book.records()), 10)

    def test_simultaneous_reasons_and_dismissal(self):
        self.send(Adopt(self.send(scan(claim(3, level=Level.NORMAL)))))
        self.send(Edit(claim(3, "net", reason="lines")))
        self.assertEqual(self.book.view.chart.at(key(3)).cuts, ("cut", "lines"))
        revision = self.send(Edit(claim(None, "main")))
        self.assertEqual(self.book.view.chart.at(key(3)).cuts, ("lines",))
        self.bad(Edit(claim(None, "missing")))
        self.bad(Edit(claim(2, region=span(1, 5))))
        self.bad(Edit(claim(2, level=Level.NORMAL)))
        self.send(Undo(revision))
        self.assertEqual(self.book.view.chart.at(key(3)).cuts, ("cut", "lines"))

    def test_fine_supersedes_normal_manual_supersedes_conflict(self):
        for i, level in [(2, Level.NORMAL), (4, Level.FINE), (3, Level.FINE)]:
            self.send(Adopt(self.send(scan(claim(i, level=level), level=level))))
            if i == 4:
                self.assertEqual(self.book.view.chart.at(key(4)).cuts, ("cut",))
        self.assertIn("conflict", self.book.view.chart.at(key(0)).blocked)
        self.bad(Confirm(span()))
        edit = self.send(Edit(claim(3)))
        self.send(Adopt(self.send(scan(claim(5, level=Level.FINE), level=Level.FINE))))
        self.assertEqual(self.book.view.chart.at(key(3)).cuts, ("cut",))
        self.send(Undo(edit))
        self.assertIn("conflict", self.book.view.chart.at(key(3)).blocked)
        self.assertEqual(len(self.book.view.adopted), 4)

    def test_no_self_granted_stability_or_outside_scans(self):
        self.bad(scan(level=Level.MANUAL))
        self.bad(scan(claim(3)))
        self.bad(scan(scans=()))
        self.bad(replace(scan(), evidence=Evidence((span(),), (span(),))))
        self.bad(scan(scans=(span(0, 3),), risks=(Risk(span(2, 4), "motion"),)))
        self.bad(scan(claim(3, level=Level.NORMAL), scans=(span(0, 3),)))
        self.bad(Confirm(span()))
        self.send(Adopt(self.send(scan(scans=(span(0, 5),), risks=(Risk(span(3, 4), "occlusion"),)))))
        self.bad(Confirm(span(2, 5)))
        self.bad(Confirm(span(4, 6)))
        self.send(Confirm(span(0, 3)))
        self.bad(court(0, 4))
        self.bad(replace(court(0, 3), anchors=(key(1), key(3))))
        self.bad(replace(court(0, 3), anchors=()))
        self.bad(replace(court(0, 3), plane=replace(PLANE, tolerance=F(1, 4))))

    def test_other_sections_remain_independent(self):
        self.send(Adopt(self.send(scan())))
        self.send(Edit(claim(3)))
        for a, b in ((0, 3), (3, 6)):
            self.send(Confirm(span(a, b)))
        self.send(court(0, 3))
        self.send(court(3, 6))
        first, second = (c.binding for c in self.book.view.courts)
        self.send(court(1, 3, "right"))
        active = next(c.binding for c in self.book.view.courts if c.binding.target == "right")
        self.assertIsNone(self.project(first, 2))
        self.assertEqual(self.project(second, 4), PT)
        self.assertEqual(self.project(active, 2), PT)
        self.assertIsNone(self.project(active, 0))
        for name, value in (("target", "left"), ("direction", "baseline-b"), ("rotation", 0),
                            ("camera", "old"), ("court", "old"), ("revision", "stale")):
            self.assertIsNone(self.project(replace(active, **{name: value}), 2))
        self.send(Remove(active.court))
        self.assertIsNone(self.project(active, 2))
        self.assertEqual(self.project(second, 3), PT)
        self.bad(Remove(active.court))

    def test_range_edits_have_distinct_owners_and_keep_conflicts(self):
        from rl_camera_history.changes import Adjust
        risk = Risk(span(2, 5), "motion")
        other = Risk(span(3, 4), "occlusion")
        number = self.send(scan(risks=(risk, other)))
        self.bad(Adjust(number, 0, None))
        self.send(Adopt(number))
        self.bad(Adjust(number, True, None))
        self.bad(Adjust(number, -1, None))
        self.bad(Adjust(number, 2, None))
        self.bad(Adjust(number, 0, span(2, 5)))
        self.send(Adjust(number, 0, span(1, 4)))
        self.assertIn("motion", self.book.view.chart.at(key(1)).blocked)
        self.assertNotIn("motion", self.book.view.chart.at(key(4)).blocked)
        self.send(Edit(claim(2)))
        edit = self.send(Adjust(number, 0, None))
        self.assertEqual(self.book.view.chart.at(key(2)).cuts, ("cut",))
        self.assertNotIn("motion", self.book.view.chart.at(key(3)).blocked)
        self.assertIn("occlusion", self.book.view.chart.at(key(3)).blocked)
        self.bad(Confirm(span(2, 5)))
        self.send(Undo(edit))
        self.assertIn("motion", self.book.view.chart.at(key(1)).blocked)
        self.assertTrue({"motion", "occlusion"} <= set(self.book.view.chart.at(key(3)).blocked))
        self.assertEqual(self.book.view, Journal.replay(
            VIDEO, ARCHIVE, 90, self.book.records(), self.book.head).view)

    def test_cannot_move_a_risk_out_of_its_source_scan(self):
        from rl_camera_history.changes import Adjust
        n = self.send(scan(scans=(span(2, 5),), risks=(Risk(span(2, 3), "fade"),)))
        self.send(Adopt(n))
        self.bad(Adjust(n, 0, span(1, 3)))
        self.send(Adjust(n, 0, None))
        self.bad(Confirm(span()))
        self.send(Confirm(span(2, 5)))
        self.assertEqual(self.book.view.courts, ())
