"""Pre-encoding checks for EXP-023A. No user files or subprocesses."""
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "components"), str(HERE.parents[1] / "src/core")]
from rl_timeline.index import Timeline
from rl_timeline.reader import Picture
import reference as ref


class Reference(unittest.TestCase):
    def test_matrix(self):
        self.assertEqual(len(set(ref.CASES)), 15)
        self.assertEqual(set(ref.CONTROLS), {"marks", "marks90"})
        self.assertTrue(set(ref.CONTROLS).isdisjoint(ref.CASES))
        for name in ref.CASES:
            entry = ref.plan(name)
            self.assertEqual(len(entry["pts"]), 24)
            self.assertEqual(entry["rotation"], "90" if name == "rot90" else "0")
            self.assertEqual(entry["qp"], 39 if name == "noise" else 10)
            self.assertEqual(entry["cuts"], [7, 8] if name in ("flash", "vfr", "rot90")
                             else [12] if name == "cut" else [])
            self.assertEqual(entry["lines"], [12] if name == "lines" else [])
            self.assertEqual(entry["pan"], [[6, 16]] if name == "pan" else [])
            self.assertEqual(entry["occlusion"], [[8, 16]] if name == "occlusion" else [])
            self.assertEqual(entry["fade"], [[6, 16]] if name == "fade" else [])
            for label in ("zoom", "roll"):
                self.assertEqual(entry[label], [12] if name == label else [])
        self.assertEqual(ref.plan("pan")["dx"], [0] * 6 + list(range(2, 22, 2)) + [22] * 8)
        for name in (False, None, [], "..", "PLAY", "0", 0, "flash.mp4"):
            with self.assertRaises(ValueError):
                ref.plan(name)

    def test_clocks(self):
        for name, start, steps, end in (("flash", 0, [5000] * 23, 120000),
                                        ("vfr", 9000, [6000, 4000] * 11 + [6000], 130000)):
            pts = [start]
            for delta in steps:
                pts.append(pts[-1] + delta)
            p = ref.plan(name)
            self.assertEqual(p["pts"], pts)
            self.assertEqual(p["stop"], end)
            self.assertEqual(p["pts"][7:9], [45000, 49000] if start else [35000, 40000])
            self.assertEqual(p["stop"] - pts[-1], 5000)

    def test_rotation_and_markers(self):
        raw = ref.markers()
        self.assertEqual(ref.colors(raw, 320, 180), "RGBW")
        for rotation, order in zip(("0", "90", "180", "270"), ("RGBW", "GBWR", "BWRG", "WRGB")):
            width, height, data = ref.display(raw, rotation)
            self.assertEqual(ref.colors(data, width, height), order)
            self.assertEqual((width, height), (320, 180) if rotation in ("0", "180") else (180, 320))
        for rotation in (True, 90, "45", "unknown", None):
            with self.assertRaises(ValueError):
                ref.display(raw, rotation)
        for bad in (raw[1:], raw + b"!", bytearray(raw)):
            with self.assertRaises(ValueError):
                ref.display(bad, "0")

    def test_non_symmetric_coordinates(self):
        data = bytearray(320 * 180 * 3)
        for x, y, pixel in ((0, 179, b"red"), (239, 56, b"rgb"), (319, 0, b"odd")):
            i = 3 * (y * 320 + x)
            data[i:i + 3] = pixel
            w, h, moved = ref.display(bytes(data), "90")
            j = 3 * ((319 - x) * 180 + y)
            self.assertEqual(moved[j:j + 3], pixel)

    def test_index(self):
        fp = "c" * 64
        p = ref.plan("vfr")
        rows = [(n, True, 5000) for n in p["pts"]]
        tb = Fraction(1, 60000)
        index = Timeline(fp, 0, tb, rows)
        ref.check_axis("vfr", fp, index)
        for other in (Timeline("a" * 64, 0, tb, rows), Timeline(fp, 2, tb, rows),
                      Timeline(fp, 0, 2 * tb, rows), Timeline(fp, 0, tb, rows[1:]),
                      Timeline(fp, 0, tb, rows[:-1] + [(125000, True, 5001)]),
                      Timeline(fp, 0, tb, rows[:7] + [(45001, True, 5000)] + rows[8:])):
            with self.assertRaises(ValueError):
                ref.check_axis("vfr", fp, other)
        with self.assertRaises(ValueError):
            ref.check_axis("flash", fp, index)

    def test_random_access_is_required_on_every_frame(self):
        fp = "0" * 64
        bad = Timeline(fp, 0, Fraction(1, 60000), [(i*5000, i == 0, 5000) for i in range(24)])
        with self.assertRaises(ValueError):
            ref.check_axis("play", fp, bad)

    def test_control_must_be_bytes(self):
        key = Timeline("4" * 64, 0, Fraction(1, 60000), [(0, True, 5000)]).key_at(0)
        raw = ref.markers()
        with self.assertRaises(ValueError):
            ref.check_picture(Picture(key, 320, 180, raw), key, bytearray(raw))

    def test_picture(self):
        axis = Timeline("e" * 64, 0, Fraction(1, 60000), [(0, True, 5000)])
        key = axis.key_at(0)
        raw = ref.markers()
        frame = Picture(key, 320, 180, raw)
        ref.check_picture(frame, key, raw)
        for bad in (replace(frame, key=replace(key, pts=1)), replace(frame, width=320.0),
                    replace(frame, height=181), replace(frame, rgb24=bytearray(raw)),
                    replace(frame, rgb24=raw[1:]), replace(frame, rgb24=raw[::-1])):
            with self.assertRaises(ValueError):
                ref.check_picture(bad, key, raw)
