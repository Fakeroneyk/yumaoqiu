"""EXP-025A. Check the six source views in memory before encoding."""
import json
from pathlib import Path
import sys
import unittest

import numpy as np
from PIL import ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "exp023"))
import scene
import views


_SHIRT = [245, 169, 43]
_SIDE = [161, 54, 71]
_MASK = [48, 54, 60]
_STILL = [0] * 41
_SHOTS = {
    "cross": ("A", _STILL),
    "return": ("B", [0]*7 + [4, 8, 12, 16, 20] + [24]*8 + [16, 8] + [0]*19),
    "hidden": ("A", [0]*16 + [32]*25),
    "restore": ("B", [0]*16 + [32] + [0]*24),
    "combo": ("B", _STILL),
    "flash": ("A", [0]*7 + [32] + [0]*33),
}


def _people(i):
    step = (-1, 0, 1, 2, 1, 0)[i % 6]
    return [
        dict(x=80+4*i, y=127, shirt=_SHIRT, stride=step),
        dict(x=220-3*i, y=139, shirt=_SHIRT, stride=-step),
        dict(x=27-abs(i % 20 - 10), y=115, shirt=_SIDE, stride=step),
    ]


def _reference(layout, dx, people):
    hall = scene._hall().copy()
    draw = ImageDraw.Draw(hall)
    scene._court(draw, layout == "B")
    for p in people:
        scene._player(draw, p["x"], p["y"], tuple(p["shirt"]), p["stride"])
    return np.array(hall)[48:228, 48-dx:368-dx]


def _filtered(frame):
    # Direct integer sum over the nine columns with clamped indices.
    bright = np.minimum((frame.astype(np.int32)*3 + 1) // 2, 255)
    x = np.arange(320)
    total = sum(bright[:, (x+k).clip(0, 319)] for k in range(-4, 5))
    return ((total+4)//9).astype(np.uint8)


def _image(name, i):
    return np.frombuffer(views.render(name, i), dtype=np.uint8).reshape(180, 320, 3)


class ViewTests(unittest.TestCase):
    def test_reject_unknown_and_non_native_values(self):
        class Name(str):
            pass

        class Number(int):
            pass

        for operation in (views.render, views.describe):
            for bad in ("play", "RETURN", "cross ", Name("cross"), b"cross", None, []):
                with self.subTest(operation=operation, name=bad), self.assertRaises(ValueError):
                    operation(bad, 0)
            for bad in (-1, 41, 0.0, "0", False, True, Number(2), np.int64(4), None):
                with self.subTest(operation=operation, i=bad), self.assertRaises(ValueError):
                    operation("cross", bad)

    def test_every_plan_and_rgb_frame(self):
        for name, (layout, motion) in _SHOTS.items():
            self.assertEqual(len(motion), 41)
            for i, dx in enumerate(motion):
                with self.subTest(name=name, i=i):
                    people = _people(i)
                    covered = name in ("hidden", "restore") and 13 <= i < 20
                    filtered = name == "combo" and 10 <= i < 27
                    plan = views.describe(name, i)
                    self.assertEqual(json.loads(json.dumps(plan, allow_nan=False)), plan)
                    self.assertEqual(plan, dict(
                        layout=layout, dx=dx, players=people, occlusion=_MASK if covered else None,
                        exposure=[3, 2] if filtered else [1, 1], blur=9 if filtered else 1))
                    expected = _reference(layout, dx, people)
                    if filtered:
                        expected = _filtered(expected)
                    if covered:
                        expected[:] = _MASK
                    raw = views.render(name, i)
                    self.assertIs(type(raw), bytes)
                    self.assertEqual(len(raw), 172800)
                    self.assertTrue(raw == expected.tobytes())

    def test_visible_motion_court_and_crossing(self):
        for name, (layout, motion) in _SHOTS.items():
            for i, dx in enumerate(motion):
                if name in ("hidden", "restore") and 13 <= i < 20:
                    continue
                if name == "combo" and 10 <= i < 27:
                    continue
                with self.subTest(name=name, i=i):
                    rgb = _image(name, i)
                    self.assertEqual(rgb[47, 130+dx].tolist(),
                                     [238, 240, 211] if layout == "A" else [35, 140, 109])
                    self.assertEqual(rgb[52, 130+dx].tolist(),
                                     [35, 140, 109] if layout == "A" else [238, 240, 211])
                    if dx:
                        self.assertTrue(rgb[:, :dx].all())
                        self.assertTrue(np.array_equal(rgb[:35, dx:], _image("cross", i)[:35, :-dx]))
                    for n, p in enumerate(_people(i)):
                        if n == 0 and i == 20:
                            self.assertEqual(rgb[108, 160+dx].tolist(), [222, 164, 123])
                        else:
                            self.assertEqual(rgb[p["y"]-19, p["x"]+dx].tolist(), p["shirt"])

    def test_full_mask_and_first_visible_frame(self):
        for i in range(13, 20):
            for name in ("hidden", "restore"):
                self.assertTrue(views.render(name, i) == bytes(_MASK)*57600)
        for i in (12, 20):
            self.assertFalse((_image("restore", i) == _MASK).all())
            dx = 0 if i == 12 else 32
            self.assertTrue(np.array_equal(_image("hidden", i)[:, dx:], _image("cross", i)[:, :320-dx]))

    def test_metadata_cannot_modify_other_players_frames_or_pixels(self):
        original = views.render("hidden", 16)
        plan = views.describe("hidden", 16)
        plan["players"][0]["shirt"][0] = 0
        plan["exposure"][0] = 0
        plan["occlusion"][0] = 0
        self.assertEqual(plan["players"][1]["shirt"], _SHIRT)
        fresh = views.describe("hidden", 16)
        self.assertEqual(fresh["players"], _people(16))
        self.assertEqual(fresh["occlusion"], _MASK)
        self.assertEqual(fresh["exposure"], [1, 1])
        self.assertTrue(original == views.render("hidden", 16))
