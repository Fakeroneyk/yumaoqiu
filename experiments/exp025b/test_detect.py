"""No unblinding before both reports are sealed. Reject incomplete stages."""
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from source25 import NAMES, canonical, digest, media
from test_wire25 import example
import detect as d


def bundle(length):
    film, row = example(length)
    clips = {k: row for k in NAMES}
    stages = {k: dict(setup_ns=1, stream_ns=5, compare_ns=3, read_ns=1, hash_ns=1, verify_ns=1)
              for k in NAMES}
    stats = dict(wall_ns=300, cpu_100ns=6, peak_job_commit_bytes=1, members=85, active=1,
                 other_members=0, launches=dict(d.COUNTS), logical_cpus=20, cpu="x",
                 sessions=stages, per_source={k: dict(d.SINGLE) for k in NAMES})
    return film, stats, dict(plan="f"*64, length=length, clips=clips)


class Stage(unittest.TestCase):
    def test_envelope(self):
        _, _, data = bundle(7)
        raw = canonical(data)
        self.assertEqual(d.unpack(raw, "f"*64, 7), data["clips"])
        self.assertRaises(ValueError, d.unpack, raw, "f"*64, 8)
        self.assertRaises(ValueError, d.unpack, raw, "e"*64, 7)
        self.assertRaises(ValueError, d.unpack, raw+b" ", "f"*64, 7)
        for extra in ({"length": 7.0}, {"x": 1}, {"clips": {}},
                      {"clips": {**data["clips"], "tail": {}}}):
            self.assertRaises(ValueError, d.unpack, canonical({**data, **extra}), "f"*64, 7)

    def test_complete_metrics(self):
        _, stats, _ = bundle(8)
        d.check_stats(stats)
        for k, bad in (("active", 2), ("active", True), ("other_members", 1),
                       ("members", 84), ("wall_ns", 50), ("peak_job_commit_bytes", -1),
                       ("launches", {}), ("sessions", {}), ("per_source", {})):
            self.assertRaises(ValueError, d.check_stats, {**stats, k: bad})
        for field, bad in (("read_ns", -1), ("stream_ns", 2), ("compare_ns", False), ("extra", 1)):
            _, data, _ = bundle(8)
            data["sessions"][NAMES[0]][field] = bad
            self.assertRaises(ValueError, d.check_stats, data)

    def test_controller_intervals_cannot_overlap(self):
        _, stats, _ = bundle(7)
        item = stats["sessions"][NAMES[0]]
        item.update(read_ns=2, hash_ns=3, compare_ns=5)
        d.check_stats(stats)
        item["read_ns"] += 1
        self.assertRaises(ValueError, d.check_stats, stats)

    def test_child_failure_never_writes(self):
        _, stats, data = bundle(8)
        output = canonical(stats)+canonical(data)
        for code, lines, stop in ((1, output, False), (0, output, True), (0, output[:-8], False),
                                  (0, canonical(data), False), (0, output+b"\n", False)):
            child = SimpleNamespace(returncode=code, stdout=lines)
            with patch.object(d.p.watch, "controlled", return_value=child), patch.object(d.b, "write") as w:
                self.assertRaises((ValueError, media.IngestError), d.launch, None, d.s.BASE,
                                  8, "f"*64, lambda: stop)
                w.assert_not_called()

    def test_early_unblind(self):
        pin = "c"*64
        for stamps in ({}, {"7": "a"*64}, {"8": "a"*64}, {"7": "x", "8": "y"}):
            with patch.object(d.t, "read_fixed") as read:
                self.assertRaises(ValueError, d.reopen, None, d.s.BASE, pin, stamps, "f"*64)
                read.assert_not_called()

    def test_wrong_seal_or_substituted_raw(self):
        stamps = {"7": "a"*64, "8": "b"*64}
        doc = canonical(dict(plan="c"*64, raw=stamps))
        with patch.object(d.t, "read_fixed", return_value=doc):
            self.assertRaises(ValueError, d.reopen, None, d.s.BASE, "d"*64, stamps, digest(doc))
        with patch.object(d.t, "read_fixed", side_effect=[doc, b"{}\n"]):
            self.assertRaises(ValueError, d.reopen, None, d.s.BASE, "c"*64, stamps, digest(doc))

    def test_cancel_before_inputs(self):
        with patch.object(d.s, "inputs") as read, ExitStack() as stack:
            self.assertRaises(media.IngestError, d.produce, stack, lambda: True)
            read.assert_not_called()

    def test_single_stage_counts(self):
        d.check_counts(d.COUNTS)
        for key, value in (("ffmpeg.exe", 11), ("ffprobe.exe", 60.0), ("detector", 13), ("extra", 0)):
            self.assertRaises(ValueError, d.check_counts, {**d.COUNTS, key: value})

    def test_no_reuse_of_other_film(self):
        film, _, data = bundle(7)
        films = {k: film for k in NAMES}
        films[NAMES[-1]] = {**film, "sha256": "9"*64}
        self.assertRaises(ValueError, d.packets, {"media": films}, data["clips"], 7)
