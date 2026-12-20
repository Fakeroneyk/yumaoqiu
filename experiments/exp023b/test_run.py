from contextlib import ExitStack
from copy import deepcopy
import unittest

import run
import trial as t
from test_sampling import dense, coarse, obs


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.book = t.inputs(cls.stack)

    def fixtures(self):
        rows = {}
        for name, sample in self.book["samples"].items():
            axis = t.timeline(self.book, name)
            hashes = self.book["observed"][name]["display"]
            row = dense({6: obs("cut"), 10: obs("lines"), 14: obs("unknown")})
            rows[name] = dict(source=t.identity(axis, sample["rotation"]), packets=[row],
                              wire=[t.proof(row, [], hashes, "a"*64)],
                              frames=[[i, h] for i, h in enumerate(hashes)])
        return rows

    def test_stale_mapping(self):
        index = t.timeline(self.book, "flash")
        for mode, row in [("full", dense({1: obs("cut"), 5: obs("pan"), 6: obs("pan"),
                                        10: obs("occlusion"), 12: obs("occlusion")})),
                          ("sparse", coarse({6: obs("cut")})),
                          ("adaptive", coarse({}))]:
            result = t.sampling.normalize(mode, [row])
            report = run.blocked(index, result, 0)
            self.assertEqual(report["blocked"], 24)
            self.assertEqual(report["positive_controls"], 1)
            self.assertEqual(report["stale_blocked"], 24)
            self.assertGreater(report["anchor_rechecks"], 0)
            self.assertEqual(report["unvisited"], 24-len(result["visited"]))
            self.assertEqual(report["scanned_ticks"], 5000*len(result["visited"]))
        with self.assertRaises(t.media.IngestError):
            run.blocked(index, result, 0, lambda: True)

    def test_control_without_change(self):
        index = t.timeline(self.book, "vfr")
        result = t.sampling.normalize("full", [dense({})])
        report = run.blocked(index, result, 0)
        self.assertEqual((report["blocked"], report["stale_blocked"]), (24, 0))
        self.assertEqual(report["scanned_ticks"], 121000)

    def test_tamper(self):
        rows = self.fixtures()
        t.normalize(self.book, "full", rows)
        for field in ("frames", "source", "packets", "wire"):
            false = deepcopy(rows)
            false["play"][field] = false["vfr"][field]
            if field == "packets":
                false["play"]["packets"][0]["delivered"][0] = False
            with self.assertRaises(ValueError):
                t.normalize(self.book, "full", false)
        del rows["cut"]
        with self.assertRaises(ValueError):
            t.normalize(self.book, "full", rows)

    def test_raw_envelope(self):
        rows = self.fixtures()
        data = t.canonical(dict(plan="a"*64, mode="full", clips=rows))
        self.assertEqual(run.unpack(data, "a"*64, "full"), rows)
        for bad, plan, mode in [(data+b" ", "a"*64, "full"), (data, "b"*64, "full"),
                                (data, "a"*64, "sparse"), (b"{}", "a"*64, "full")]:
            with self.assertRaises(ValueError):
                run.unpack(bad, plan, mode)

    def test_tool_census(self):
        rows = self.fixtures()
        counts = {"ffprobe.exe": 75, "ffmpeg.exe": 360, "detector": 15}
        run.census(counts, rows)
        for key in counts:
            with self.assertRaises(ValueError):
                run.census(dict(counts, **{key: counts[key]-1}), rows)

    def test_worker_scope(self):
        for name in ("../tmpabcd1234", "tmpabc", "tmpabc12345/hidden", "", "tmpA2345678"):
            with self.assertRaises(ValueError):
                run.directory(name)
