"""Unordered, obscured, relit, shifted and partially damaged evidence."""
import unittest

import numpy as np

from campaign import landmarks, views


class Landmarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clips = {k: tuple(views.render(k, i) for i in range(41)) for k in landmarks.NAMES}

    def test_labels(self):
        labels = landmarks.schedule()
        self.assertEqual(labels["hidden"]["unknown"], [[13, 20]])
        self.assertEqual(labels["restore"]["latent"], [16, 17])
        self.assertEqual(labels["restore"]["cuts"], [])
        self.assertEqual(labels["flash"]["cuts"], [7, 8])
        self.assertEqual(labels["return"]["movement"], [[7, 13], [20, 23]])
        self.assertEqual(labels["combo"]["effects"], [[10, 27]])

    def test_changed_pairs_differ_from_motion_time(self):
        pan = landmarks.schedule()["return"]
        changed = [i for i, (a, b) in enumerate(zip(pan["views"], pan["views"][1:]), 1)
                   if a["dx"] != b["dx"]]
        self.assertEqual(changed, [7, 8, 9, 10, 11, 12, 20, 21, 22])
        self.assertEqual([i for a, b in pan["movement"] for i in range(a, b)], changed)
        self.assertEqual(pan["pan"], [[7, 12], [20, 22]])
        self.assertEqual(pan["hold"], [[12, 20]])
        self.assertEqual({p["dx"] for p in pan["views"][12:20]}, {24})
        for name, other in landmarks.schedule().items():
            if name != "return":
                self.assertEqual((other["pan"], other["hold"], other["movement"]), ([], [], []))

    def test_ideal_motion_score(self):
        from campaign import clocks
        plan = landmarks.schedule()["return"]
        # An ideal detector marks every changed pair. The first frame already
        # at the destination is the exclusive stop of the moving interval.
        found = [[a, b-1] for a, b in plan["movement"]]
        pts = clocks.clock("gop")

        def ticks(spans):
            return {t for a, b in spans for t in range(pts[a], pts[b])}

        truth = ticks(plan["pan"])
        self.assertEqual(ticks(found), truth)
        self.assertEqual(len(truth), 34000)
        self.assertEqual(len(ticks(plan["movement"])-truth), 12000)
        self.assertTrue(truth.isdisjoint(ticks(plan["hold"])))

    def test_reference_seal(self):
        for k, frames in self.clips.items():
            self.assertEqual(len(landmarks.originals(k, frames)), 41)
        for bad in (self.clips["combo"], self.clips["cross"][1:], self.clips["cross"][::-1]):
            self.assertRaises(ValueError, landmarks.originals, "cross", bad)

    def test_post_decode(self):
        for k, frames in self.clips.items():
            check = landmarks.Check(k, frames)
            for i in (0, 7, 12, 13, 16, 17, 19, 20, 21, 26, 27, 40):
                observed = check.picture(i, frames[i])
                self.assertEqual(observed["peak_tile"], 0)
                self.assertEqual(observed["mae_milli"], 0)
                mask = k in ("hidden", "restore") and 13 <= i < 20
                self.assertEqual(observed["matches"], list(range(13, 20)) if mask else [i])
                self.assertEqual(observed["dx"], None if mask else views.describe(k, i)["dx"])

    def test_counterfactuals(self):
        for name, i, other, j in (("cross", 0, "return", 0), ("flash", 7, "cross", 7),
                                  ("return", 21, "return", 22), ("restore", 16, "return", 16),
                                  ("combo", 24, "return", 24), ("cross", 1, "cross", 0)):
            with self.subTest(name=name, i=i):
                check = landmarks.Check(name, self.clips[name])
                self.assertRaises(ValueError, check.picture, i, self.clips[other][j])

    def test_mask_one_channel(self):
        frames = self.clips["hidden"]
        self.assertRaises(ValueError, landmarks.Check("hidden", frames).picture, 14,
                          bytes([53])+frames[14][1:])

    def test_local_corruption(self):
        frames = self.clips["cross"]
        pixels = np.frombuffer(frames[4], np.uint8).copy().reshape(180, 320, 3)
        pixels[105:109, 91:95, :] = 0
        check = landmarks.Check("cross", frames)
        self.assertRaises(ValueError, check.picture, 4, pixels.tobytes())
        for data in (frames[4][1:], bytearray(frames[4]), frames[4]+b"x"):
            self.assertRaises(ValueError, check.picture, 4, data)

    def test_effects_are_both_required(self):
        check = landmarks.Check("combo", self.clips["combo"])
        base = self.clips["return"][24]
        source = np.frombuffer(base, np.uint8).reshape(180, 320, 3)
        for exposure, blur in (([3, 2], 1), ([1, 1], 9)):
            wrong = views._filter(source, exposure, blur)
            self.assertRaises(ValueError, check.picture, 24, wrong.tobytes())
