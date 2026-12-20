"""Independent in-memory cases. No clip generation or media access."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

from detector import CONFIG, compare


def scene(seed, size=(195, 291)):
    rng = np.random.default_rng(seed)
    height, width = size
    canvas = np.full((height, width, 3), (35, 89, 73), np.uint8)
    for _ in range(200):
        x, y = rng.integers((width, height))
        w, h = rng.integers(2, 31, 2)
        canvas[y:y+h, x:x+w] = rng.integers(20, 172, 3)
    return canvas


def transform(image, angle=0, scale=1):
    height, width = image.shape[:2]
    y, x = np.indices((height, width))
    z = (x - width / 2) + (y - height / 2) * 1j
    z *= np.exp(-1j * np.deg2rad(angle)) / scale
    x = np.clip(np.rint(z.real + width / 2).astype(int), 0, width - 1)
    y = np.clip(np.rint(z.imag + height / 2).astype(int), 0, height - 1)
    return image[y, x]


def sparse(rng):
    """Fewer anchors and fine segments in arbitrary directions."""
    y, x = np.indices((205, 346))
    canvas = np.full((*x.shape, 3), (42, 96, 63), np.uint8)
    for _ in range(55):
        u, v = rng.integers(x.shape[::-1])
        i, j = rng.integers([2, 2], [9, 12])
        canvas[v:v+i, u:u+j] = rng.integers([30, 30, 15], [161, 151, 155])
    for _ in range(5):
        u, v, p, q = rng.random(4) * (x.shape[::-1] * 2)
        dx, dy = p - u, q - v
        t = ((x-u)*dx + (y-v)*dy) / (dx*dx + dy*dy)
        mask = (t >= 0) & (t <= 1) & (np.hypot(x-u-t*dx, y-v-t*dy) < 1.6)
        canvas[mask] = 223
    return canvas


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.a = scene(4)
        self.b = scene(21)

    def expect(self, a, b, kind):
        result = compare(a, b)
        self.assertEqual(result["kind"], kind, result)
        self.assertEqual(set(result), {"kind", "reason", "confidence", "features", "refine"})
        self.assertRegex(result["reason"], r"^[A-Za-z0-9_.-]{1,80}$")
        self.assertIs(type(result["confidence"]), int)
        self.assertTrue(0 <= result["confidence"] <= 1000)
        self.assertIs(type(result["refine"]), bool)
        if kind not in ("none", "unknown"):
            self.assertTrue(result["refine"])
        self.assertGreaterEqual(len(result["features"]), 5)
        for key, number in result["features"].items():
            self.assertRegex(key, r"^[A-Za-z0-9_.-]{1,80}$")
            self.assertIs(type(number), int)
        json.dumps(result, allow_nan=False)

    def test_contract(self):
        self.assertIn("version", CONFIG)
        json.dumps(CONFIG, allow_nan=False)
        for invalid in (None, 0, [], self.a.astype(float), self.a[:, :, 0],
                        self.a[:, :, :2], self.a[:-1]):
            with self.assertRaises((ValueError, TypeError)):
                compare(self.a, invalid)
            with self.assertRaises((ValueError, TypeError)):
                compare(invalid, self.a)
        for small in (self.a[:127], self.a[:, :127]):
            with self.assertRaises(ValueError):
                compare(small, small)

    def test_no_structure(self):
        empty = np.zeros_like(self.a)
        self.expect(empty, empty, "unknown")
        self.expect(empty, empty + 80, "unknown")

    def test_repeated_read_only(self):
        a = self.a[:128, :128, ::-1]
        a.setflags(write=False)
        self.expect(a, a, "none")

    def test_exposure_and_local_motion(self):
        for gain, offset in ((0.73, 0), (1, 49), (1.42, 18)):
            changed = np.clip(self.a * gain + offset, 0, 255).astype(np.uint8)
            changed[42:87, 57:83] = [251, 240, 0]
            self.expect(self.a, changed, "none")

    def test_moving_foreground_and_noise(self):
        rng = np.random.default_rng(21)
        b = np.clip(self.a + rng.integers(-7, 8, self.a.shape), 0, 255).astype(np.uint8)
        self.a[54:117, 61:77] = 240
        b[54:117, 88:104] = 240
        self.expect(self.a, b, "none")

    def test_obstruction_boundaries(self):
        b = self.a.copy()
        b[31:165, 81:230] = (50, 36, 33)
        self.expect(self.a, b, "occlusion")
        self.expect(b, self.a, "occlusion")
        self.expect(self.a, np.zeros_like(self.a), "occlusion")

    def test_line(self):
        y, x = np.indices(self.a.shape[:2])
        b = self.a.copy()
        b[(np.abs(y - .37 * x - 36) < 1.4) & (x < 231)] = 225
        self.expect(self.a, b, "lines")
        self.expect(np.rot90(b), np.rot90(self.a), "lines")

    def test_new_view_with_and_without_exposure(self):
        self.expect(self.a, self.b, "cut")
        self.expect(self.b, self.a, "cut")
        self.expect(self.b, self.a + 44, "cut")

    def test_partial_occlusion_surrounded_by_texture(self):
        b = self.a.copy()
        b[60:147, 50:192] = 28
        self.expect(self.a, b, "occlusion")
        self.expect(b, self.a, "occlusion")

    def test_sharp_change_and_local_movement(self):
        b = transform(self.a, scale=.85)
        b[33:95, 175:199] = (211, 160, 99)
        self.expect(self.a, b, "zoom")

    def test_wide_strip(self):
        a = np.broadcast_to(self.a[:128, :1], (128, 4096, 3))
        self.expect(a, a, "unknown")

    def test_sparse(self):
        rng = np.random.default_rng(88)
        a, b = sparse(rng), sparse(rng)
        hidden = a.copy()
        hidden[36:146, 88:232] = [64, 35, 24]
        line = a.copy()
        line[:, 135:137] = 243
        cases = [
            ("pan", np.roll(a, 1, 1)), ("pan", np.roll(a, -3, 0)),
            ("zoom", transform(a, scale=1.09)), ("roll", transform(a, angle=-4)),
            ("cut", b), ("fade", (a*.9+b*.1).astype(np.uint8)), ("lines", line),
            ("none", np.clip(a*1.2+35, 0, 255).astype(np.uint8)), ("none", a),
            ("occlusion", hidden),
        ]
        for kind, image in cases:
            with self.subTest(kind=kind, noise=False):
                self.expect(a, image, kind)
            foreground = image.copy()
            foreground[40:95, 95:111] = 144
            h, w = a.shape[:2]
            noise = rng.normal(size=((h+7)//8, (w+7)//8, 3)) * 3
            noisy = foreground + noise.repeat(8, 0).repeat(8, 1)[:h, :w]
            with self.subTest(kind=kind, noise=True):
                self.expect(a, np.clip(noisy, 0, 255).astype(np.uint8), kind)

    def test_no_open_after_import(self):
        # np.unique can import modules lazily, including on the first positive
        # line vote. Install the guard in a fresh interpreter for this case.
        code = """
import sys
sys.path.insert(0, '.')
import detector
import numpy as np
def guard(event, args):
    if event == 'open':
        raise RuntimeError('unexpected I/O')
sys.addaudithook(guard)
y, x = np.indices((173, 229))
a = np.repeat(((x//13 + y//13) % 2 * 78 + 38)[:, :, None], 3, 2).astype(np.uint8)
b = a.copy()
b[:, 45:48] = 225
print(detector.compare(a, b)['kind'])
"""
        run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-W", "error",
                              "-c", code], capture_output=True, text=True, timeout=15,
                             cwd=Path(__file__).resolve().parent)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip(), "lines")

    def test_dissolve(self):
        for alpha in (0, .45, .9):
            def blend(t):
                return ((1 - t) * self.a + t * self.b).astype(np.uint8)
            self.expect(blend(alpha), blend(alpha + .1), "fade")

    def test_translation(self):
        for shift in ((0, 1), (2, -4), (-7, 0)):
            self.expect(self.a, np.roll(self.a, shift, (0, 1)), "pan")

    def test_zoom(self):
        for scale in (1.04, 1.15, .91):
            self.expect(self.a, transform(self.a, scale=scale), "zoom")

    def test_rotation(self):
        for angle in (-3, 6):
            self.expect(self.a, transform(self.a, angle=angle), "roll")

    def test_large_image(self):
        image = self.a.repeat(4, axis=0).repeat(4, axis=1)
        self.expect(image, np.roll(image, -8, axis=1), "pan")
