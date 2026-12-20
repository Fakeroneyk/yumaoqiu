"""Control tests independent of machine timings and detector accuracy."""
from contextlib import ExitStack
from copy import deepcopy
import unittest

import trial as t
from rl_timeline.reader import Picture


class Batch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.book = t.inputs(cls.stack)
        cls.name = "vfr"
        cls.index = t.timeline(cls.book, cls.name)
        cls.fp = cls.index.fingerprint

    def test_source_keys(self):
        self.assertEqual(len(self.book["samples"]), 15)
        self.assertEqual(self.index.key_at(7).pts, 45000)
        self.assertEqual(self.index.key_at(8).pts, 49000)
        row = t.identity(self.index, "0")
        for k, value in (("fingerprint", "f"*64), ("stream", False), ("stream", 1),
                         ("rotation", "90"), ("time_base", [True, 60000]), ("stop", 129999)):
            altered = dict(row, **{k: value})
            with self.assertRaises(ValueError):
                t.check_source(self.book, self.name, altered)
        for a, b in ((2, 2), (4, 3), (True, 2)):
            changed = deepcopy(row)
            changed["pts"][1:3] = [a, b]
            with self.assertRaises(ValueError):
                t.check_source(self.book, self.name, changed)
        with self.assertRaises(ValueError):
            t.check_source(self.book, self.name, dict(row, pts=row["pts"][:-1]))

    def test_presentation_order(self):
        key = self.index.key_at(7)
        data = bytes(range(256))*675
        pic = Picture(key, 320, 180, data)
        rotated = t.ref.display(data, "90")[2]
        self.assertNotEqual(rotated, data)
        for bad in (data, t.ref.display(data, "180")[2], rotated[::-1]):
            with self.assertRaises(ValueError):
                t.present(pic, key, "90", t.digest(data), t.digest(bad))
        self.assertEqual(t.present(pic, key, "90", t.digest(data), t.digest(rotated)), rotated)
        for changed in (Picture(key, 180, 320, data), Picture(key, 320, 180, data[:-2]),
                        Picture(self.index.key_at(8), 320, 180, data)):
            with self.assertRaises(ValueError):
                t.present(changed, key, "90", t.digest(data), t.digest(rotated))

    def test_pinned_batch(self):
        for k in ("build", "manifest", "verified", "inputs", "tools", "runtime"):
            changed = dict(self.book["pin"], **{k: None})
            with self.assertRaises(ValueError):
                t.check_pin(changed)
        with self.assertRaises(t.media.IngestError):
            t.scan(self.book, "sparse", None, lambda: True)

    def test_provenance(self):
        a = t.identity(self.index, "0")
        t.check_source(self.book, "vfr", a)
        for key in ("rot90", "flash", "marks", "../bad"):
            with self.assertRaises(ValueError):
                t.check_source(self.book, key, a)
