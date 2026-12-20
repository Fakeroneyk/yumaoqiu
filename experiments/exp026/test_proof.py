"""Fail closed on substitutions, false control labels and changed proposals."""
from contextlib import ExitStack
from copy import deepcopy
from unittest.mock import patch
import unittest

import numpy as np

import scan as s
from scan import pairs, refs, canonical, digest


class Proof(unittest.TestCase):
    def test_controls_bind_both_pixel_buffers_in_order(self):
        x, y = np.zeros((180, 320, 3), np.uint8), np.ones((180, 320, 3), np.uint8)
        pixels, truth = bytearray(), {}
        case = "k", x, y, "motion"
        pairs.append(pixels, truth, "dev", case, lambda: False)
        self.assertRaises(ValueError, pairs.append, pixels, truth, "dev", case, lambda: False)
        reply = [320, 180, digest(x), digest(y), dict(kind="pan", confidence=100, refine=True,
                                                     reason="test", features={"fit": 8})]
        raw = canonical(reply)
        self.assertEqual(pairs.review(truth, raw), {"dev-k": ["motion", "pan", "test"]})
        for q in (b"", raw+raw, raw+b" ", canonical([180, 320, *reply[2:]]),
                  canonical([320, 180, digest(y), digest(x), reply[-1]]), canonical(reply[:-1]+[{}])):
            self.assertRaises(ValueError, pairs.review, truth, q)

    def test_control_census(self):
        with patch.object(pairs.controls, "cases", return_value=[]):
            self.assertRaises(ValueError, pairs.prepare, lambda: False)

    def test_abort_before_activity(self):
        with patch.object(refs, "inputs") as open_media, ExitStack() as stack:
            self.assertRaises(s.media.IngestError, s.produce, stack, lambda: True)
            open_media.assert_not_called()

    def test_no_rewriting_baseline_or_relaxing_risk(self):
        base = dict(kind="pan", confidence=700, refine=True, reason="move", features={"dx": 1})
        packet = dict(delivered=[0, 1], comparisons=[[0, 1, base]])
        old = {k: packet for k in s.NAMES}
        self.assertEqual(refs.differences(old, old), [])
        for change in (dict(kind="none"), dict(confidence=680), dict(features={"dx": 3}),
                       dict(features={"dx": 1, "extra": 5})):
            new = deepcopy(old)
            new[s.NAMES[0]]["comparisons"][0][2].update(change)
            self.assertRaises(ValueError, refs.differences, old, new)
        self.assertRaises(ValueError, refs.differences, old, {})

    def test_no_foreign_directory(self):
        for value in ("", "../tmp12345678", "tmp\\1234567", 6):
            self.assertRaises(ValueError, s.directory, value)

    def test_isolated_ridge_and_median(self):
        import subprocess
        import sys
        from pathlib import Path
        child = """
import sys
sys.path[:0] = sys.argv[1:]
import block_worker as protocol
import rgb26
import photometry
import numpy as np
rgb26.prepare_math()
sys.addaudithook(protocol._restricted)
x = np.full((180, 320, 3), 86, np.uint8)
y = np.full_like(x, 129)
result = photometry.ridge_residual(x, y)
if result["bright_gain"] != 1500:
    raise ValueError("median")
try:
    open("detector.py", "rb")
except ValueError:
    pass
else:
    raise ValueError("missing I/O guard")
"""
        root = Path(__file__).resolve().parent
        command = [sys.executable, *s.t.FLAGS, "-c", child, str(root), str(root.parent/"exp024"),
                   str(root.parent/"exp023b")]
        outcome = subprocess.run(command, timeout=20, capture_output=True)
        self.assertEqual(outcome.returncode, 0, outcome.stderr[-260:])
