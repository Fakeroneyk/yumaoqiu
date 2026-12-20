"""TEST-229. In-memory source frames, no files, experiment imports or labels."""
from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / folder) for folder in ("components", "src/core")]

from rl_camera import detector, photometry, similarity
from rl_camera.intervals import Level, Span, partition
from rl_camera_history import changes
from rl_timeline.index import Timeline
from rl_timeline.reader import Picture


def timeline(count):
    return Timeline("d3"*32, 2, Fraction(1, 60000),
                    [(i*i*137-2000, i == 0, 2001) for i in range(count)])


def texture(seed):
    grid = np.random.default_rng(seed).integers(20, 197, size=(32, 48, 3), dtype=np.uint8)
    return grid.repeat(4, 0).repeat(4, 1)


def picture(video, index, image):
    h, w, _ = image.shape
    return Picture(video.key_at(index), w, h, image.tobytes())


def scan(*images, rotation=0):
    video = timeline(len(images))
    work = detector.Detector(video, rotation)
    raw = [work.push(picture(video, i, image)) for i, image in enumerate(images)]
    if raw[0] is not None:
        raise AssertionError("first frame has no pair")
    return video, raw[1:], work.finish()


class FrameChanges(unittest.TestCase):
    def test_cut_back_at_last_frame_and_rescan_preserves_manual_choice(self):
        left, right = texture(11), texture(53)
        video, pairs, action = scan(left, right, left)
        self.assertEqual([p["kind"] for p in pairs], ["cut", "cut"])
        self.assertEqual(action, scan(left, right, left)[2])
        self.assertIs(type(action), changes.Scan)
        self.assertEqual(changes.load(video, changes.dump(video, action)), action)
        self.assertEqual(len(action.parameters), 64)
        self.assertIs(action.level, Level.NORMAL)
        self.assertEqual(action.evidence.scans, (Span.frames(video, 0, 3),))
        self.assertFalse(action.evidence.stable)
        first, second = action.evidence.opinions
        self.assertNotEqual(first.event, second.event)
        for i, opinion in enumerate((first, second), 1):
            self.assertEqual(opinion.scope.bounds(video), (i, i+1))
            self.assertEqual(opinion.cut, video.key_at(i))
        manual = replace(first, level=Level.MANUAL, cut=None, reason="dismiss")
        e = replace(action.evidence, opinions=(manual, first, second))
        chart = partition(video, e)
        self.assertFalse(chart.at(video.key_at(1)).cuts)
        self.assertEqual(chart.at(video.key_at(2)).cuts, ("cut",))

    def test_brightness_change_without_motion_does_not_confirm_stability(self):
        left = texture(19)
        brighter = left + np.uint8(37)
        _, pairs, action = scan(left, left, brighter, left)
        self.assertEqual([p["kind"] for p in pairs], ["none"]*3)
        self.assertGreater(pairs[1]["features"]["exposure_bias"], 30)
        self.assertFalse(action.evidence.opinions or action.evidence.stable)

    def test_translation_and_display_transform_once(self):
        image = texture(29)
        moved = np.roll(image, 5, axis=1)
        for n in range(4):
            with self.subTest(turn=n):
                video, pairs, action = scan(image, moved, rotation=n*90)
                raw, = pairs
                self.assertEqual(raw["kind"], "pan")
                self.assertEqual(raw, photometry.compare(np.rot90(image, n), np.rot90(moved, n)))
                json.dumps(raw, allow_nan=False)
                risk, = action.evidence.risks
                self.assertEqual(risk.reason, "motion")
                self.assertEqual(risk.span.bounds(video), (0, 2))
                self.assertFalse(action.evidence.stable or action.evidence.opinions)

    def test_loss_of_texture_and_return_are_unresolved(self):
        image = texture(39)
        blank = np.zeros_like(image)
        video, pairs, action = scan(image, blank, blank, image)
        self.assertEqual([p["kind"] for p in pairs], ["occlusion", "unknown", "occlusion"])
        self.assertEqual([r.reason for r in action.evidence.risks],
                         ["occlusion", "uncertain", "occlusion"])
        self.assertEqual([r.span.bounds(video) for r in action.evidence.risks],
                         [(0, 2), (1, 3), (2, 4)])
        self.assertFalse(action.evidence.stable or action.evidence.opinions)

    def test_untrusted_input_poisoning_never_completes(self):
        video = timeline(2)
        one = picture(video, 0, texture(51))
        two = picture(video, 1, texture(52))
        for error in (one, replace(two, key=replace(two.key, stream=0)),
                      replace(two, height=127), replace(two, rgb24=two.rgb24[:-3]),
                      replace(two, width=128, height=192), replace(two, width=True),
                      replace(two, width=8192, height=8192), replace(two, rgb24=bytearray(two.rgb24))):
            work = detector.Detector(video, 0)
            work.push(one)
            with self.assertRaises(ValueError):
                work.push(error)
            with self.assertRaises(ValueError):
                work.push(two)
            with self.assertRaises(ValueError):
                work.finish()

    def test_short_extra_and_replayed_streams(self):
        video = timeline(2)
        for turn in (-90, 360, 12, True, 0.0):
            with self.assertRaises(ValueError):
                detector.Detector(video, turn)
        one = picture(video, 0, texture(2))
        two = picture(video, 1, texture(3))
        partial = detector.Detector(video, 0)
        partial.push(one)
        with self.assertRaises(ValueError):
            partial.finish()
        for replay in (False, True):
            work = detector.Detector(video, 0)
            work.push(one)
            work.push(two)
            if replay:
                work.finish()
            with self.assertRaises(ValueError):
                work.push(two)
            with self.assertRaises(ValueError):
                work.finish()

    def test_overflow_rejects_without_truncation(self):
        video = timeline(2)
        work = detector.Detector(video, 0)
        work.push(picture(video, 0, texture(3)))
        work.push(picture(video, 1, texture(11)))
        with patch.object(detector, "_LIMIT", 64), self.assertRaisesRegex(ValueError, "too large"):
            work.finish()
        with self.assertRaises(ValueError):
            work.finish()

    def test_exposure_and_blur_are_uncertain_in_either_direction(self):
        image = texture(128)
        blurred = sum(np.roll(image.astype(int), i, axis=1) for i in range(-3, 4)) // 7
        flash = np.clip(1.4 * blurred, 0, 255).astype(np.uint8)
        for left, right in ((image, flash), (flash, image)):
            self.assertEqual(similarity.compare(left, right)["kind"], "cut")
            _, pairs, action = scan(left, right)
            self.assertEqual(pairs[0]["reason"], "photometric_conflict")
            self.assertEqual(pairs[0]["confidence"], 0)
            self.assertFalse(action.evidence.opinions)
            risk, = action.evidence.risks
            self.assertEqual(risk.reason, "uncertain")

    def test_changed_ridge_and_dissolve_are_review_risks(self):
        image = texture(128)
        line = image.copy()
        line[:, 74:77] = 255
        blend = np.rint(texture(2)*.85 + texture(73)*.15).astype(np.uint8)
        for left, right, kind in ((image, line, "lines"), (texture(2), blend, "fade")):
            _, pairs, action = scan(left, right)
            self.assertEqual(pairs[0]["kind"], kind)
            self.assertEqual(action.evidence.risks[0].reason, kind)
            self.assertFalse(action.evidence.opinions or action.evidence.stable)

    def test_portrait_source_and_mutated_pair_report(self):
        video = timeline(2)
        work = detector.Detector(video, 270)
        work.push(picture(video, 0, np.rot90(texture(11))))
        row = work.push(picture(video, 1, np.rot90(texture(53))))
        self.assertEqual(row["kind"], "cut")
        row["kind"] = "none"
        row["features"].clear()
        result = work.finish()
        self.assertEqual(result.evidence.opinions[0].cut, video.key_at(1))
        self.assertIsNone(work._previous)

    def test_single_frame_and_discarded_partial(self):
        image = texture(19)
        video, pairs, action = scan(image)
        self.assertEqual(pairs, [])
        self.assertEqual(action.evidence.scans, (Span.frames(video, 0, 1),))
        self.assertFalse(action.evidence.stable or action.evidence.opinions or action.evidence.risks)
        work = detector.Detector(video, 0)
        work.push(picture(video, 0, image))
        work.close()
        self.assertIsNone(work._previous)
        with self.assertRaises(ValueError):
            work.finish()

    def test_stream_overflow_and_unknown_output_abort_before_more_frames(self):
        video = timeline(3)
        image = texture(28)
        for context in (patch.object(detector, "_LIMIT", 32),
                        patch.object(photometry, "compare", return_value={"kind": "unregistered"})):
            work = detector.Detector(video, 0)
            work.push(picture(video, 0, image))
            work.push(picture(video, 1, texture(85)))
            with context, self.assertRaises(ValueError):
                work.push(picture(video, 2, image))
            self.assertIsNone(work._previous)
            with self.assertRaises(ValueError):
                work.finish()
