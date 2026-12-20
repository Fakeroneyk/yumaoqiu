"""Offline read model. A surviving survey must not become an active calibration."""
from dataclasses import fields, FrozenInstanceError, is_dataclass, replace
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/camera_history"))

from test_journal import ARCHIVE, Fixture, VIDEO, Risk, claim, scan, span, court, key
from rl_camera.calibration import Binding, Calibration
from rl_camera.intervals import Cancelled, Chart
from rl_camera.plane import Plane
from rl_camera_history.changes import Adopt, Adjust, Confirm, Edit, Remove, Survey, Undo
from rl_camera_history.journal import Access, Journal
from rl_camera_store import axis, detached
from rl_timeline.index import Timeline


class Detached(Fixture):
    def setUp(self):
        super().setUp()
        self.pack = axis.pack(VIDEO, ARCHIVE, 90)

    def read(self, **kw):
        return detached.read_history(*self.pack, self.book.records(), self.book.head, **kw)

    def check_safe(self, value):
        self.assertNotIsInstance(value, (Binding, Calibration, Plane, Survey, Journal, Chart, Access,
                                         Timeline, bytes, bytearray, dict, list, memoryview))
        if is_dataclass(value):
            self.assertTrue(value.__dataclass_params__.frozen)
            for field in fields(value):
                self.check_safe(getattr(value, field.name))
        if type(value) is tuple:
            for item in value:
                self.check_safe(item)

    def test_empty(self):
        h = self.read()
        self.assertEqual((h.scope, h.head, h.events), (self.pack[0], self.book.head, ()))
        self.assertEqual((h.frames, h.first_pts, h.end_pts, h.time_base), (6, -6000, 15000, VIDEO.time_base))
        self.assertEqual(h.sections, self.book.view.chart.sections)
        with self.assertRaises(FrozenInstanceError):
            h.camera = "new"

    def test_survey_is_historical_only(self):
        self.send(Adopt(self.send(scan())))
        self.send(Confirm(span()))
        revision = self.send(court())
        court_id = self.book.view.courts[0].binding.court
        h = self.read()
        self.check_safe(h)
        self.assertEqual(h.courts, (court_id,))
        item = h.events[-1]
        self.assertEqual((item.revision, item.kind, item.detail.court), (revision, "survey", court_id))
        self.assertEqual((item.detail.target, item.detail.extent, item.detail.anchors),
                         ("left", span(), (key(0),)))
        for name in ("project", "commit", "prepare", "preview", "video", "records"):
            self.assertFalse(hasattr(h, name))
        self.send(Remove(court_id))
        after = self.read()
        self.assertEqual(after.courts, ())
        self.assertEqual(after.events[:-1], h.events)
        self.assertEqual(after.events[-1].detail.court, court_id)

    def test_manual_risk_cut_undo_and_pending(self):
        n = self.send(scan(risks=(Risk(span(1, 5), "occlusion"),)))
        self.send(Adopt(n))
        a = self.send(Adjust(n, 0, span(1, 2)))
        self.send(Undo(self.send(Edit(claim(2)))))
        self.send(Edit(claim(3)))
        p = self.send(scan())
        h = self.read()
        self.check_safe(h)
        self.assertEqual((h.adopted, h.pending, h.active_edits), ((n,), (p,), (a, p-1)))
        self.assertEqual(h.sections, self.book.view.chart.sections)
        self.assertEqual(h.camera, self.book.view.camera)
        self.assertEqual([e.kind for e in h.events], ["scan", "adopt", "adjust", "edit", "undo", "edit", "scan"])
        self.assertEqual(h.events[2].detail.span, span(1, 2))
        self.assertEqual(h.events[4].detail.edit, h.events[3].revision)
        self.assertEqual(h.events[3].detail.opinion.cut, key(2))
        self.assertEqual(h.events[5].detail.opinion.cut, key(3))
        self.assertEqual(VIDEO.display_ms(key(2)), VIDEO.display_ms(key(3)))

    def test_will_not_return_a_verified_prefix(self):
        self.send(Adopt(self.send(scan())))
        self.send(Confirm(span()))
        self.send(court())
        records = self.book.records()
        for items in (records[:2], records[1:], (*records, records[0]), records[::-1],
                      (records[0], b"{}", *records[2:])):
            with self.assertRaises(ValueError):
                detached.read_history(*self.pack, items, self.book.head)
        for head in (None, replace(self.book.head, revision=0), replace(self.book.head, seal="0"*64)):
            with self.assertRaises(ValueError):
                detached.read_history(*self.pack, records, head)
        for pack in (axis.pack(VIDEO, ARCHIVE, 0), axis.pack(VIDEO, "0"*32, 90)):
            with self.assertRaises(ValueError):
                detached.read_history(*pack, records, self.book.head)
        self.assertEqual(len(self.read().events), len(records))

    def test_detached_invalid_index_never_reaches_file_layer(self):
        from dataclasses import asdict
        from unittest.mock import patch
        import offline_check as check

        class Offline:
            def status(self):
                return 4, dict(archive=ARCHIVE, readOnly=True, recordings=1)

            def library_verify(self, *args):
                raise check.LibraryError("MISSING", "origin")

        scope, ref, _ = self.pack
        for n in (-2, True, axis.MAX_BYTES+1):
            stamp = dict(scope=asdict(scope), ref=asdict(replace(ref, size=n)), head=asdict(self.book.head))
            with self.subTest(size=n), patch.object(check.files, "read", side_effect=AssertionError("read")) as opened:
                with self.assertRaises(ValueError):
                    check.disconnected(Offline(), ROOT/".local/214-work", stamp)
                opened.assert_not_called()

    def test_cancellation_through_to_final_publication(self):
        self.send(Adopt(self.send(scan())))
        self.send(Confirm(span()))
        normal = self.read()
        visits = 0

        def stopped():
            nonlocal visits
            visits += 1
            return False

        self.assertEqual(normal, self.read(cancelled=stopped))
        for stop in range(1, visits+1):
            times = iter([False]*(stop-1)+[True])
            with self.subTest(stop=stop), self.assertRaises(Cancelled):
                self.read(cancelled=lambda: next(times))
        self.assertEqual(normal, self.read())
