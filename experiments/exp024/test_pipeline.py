"""Experiment provenance, complete block sequences and real frame ledger."""
from contextlib import ExitStack
from copy import deepcopy
import json
import unittest

import pipeline as pl


class Records(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.book = pl.t.inputs(cls.stack)
        cls.prior = pl.baseline(cls.stack)
        cls.full = json.loads(cls.prior["full.json"])["clips"]

    def test_all_source_keys(self):
        for k, record in self.full.items():
            axis = record["source"]
            obs = self.book["observed"][k]
            pts = axis["pts"]
            ledger = [[p, q-p, obs["raw"][i], obs["display"][i]] for i, (p, q)
                      in enumerate(zip(pts, pts[1:]+[axis["stop"]]))]
            pl.verify_frames(self.book, k, axis, ledger)
            for col in range(4):
                mutated = deepcopy(ledger)
                mutated[1][col] = 0 if col < 2 else "a"*64
                with self.assertRaises(ValueError):
                    pl.verify_frames(self.book, k, axis, mutated)
            for bad in (ledger[:-1], ledger + [ledger[-1]], ledger[::-1],
                        ledger[:1]+ledger[:1]+ledger[2:]):
                with self.assertRaises(ValueError):
                    pl.verify_frames(self.book, k, axis, bad)
            for changed in (dict(axis, stream=True), dict(axis, stream=1), dict(axis, rotation="180"),
                            dict(axis, fingerprint="a"*64), dict(axis, stop=axis["stop"]-1)):
                with self.assertRaises(ValueError):
                    pl.verify_frames(self.book, k, changed, ledger)

    def test_invalid_size(self):
        for length in (0, -1, 2, 9, True, 7., None, "8"):
            with self.assertRaises(ValueError):
                pl.lengths(length)
        self.assertEqual(pl.lengths(7), [7, 7, 7, 3])
        self.assertEqual(pl.lengths(1), [1]*24)
        self.assertEqual(pl.lengths(8), [8]*3)

    def test_join(self):
        name = "flash"
        original = self.full[name]["packets"][0]
        visible = self.book["observed"][name]["display"]
        for length in pl.LENGTHS:
            offset, blocks = 0, []
            for n, size in enumerate(pl.lengths(length), 1):
                stop = offset+size
                proposals = [r[2] for r in original["comparisons"] if offset <= r[1] < stop]
                blocks.append(dict(block=n, hashes=visible[offset:stop], results=proposals,
                                   total=stop, comparisons=stop-1))
                offset = stop
            rebuilt = pl.join(length, blocks, visible)
            self.assertEqual(rebuilt, original)
            self.assertEqual([b for a, b, v in rebuilt["comparisons"] if v["kind"] == "cut"], [7, 8])
            for bad in (blocks[:-1], blocks[::-1], [*blocks, blocks[-1]], [*blocks[:1], *blocks]):
                with self.assertRaises(ValueError):
                    pl.join(length, bad, visible)
            for field, value in (("block", True), ("total", 999), ("comparisons", False),
                                 ("results", []), ("hashes", [])):
                bad = deepcopy(blocks)
                bad[1][field] = value
                with self.assertRaises(ValueError):
                    pl.join(length, bad, visible)

    def test_locked_controls(self):
        self.assertEqual(pl.canonical(pl.b.evaluate(self.book, "full", self.full)),
                         pl.canonical(json.loads(self.prior["scored.json"])["results"]["full"]))
        for invalid in ("marks", "marks90", "../rot90"):
            with self.assertRaises(ValueError):
                pl.verify_frames(self.book, invalid, {}, [])
