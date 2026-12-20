"""Construct receipts with the actual RGB3 ledger, then damage one field."""
from copy import deepcopy
from itertools import pairwise
import unittest

from source25 import canonical, clocks, digest, flow, p, t
import wire25 as wire


def observation(kind):
    return dict(kind=kind, features={"x": 1}, confidence=350, refine=False, reason="test")


def example(length, kinds=None):
    pts = clocks.clock("gop")
    order, _ = clocks.structure("gop")
    dts = [3000]+pts[:-1]
    duration = [b-a for a, b in pairwise(dts)] + [5000]
    timing = [duration[order.index(i)] for i in range(41)]
    axis = dict(pts=pts, transport=timing, display=[b-a for a, b in pairwise(pts)]+[5000],
                stop=214000, eligible=True, anchors=[0, 16, 32])
    pixels = [digest(bytes([i])) for i in range(41)]
    # Include consecutive indistinguishable frames around a block boundary.
    pixels[13:20] = [pixels[13]]*7
    film = dict(sha256="e"*64, axis=axis, decoded=pixels)
    records = [[pts[i], timing[i], x, x] for i, x in enumerate(pixels)]
    blocks = []
    ledger = p.block_worker._Ledger(320, 180, t.detector.CONFIG)
    for start in range(0, 41, length):
        chunk = pixels[start:start+length]
        results = [observation((kinds or {}).get(i, "none")) for i in range(max(1, start), start+len(chunk))]
        blocks.append(ledger.receipt(chunk, results, 2))
    final = ledger.receipt([], [], 2)
    received = 12+sum(len(canonical(r)) for r in [*blocks, final])
    row = dict(source=deepcopy(dict(sha256=film["sha256"], axis=axis)), frames=records, blocks=blocks,
               final=final, sent=25*len(blocks)+57+41*flow.BYTES, received=received, parent_peak=1)
    return film, row


class Delivery(unittest.TestCase):
    def test_blocks_and_tail(self):
        self.assertEqual(wire.sizes(7), [7]*5+[6])
        self.assertEqual(wire.sizes(8), [8]*5+[1])
        for bad in (1, 7.0, True, 9, "7"):
            self.assertRaises(ValueError, wire.sizes, bad)

    def test_full_order_across_seams(self):
        labels = {7: "cut", 8: "cut", 13: "occlusion", 14: "unknown", 20: "occlusion",
                  39: "pan", 40: "pan"}
        seen = []
        for length in (7, 8):
            film, row = example(length, labels)
            packet = wire.replay(film, row, length)
            self.assertEqual([r[:2] for r in packet["comparisons"]], [[i, i+1] for i in range(40)])
            seen.append(wire.normalize(packet))
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(seen[0], dict(visited=list(range(41)), gaps=[], points=[["cut", 7], ["cut", 8]],
                                      spans=[["occlusion", 13, 20], ["unknown", 14, 15], ["pan", 39, 40]]))

    def test_wrong_frame_or_duration(self):
        for length in (7, 8):
            for field, value in ((0, 25000.0), (1, 4000), (2, "0"*64), (3, "1"*64)):
                film, row = example(length)
                row["frames"][3][field] = value
                self.assertRaises(ValueError, wire.replay, film, row, length)
            film, row = example(length)
            row["source"]["axis"]["transport"][3] = 4000
            self.assertRaises(ValueError, wire.replay, film, row, length)

    def test_short_duplicate_or_reordered(self):
        for key in ("blocks", "frames"):
            for change in ("drop", "append", "swap", "repeat"):
                film, row = example(8)
                parts = row[key]
                if change == "drop":
                    parts.pop()
                elif change == "append":
                    parts.append(parts[-1])
                elif change == "repeat":
                    parts[2] = parts[1]
                else:
                    parts[1], parts[2] = parts[2], parts[1]
                self.assertRaises(ValueError, wire.replay, film, row, 8)

    def test_incomplete_or_wrong_receipt(self):
        for index in (0, 2, 5, None):
            for key in ("config", "block", "hashes", "results", "total", "evidence", "width",
                        "height", "comparisons", "end", "peak_frames", "peak_bytes"):
                film, row = example(8)
                item = row["final"] if index is None else row["blocks"][index]
                item[key] = None
                with self.subTest(index=index, key=key):
                    self.assertRaises(ValueError, wire.replay, film, row, 8)
        for key in ("sent", "received", "final", "parent_peak"):
            film, row = example(7)
            del row[key]
            self.assertRaises(ValueError, wire.replay, film, row, 7)

    def test_changed_observation(self):
        film, row = example(7)
        row["blocks"][1]["results"][0]["confidence"] += 1
        self.assertRaises(ValueError, wire.replay, film, row, 7)
        for key in ("sent", "received", "parent_peak"):
            film, row = example(8)
            row[key] = float(row[key])
            self.assertRaises(ValueError, wire.replay, film, row, 8)

    def test_normalization_checks_the_41_frame_domain(self):
        film, row = example(8)
        packet = wire.replay(film, row, 8)
        for key in ("delivered", "comparisons"):
            for altered in (packet[key][:23], list(reversed(packet[key])), packet[key]+packet[key][-1:]):
                self.assertRaises(ValueError, wire.normalize, {**packet, key: altered})
