"""Sealing, cancellation and receipt binding independent of FFmpeg."""
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import unittest

import experiment as e
from pipeline import canonical, digest, t


def fixture(clip, length):
    source = clip["source"]
    config = digest(canonical(t.detector.CONFIG))
    width, height = (320, 180) if source["rotation"] == "0" else (180, 320)
    accumulator = hashlib.sha256(canonical(["RGB3", width, height, config]))
    blocks, start = [], 0
    pairs = clip["packets"][0]["comparisons"]
    for n, count in enumerate(e.p.lengths(length), 1):
        end = start + count
        hashes = [sha for _, sha in clip["frames"][start:end]]
        results = []
        for i, sha in enumerate(hashes, start):
            obs = pairs[i-1][2] if i else None
            if obs:
                results.append(obs)
            accumulator.update(canonical([sha, obs]))
        peak = min(end, 2)
        blocks.append(dict(version="RGB3", width=width, height=height, config=config, block=n,
                           hashes=hashes, results=results, total=end, comparisons=end-1,
                           end=False, peak_frames=peak, peak_bytes=peak*172800,
                           evidence=accumulator.hexdigest()))
        start = end
    final = dict(blocks[-1], hashes=[], results=[], end=True)
    sent = 172800*24+25*len(blocks)+57
    received = sum(len(canonical(m)) for m in blocks+[final])+12
    return dict(blocks=blocks, final=final, sent=sent, received=received,
                parent_peak=1 if width == 320 else 2)


class Experiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.book = t.inputs(cls.stack)
        cls.prior = e.p.baseline(cls.stack)
        cls.old = json.loads(cls.prior["full.json"])["clips"]

    def test_packet_equivalence(self):
        for k, old in self.old.items():
            evidence = set()
            for n in e.p.LENGTHS:
                row = fixture(old, n)
                packet = e.check_blocks(n, old["source"], row, self.book["observed"][k]["display"])
                self.assertEqual(packet, old["packets"][0])
                evidence.add(row["final"]["evidence"])
            self.assertEqual(len(evidence), 1)

    def test_tamper(self):
        clip = self.old["flash"]
        row = fixture(clip, 7)
        for path, value in [(("sent",), True), (("received",), 1), (("parent_peak",), True),
                            (("blocks", 1, "peak_frames"), 3), (("blocks", 2, "width"), 180),
                            (("blocks", 0, "results", 0, "confidence"), 937),
                            (("blocks", 0, "config"), ""), (("final", "comparisons"), 22),
                            (("final", "evidence"), "a"*64), (("final", "end"), 1)]:
            bad = deepcopy(row)
            obj = bad
            for part in path[:-1]:
                obj = obj[part]
            obj[path[-1]] = value
            with self.assertRaises(ValueError):
                e.check_blocks(7, clip["source"], bad, self.book["observed"]["flash"]["display"])

    def test_cancel_before_creation(self):
        with ExitStack() as stack, self.assertRaises(t.media.IngestError):
            e.produce(stack, lambda: True)

    def test_bad_envelope(self):
        raw = dict(plan="a"*64, length=1, clips={name: {} for name in self.old})
        good = canonical(raw)
        self.assertEqual(e.unpack(good, raw["plan"], 1), raw["clips"])
        for k, v in (("plan", "b"*64), ("clips", {}), ("length", True), ("unexpected", 9)):
            with self.assertRaises(ValueError):
                e.unpack(canonical(dict(raw, **{k: v})), raw["plan"], 1)
        with self.assertRaises(ValueError):
            e.unpack(good+b" ", raw["plan"], 1)

    def test_census(self):
        counts = {"detector": 15, "ffmpeg.exe": 15, "ffprobe.exe": 75}
        e.check_counts(counts)
        for k in counts:
            with self.assertRaises(ValueError):
                e.check_counts(dict(counts, **{k: counts[k]+1}))
