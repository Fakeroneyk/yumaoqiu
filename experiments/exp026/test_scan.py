"""A complete manifest and both sealed modes are required for scoring."""
from contextlib import ExitStack
from pathlib import Path
import unittest
from unittest.mock import patch

import scan as s
from scan import canonical, digest


class Proof(unittest.TestCase):
    def test_domain(self):
        self.assertEqual(len(s.NAMES), 27)
        self.assertNotIn("tail", s.NAMES)
        for length in s.LENGTHS:
            clips = dict.fromkeys(s.NAMES, {})
            m = dict(plan="a"*64, length=length, clips=clips)
            self.assertEqual(s.unpack(canonical(m), m["plan"], length), clips)
            for delta in (dict(length=True), dict(length=float(length)), dict(plan="x"), dict(clips={}),
                          dict(clips=clips | {"tail": {}})):
                self.assertRaises(ValueError, s.unpack, canonical(m | delta), m["plan"], length)

    def test_no_seal_substitution(self):
        pin = "b"*64
        data = {f"block-{n}.json": canonical(dict(plan=pin, length=n, clips=dict.fromkeys(s.NAMES, {})))
                for n in s.LENGTHS}
        raw = {str(n): digest(data[f"block-{n}.json"]) for n in s.LENGTHS}
        data["seal.json"] = canonical(dict(plan=pin, raw=raw))
        seal = digest(data["seal.json"])
        def fake(stack, path, sha):
            return data[path.name]

        with patch.object(s.t, "read_fixed", fake), ExitStack() as stack:
            args = (stack, Path("."), pin)
            self.assertEqual(sorted(s.reopen(*args, raw, seal)), [7, 8])
            self.assertRaises(ValueError, s.reopen, *args, raw, pin)
            self.assertRaises(ValueError, s.reopen, *args, {"7": raw["7"]}, seal)
            data["block-8.json"] += b" "
            self.assertRaises(ValueError, s.reopen, *args, raw, seal)

    def test_stage_accounting(self):
        timing = dict(setup_ns=1, stream_ns=5, compare_ns=5, read_ns=2, hash_ns=2, display_ns=1, verify_ns=1)
        stats = dict(wall_ns=7*27, cpu_100ns=1, peak_job_commit_bytes=1, members=190, active=1,
                     other_members=0, launches=s.COUNTS, logical_cpus=20, cpu="x",
                     sessions={k: timing.copy() for k in s.NAMES}, per_source=dict.fromkeys(s.NAMES, s.SINGLE))
        s.check_stats(stats)
        for k, bad in (("members", 189), ("wall_ns", 188), ("active", True), ("other_members", 1),
                       ("peak_job_commit_bytes", 0), ("per_source", {}), ("launches", {})):
            self.assertRaises(ValueError, s.check_stats, stats | {k: bad})
        for k, bad in (("display_ns", 2), ("read_ns", 0), ("hash_ns", -1), ("compare_ns", 6)):
            one = stats["sessions"][s.NAMES[0]]
            with patch.dict(one, {k: bad}):
                self.assertRaises(ValueError, s.check_stats, stats)
