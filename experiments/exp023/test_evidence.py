"""EXP-023A fixture failures, including self-consistent wrong RGB sequences."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "components"), str(HERE.parents[1] / "src/core")]
import evidence
import reference
import scene


def sequence(case):
    return tuple(scene.render(case, i) for i in range(24))


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = sequence("play")
        cls.flash = sequence("flash")
        cls.pan = sequence("pan")

    def test_identity(self):
        for case in reference.CASES:
            raw = sequence(reference.plan(case)["source"])
            rows = evidence.verify(case, raw, raw, self.base)
            self.assertEqual(len(rows), 24)
            for i, row in enumerate(rows):
                self.assertEqual(row["mae_milli"], 0)
                self.assertEqual(row["nearest"], i if case != "repeat" else 0)

    def test_dropped_flash_despite_rehash(self):
        swapped = list(self.flash)
        swapped[7], swapped[8] = swapped[8], swapped[7]
        for frames in (self.base, tuple(swapped), self.flash[:-1]):
            with self.assertRaises(ValueError):
                evidence.verify("flash", frames, frames, self.base)
            with self.assertRaises(ValueError):
                evidence.verify("flash", self.flash, frames, self.base)

    def test_duplicated_or_one_tick_late_pan(self):
        for i in (6, 12, 16):
            shifted = self.pan[:i] + self.pan[i-1:i] + self.pan[i+1:]
            with self.assertRaises(ValueError):
                evidence.verify("pan", shifted, shifted, self.base)
            with self.assertRaises(ValueError):
                evidence.verify("pan", self.pan, shifted, self.base)

    def test_unrelated_changes(self):
        for case in ("lines", "occlusion", "fade", "side", "zoom", "roll", "light"):
            with self.assertRaises(ValueError):
                evidence.verify(case, self.base, self.base, self.base)

    def test_wrong_local_geometry_with_matching_digests(self):
        import numpy as np
        for case, begin, end, x in (("occlusion", 8, 16, 130), ("lines", 12, 24, 130),
                                    ("side", 0, 24, 290)):
            frames = list(self.base)
            for i in range(begin, end):
                data = np.frombuffer(frames[i], dtype=np.uint8).reshape(180, 320, 3).copy()
                data[85:97, x:x+12] = 255
                frames[i] = data.tobytes()
            with self.subTest(case=case), self.assertRaises(ValueError):
                evidence.verify(case, frames, frames, self.base)
        frozen = np.frombuffer(scene.render("side", 0), dtype=np.uint8).reshape(180, 320, 3)
        frames = []
        for original in self.base:
            data = np.frombuffer(original, dtype=np.uint8).reshape(180, 320, 3).copy()
            data[:, 282:] = frozen[:, 282:]
            frames.append(data.tobytes())
        with self.assertRaises(ValueError):
            evidence.verify("side", frames, frames, self.base)

    def test_partial_loss_after_compression(self):
        import numpy as np
        for case, i, x0, x1, y0, y1 in (("lines", 12, 108, 212, 46, 55),
                                       ("occlusion", 8, 207, 236, 107, 156),
                                       ("flash", 7, 0, 320, 0, 35)):
            raw = sequence(case)
            data = np.frombuffer(raw[i], np.uint8).reshape(180, 320, 3).copy()
            base = np.frombuffer(self.base[i], np.uint8).reshape(180, 320, 3)
            data[y0:y1, x0:x1] = base[y0:y1, x0:x1]
            decoded = raw[:i] + (data.tobytes(),) + raw[i+1:]
            with self.subTest(case=case), self.assertRaises(ValueError):
                evidence.verify(case, raw, decoded, self.base)

    def test_auto_rotation(self):
        raw = reference.markers()
        turned = reference.display(raw, "90")[2]
        self.assertEqual(evidence.shown("marks90", raw, turned), turned)
        self.assertEqual(evidence.shown("marks", raw, None), raw)
        for bad in (None, raw, reference.display(raw, "180")[2], reference.display(raw, "270")[2]):
            with self.assertRaises(ValueError):
                evidence.shown("marks90", raw, bad)

    def test_orientation_is_per_frame(self):
        for frame in self.flash:
            upright = reference.display(frame, "90")[2]
            self.assertEqual(evidence.shown("rot90", frame, upright), upright)
            with self.assertRaises(ValueError):
                evidence.shown("rot90", frame, frame)
