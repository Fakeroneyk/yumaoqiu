"""Both presentation formats. Simulate RGB3 completions independently."""
from copy import deepcopy
import unittest

import receipts as r
from receipts import canonical, digest, flow, model, p


def fixture(n, length, angle="0"):
    w, h = (320, 180) if angle == "0" else (180, 320)
    hashes = [digest(bytes([i])) for i in range(n)]
    source = dict(stamp="a"*64, rotation=angle)
    frames = [[9000+i*3000, 3000, v if angle == "0" else "1"*64, v] for i, v in enumerate(hashes)]
    profile = (source, frames, angle)
    ledger = p.block_worker._Ledger(w, h, model.CONFIG)
    blocks = []
    for i in range(0, n, length):
        part = hashes[i:i+length]
        obs = [dict(kind="none", reason="test", confidence=0, refine=False, features=dict(x=j))
               for j in range(max(1, i), i+len(part))]
        blocks.append(ledger.receipt(part, obs, 2))
    final = ledger.receipt([], [], 2)
    row = dict(source=source, frames=frames, blocks=blocks, final=final, sent=25*len(blocks)+57+n*flow.BYTES,
               received=12+sum(len(canonical(x)) for x in [*blocks, final]), parent_peak=1+int(angle=="90"))
    return profile, deepcopy(row)


class Receipts(unittest.TestCase):
    def test_visits(self):
        for n, angle in ((24, "0"), (24, "90"), (41, "0")):
            packets = []
            for length in (7, 8):
                profile, row = fixture(n, length, angle)
                packet = r.replay(profile, row, length)
                self.assertEqual(packet["delivered"], list(range(n)))
                self.assertEqual([x[2]["features"]["x"] for x in packet["comparisons"]], list(range(1, n)))
                packets.append(packet)
            self.assertEqual(*packets)

    def test_refuse_broken_time_and_pixel_claims(self):
        for n, angle in ((24, "90"), (41, "0")):
            profile, row = fixture(n, 7, angle)
            for i in (0, 7, n-1):
                for j in range(4):
                    broken = deepcopy(row)
                    broken["frames"][i][j] = 0
                    self.assertRaises(ValueError, r.replay, profile, broken, 7)
            for field in ("source", "sent", "received", "parent_peak", "final", "blocks"):
                self.assertRaises(ValueError, r.replay, profile, row | {field: None}, 7)

    def test_no_receipt_transfer_or_partial_seam(self):
        for n in (24, 41):
            profile, row = fixture(n, 8)
            for idx in (0, 1, -1):
                for key in row["blocks"][idx]:
                    broken = deepcopy(row)
                    broken["blocks"][idx][key] = None
                    self.assertRaises(ValueError, r.replay, profile, broken, 8)
            for length in (7, 8., False, -1):
                self.assertRaises(ValueError, r.replay, profile, row, length)
            other = deepcopy(row)
            other["blocks"][1]["results"][0]["confidence"] = 1
            self.assertRaises(ValueError, r.replay, profile, other, 8)
            other["blocks"][1]["results"].pop()
            self.assertRaises(ValueError, r.replay, profile, other, 8)
            self.assertRaises(ValueError, r.replay, profile, row | {"extra": True}, 8)
