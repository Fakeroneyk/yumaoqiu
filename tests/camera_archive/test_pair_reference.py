"""TEST-229. Compare the live detector and both seam positions to sealed EXP-026."""
from contextlib import ExitStack, closing
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

import fixtures
from test_transactions import Evidence, Level, Opinion, ROOT, Span, changes, files, rl_media, running
from rl_camera import detector, photometry
from rl_timeline import sequential


_REFERENCE = "000d378cc6ae609ea2ff2fc231354a57cb11bcc12b19976c6545b2a1dfce79e4"
_CUTS = {"cross-gop": (), "flash-intra": (7, 8)}
# Derived once from block-{length}.json, each verified against EXP-026.files.
# SHA-256 of canonical([b["evidence"] for b in clips[name]["blocks"]]).
# Only digests are needed at runtime, no additional experiment directory.
_BLOCKS = {
    ("cross-gop", 7): "7157ec8ad527d5906b13c4ca563e1d56ff3bbce72766e893ec6b6e64acca4b9e",
    ("cross-gop", 8): "3846f2617cc86df175a9c3ee9fb25b26049372c5f07bb38b0e3ed41d8361835f",
    ("flash-intra", 7): "d094e833ce5beba1151a19a7c59b69495447e571a788794ba86f937f1be1fd2c",
    ("flash-intra", 8): "36ea45cacbcf9a3c76061c91b32e9f5a07a44de398e32fc05c4dd7c46ffcef85",
}


def canonical(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def digest(value):
    return sha256(canonical(value)).hexdigest()


class PairReference(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = cls.enterClassContext(ExitStack())
        stack.enter_context(patch.object(rl_media, "_BIN", ROOT/"out/app/ddadca0cf491/core/media"))
        cls.examples = fixtures.sources(stack)
        cls.expected = fixtures._proof(stack)[-1]["media"]
        cls.seal = json.loads(fixtures._read(stack, ROOT/"docs/07-算法实验/EXP-026.json", _REFERENCE))

    def scan(self, path, video, length):
        name = path.stem
        expected = self.expected[name]["decoded"]
        model = self.seal["plan"]["detector"]
        chain = sha256(canonical(["RGB3", 320, 180, digest(model)]))
        delivered, pairs, blocks, batch = [], [], [], []
        with files._file(path) as source, closing(detector.Detector(video, 0)) as live:
            def consume():
                for picture in batch:
                    i = video.ordinal(picture.key)
                    self.assertEqual(i, len(delivered))
                    fingerprint = sha256(picture.rgb24).hexdigest()
                    self.assertTrue(fingerprint == expected[i])
                    delivered.append(i)
                    row = live.push(picture)
                    if i:
                        self.assertEqual(row["kind"], "cut" if i in _CUTS[name] else "none")
                        pairs.append([i-1, i, row])
                    else:
                        self.assertIsNone(row)
                    chain.update(canonical([fingerprint, row]))
                blocks.append(chain.hexdigest())
                batch.clear()

            def receive(picture):
                batch.append(picture)
                if len(batch) == length:
                    consume()

            self.assertEqual(sequential.decode(source, video, receive, running), 41)
            if batch:
                consume()
            action = live.finish()

        self.assertEqual(delivered, list(range(41)))
        self.assertEqual(len(pairs), 40)
        self.assertEqual(digest(dict(delivered=delivered, comparisons=pairs)), self.seal["observations"][name])
        self.assertEqual(chain.hexdigest(), self.seal["chains"][name])
        self.assertEqual(digest(blocks), _BLOCKS[name, length])
        opinions = tuple(Opinion(f"camera-cut-0-{video.key_at(i).pts}", Span.frames(video, i, i+1),
                                 Level.NORMAL, video.key_at(i), "cut") for i in _CUTS[name])
        self.assertIs(type(action), changes.Scan)
        self.assertEqual((action.engine, action.level), ("rgb-pairs-1", Level.NORMAL))
        self.assertEqual(action.evidence, Evidence(scans=(Span.frames(video, 0, 41),), opinions=opinions))
        return action

    def test_sealed_pairs_and_actual_candidates_across_both_block_lengths(self):
        self.assertEqual(tuple(path.stem for path, _ in self.examples), tuple(_CUTS))
        plan = self.seal["plan"]
        self.assertIs(plan["synthetic"], True)
        self.assertEqual(plan["lengths"], [7, 8])
        model = dict(photometry.CONFIG)
        model["first_pass"] = dict(model["first_pass"])
        self.assertEqual(canonical(model), canonical(plan["detector"]))
        for path, video in self.examples:
            with self.subTest(clip=path.stem):
                self.assertEqual(self.scan(path, video, 7), self.scan(path, video, 8))
