"""Synthetic PCM oracles for the sample-window audio probe. No audio devices."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import markers


def stereo(pcm):
    return np.frombuffer(pcm, dtype="<i2").reshape(-1, 2)


class Markers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rate = 48000
        cls.ref = markers.signal(cls.rate, 2)
        cls.source = stereo(cls.ref)
        cls.start = cls.rate
        cls.frames = 8 * 2048
        cls.good = cls.source[cls.start:cls.start + cls.frames]

    def evaluate(self, data, expected=None, *, accept=False, reference=None):
        result = markers.match(self.ref if reference is None else reference, data.tobytes(),
                               self.rate, self.start if expected is None else expected)
        self.assertEqual(markers.passed(result), accept, result)
        self.assertEqual(not result["errors"], accept)
        self.assertEqual(len(result["channels"]), 2)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        return result["channels"]

    def test_reproducible_distinct_band_limited(self):
        fixed = {44100: "3f587acce0ccb2c3292c8284f75acae49ca98b2fca021285255be097ad9c3a6b",
                 48000: "e385fb3af18df9081229ffc02dfb4b9d13b35dc252c263e5039209652341aa15"}
        for rate, digest in fixed.items():
            with self.subTest(rate=rate):
                data = markers.signal(rate, 2)
                self.assertEqual(sha256(data).hexdigest(), digest)
                self.assertEqual(len(data), rate * 8)
                self.assertEqual(data[:rate * 5], markers.signal(rate, 1.25))
                samples = stereo(data)
                freq = np.fft.rfftfreq(len(samples), 1 / rate)
                for channel in samples.T:
                    self.assertLess(np.max(abs(channel.astype(float))), .26 * 32768)
                    self.assertGreater(channel.std(), .04 * 32768)
                    power = abs(np.fft.rfft(channel)) ** 2
                    self.assertGreater(power[(freq > 350) & (freq < 6000)].sum() / power.sum(), .99)
                self.assertLess(abs(np.corrcoef(samples.T)[0, 1]), .04)

    def test_crop_edges_and_exact_minimum(self):
        for rate in (44100, 48000):
            reference = markers.signal(rate, 2)
            for start in (0, 1117, 2 * rate - rate // 4):
                with self.subTest(rate=rate, start=start):
                    actual = reference[4 * start:4 * start + rate]
                    result = markers.match(reference, actual, rate, start)
                    self.assertTrue(markers.passed(result), result)
                    self.assertEqual(result["frames"], rate // 4)
                    for item in result["channels"]:
                        self.assertEqual(item["source"], start)
                        self.assertAlmostEqual(item["match"], 1.0)
                        self.assertLess(item["swapped"], .2)
                        self.assertLess(item["shifted"], .2)
                        self.assertEqual(len(item["blocks"]), 4)

    def test_gain_noise_and_quantization(self):
        noise = np.random.default_rng(5).integers(-100, 101, self.good.shape)
        actual = np.rint((self.good * .8 + noise) / 8).astype("<i2") * 8
        rows = self.evaluate(actual, self.start + 1920, accept=True)
        self.assertEqual([r["deltaMs"] for r in rows], [-40.0, -40.0])
        self.assertTrue(all(r["match"] > .99 for r in rows))

    def test_signed_delay_and_search_boundaries(self):
        for sign in (-1, 1):
            for ms in (70, 150, 250):
                with self.subTest(ms=ms, sign=sign):
                    rows = self.evaluate(self.good, self.start - sign * 48 * ms, accept=ms == 70)
                    self.assertEqual([r["deltaMs"] for r in rows], [ms * sign] * 2)
            self.evaluate(self.good, self.start + sign * (48 * 70 + 1))
            self.evaluate(self.good, self.start + sign * (48 * 250 + 1))
            # Even a 40 ms pre-existing offset cannot mask a further 150 ms jump.
            self.evaluate(self.good, self.start + sign * (48 * 150 - 48 * 40))

    def test_stereo_skew(self):
        for skew in (-5, -4, 4, 5):
            actual = self.good.copy()
            s = self.start + skew
            actual[:, 1] = self.source[s:s+self.frames, 1]
            rows = self.evaluate(actual, accept=abs(skew) == 4)
            self.assertEqual(rows[1]["source"] - rows[0]["source"], skew)

    def test_channel_identity_and_polarity(self):
        rows = self.evaluate(self.good[:, ::-1])
        self.assertGreater(min(r["swapped"] for r in rows), .9999)
        self.evaluate(self.good[:, [0, 0]])
        self.evaluate(self.good[:, [1, 1]])
        rows = self.evaluate(-self.good)
        self.assertLess(max(r["match"] for r in rows), -.9999)
        reversed_left = self.good.copy()
        reversed_left[:, 0] *= -1
        self.evaluate(reversed_left)

    def test_silence_and_invalid_level(self):
        self.evaluate(np.zeros_like(self.good))
        self.evaluate(self.good // 50)
        self.evaluate(self.good * 4)
        left_only = self.good.copy()
        left_only[:, 1] = 0
        self.evaluate(left_only)
        self.evaluate(self.good, reference=bytes(len(self.ref)))

    def test_discontinuity_and_repeated_blocks(self):
        for size in (128, 2048):
            with self.subTest(size=size):
                self.evaluate(np.concatenate((self.good[:2048], self.good[2048+size:])))
                self.evaluate(np.concatenate((self.good[:2048], self.good[2048-size:])))
                for offset in (0, 3971, self.frames - size):
                    damaged = self.good.copy()
                    damaged[offset:offset+size] = 0
                    self.evaluate(damaged)
                repeated = self.good.copy()
                repeated[2048:2048+size] = repeated[2048-size:2048]
                self.evaluate(repeated)

    def test_ambiguous_reference_is_rejected(self):
        # A periodic signal can give an apparently perfect on-time score.
        reference = np.tile(self.good[:7200], (15, 1))
        data = reference[self.start:self.start+self.frames]
        rows = self.evaluate(data, reference=reference.tobytes())
        self.assertGreater(min(r["shifted"] for r in rows), .9999)
        # Identical left and right channels make a swap untestable.
        reference = self.source[:, [0, 0]]
        self.evaluate(self.good[:, [0, 0]], reference=reference.tobytes())

    def test_isolated_128_frame_errors_in_every_quarter(self):
        for start in (0, 4896, 11520, self.frames - 128):
            part = slice(start, start + 128)
            copied = 128 if start == 0 else start - 128
            for wrong in (self.good[copied:copied+128], self.good[part, ::-1], -self.good[part]):
                changed = self.good.copy()
                changed[part] = wrong
                rows = self.evaluate(changed)
                for lane, row in enumerate(rows):
                    self.assertGreater(row["match"], .90)
                    # The 0.20 control gate is for full-length wrong-channel
                    # and wrong-time comparisons. Compute the exact local
                    # minimum independently over every overlapping quantum.
                    lo = max(0, start - 127)
                    hi = min(start + 128, self.frames - 127)
                    local = []
                    for i in range(lo, hi):
                        x = self.good[i:i+128, lane].astype(float)
                        y = changed[i:i+128, lane].astype(float)
                        local.append((x @ y) / (np.linalg.norm(x) * np.linalg.norm(y)))
                    self.assertAlmostEqual(row["weakest"], min(local), places=10)
                    self.assertEqual(row["weakestAt"], lo + np.argmin(local))
                    self.assertLess(row["weakest"], .90)
                    self.assertLess(row["swapped"], .20)
                    self.assertLess(row["shifted"], .20)

    def test_arguments_and_missing_control(self):
        for args in [(32000, 2), (48000., 2), (44100, 0), (44100, -1), (48000, True),
                     (44100, float("nan")), (44100, float("inf"))]:
            with self.assertRaises(ValueError):
                markers.signal(*args)
        actual = self.good.tobytes()
        for args in [(self.ref, actual, self.rate, False), (self.ref, actual, self.rate, -1),
                     (self.ref, actual, self.rate, 1.), (self.ref, actual, 24000, 90),
                     (actual[:-4], actual, self.rate, 0), (actual, actual[:-1], self.rate, 0),
                     (self.ref, actual[:47996], self.rate, 0), (self.ref, actual, self.rate, 200000)]:
            with self.assertRaises(ValueError):
                markers.match(*args)
        self.evaluate(self.good, 0, reference=actual)

    def test_all_gates_are_enforced(self):
        for field, value in [("match", .9), ("swapped", .2), ("shifted", .2), ("peak", 0),
                             ("match", float("nan")), ("blocks", [])]:
            result = markers.match(self.ref, self.good.tobytes(), self.rate, self.start)
            result["channels"][1][field] = value
            self.assertFalse(markers.passed(result), field)

    def test_invalid_telemetry_is_not_evidence(self):
        original = markers.match(self.ref, self.good.tobytes(), self.rate, self.start)
        for key, value in [("frames", 0), ("expected", 48000.), ("errors", None),
                           ("channels", []), ("rate", 8000)]:
            self.assertFalse(markers.passed(original | {key: value}), key)
        for field, value in [("match", True), ("shifted", False), ("deltaMs", float("inf")),
                             ("weakestAt", -1), ("source", float(self.start)), ("weakest", True)]:
            result = deepcopy(original)
            result["channels"][1][field] = value
            self.assertFalse(markers.passed(result), field)
        for key, value in [("source", self.start + 5), ("source", float("nan")),
                           ("match", True), ("offset", 128)]:
            result = deepcopy(original)
            result["channels"][0]["blocks"][-1][key] = value
            self.assertFalse(markers.passed(result), key)
        for key in original["channels"][0]:
            result = deepcopy(original)
            del result["channels"][0][key]
            self.assertFalse(markers.passed(result), key)


if __name__ == "__main__":
    unittest.main(verbosity=2)
