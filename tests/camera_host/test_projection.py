"""Real verified journals with more than one maximum-size page."""
import json
import sys

from channel import body, ROOT
sys.path.insert(0, str(ROOT/"tests/camera_history"))
from test_journal import ARCHIVE, Fixture, VIDEO, Remove, Risk, scan, span
from rl_camera_page import page
from rl_camera_store import axis, detached


class Projection(Fixture):
    def fetch(self, *args, **kwargs):
        data = body(VIDEO.fingerprint, *args, **kwargs)
        model = detached.read_history(*axis.pack(VIDEO, ARCHIVE, 90), self.book.records(), self.book.head)
        return page(data, model, True, lambda: False)

    def test_survey_removal_does_not_expose_binding(self):
        binding = self.ready()
        rev = self.revision
        before = self.fetch()
        self.assertTrue(before["rows"][0]["retained"])
        self.send(Remove(binding.court))
        after = self.fetch()
        self.assertEqual(after["rows"][0], dict(kind="remove", revision=rev+1, survey=rev))
        self.assertFalse(after["rows"][1]["retained"])
        for result in (before, after):
            text = json.dumps(result)
            self.assertNotIn(binding.court, text)
            self.assertNotRegex(text, "plane|left|target|matrix|parameters|project")

    def test_large_scan_and_twenty_row_boundary(self):
        first = self.send(scan(risks=(Risk(span(2, 3), "motion"),)*1000))
        for _ in range(21):
            self.send(scan())
        one = self.fetch(limit=20)
        two = self.fetch(offset=20, limit=20)
        self.assertEqual([x["revision"] for x in one["rows"]+two["rows"]], list(range(first+21, first-1, -1)))
        self.assertTrue(all(x["pending"] for x in one["rows"]+two["rows"]))
        self.assertEqual(two["summary"]["pending"], 22)
        self.assertLess(len(json.dumps(two)), 1300)
        last = self.fetch("risks", first, 980, 20)
        self.assertEqual(last["total"], 1000)
        self.assertEqual(last["rows"], [dict(reason="motion", position=i, span=dict(first="0", stop="1"))
                                         for i in range(980, 1000)])
        self.assertLess(len(json.dumps(last)), 2300)
