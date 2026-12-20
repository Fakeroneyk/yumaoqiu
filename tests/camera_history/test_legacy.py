"""Read actual d10 History pages. No archive, video or desktop access."""
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys
import unittest

_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(_ROOT / "components"), str(_ROOT / "src/core")]
import rl_quality
from rl_camera.intervals import Span
from rl_camera_history.legacy import resolve
from rl_timeline.index import FrameKey, Timeline


_FP = "a"*64
_ARCHIVE = "b"*32
_TB = Fraction(1, 60000)
_ROWS = [(-180, True, None), (-179, False, None), (-178, False, None),
         (10000, True, None), (300000, False, None), (610000, True, 12000)]
_VIDEO = Timeline(_FP, 1, _TB, _ROWS)
_FIRST = _VIDEO.key_at(1)
_CLIP = dict(stream=1, startTicks="1", stopTicks="600001", firstPts="-179", frames=4)
_NEAR = _CLIP | dict(startTicks="2", stopTicks="600002", firstPts="-178", frames=3)
_GOOD = dict(court="good", feet="adjust", far="good", shake="good")


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _append(history, clip, rev, previous=0, restore=0):
    answers = _GOOD.copy()
    if previous and not restore:
        answers = dict(court="adjust" if (rev-2)//3 % 2 else "good",
                       feet="keep", far="keep", shake="keep")
    if clip["frames"] == 1:
        answers["shake"] = "unknown"
    body = dict(fingerprint=_FP, clip=clip, version=previous, answers=answers, restore=restore,
                observed=answers["shake"] == "good" and not restore,
                sample=None if restore else f"{rev:032x}")
    history.append(body, rev)


class LegacyTests(unittest.TestCase):
    def setUp(self):
        self.history = rl_quality.History()
        _append(self.history, _CLIP, 2)
        _append(self.history, _NEAR, 3)
        for rev in range(5, 60, 3):
            _append(self.history, _CLIP, rev, rev-3)
        _append(self.history, _CLIP, 62, 59, 2)
        self.requests = []

    def read(self, archive, body):
        rl_quality.query(body)
        self.assertEqual(archive, _ARCHIVE)
        self.requests.append(body)
        return self.history.page(body, supported=True)

    def test_real_history_all_pages_oldest_latest_restore_and_no_mutation(self):
        pages = [self.history.page(dict(fingerprint=_FP, clip=_CLIP, offset=k), True) for k in (0, 20)]
        self.assertEqual([len(p["rows"]) for p in pages], [20, 1])
        latest = pages[0]["rows"][0]
        self.assertEqual(latest["restore"], 2)
        self.assertEqual(latest["origins"], dict.fromkeys(_GOOD, 2))
        self.assertIsNone(latest["cameraVersion"])
        self.assertIsNone(latest["courtVersion"])
        snapshot = _encode(pages)
        for row in (latest, pages[0]["rows"][1], pages[1]["rows"][0]):
            self.requests.clear()
            span, digest = resolve(_VIDEO, _ARCHIVE, _FIRST, row["version"], self.read)
            self.assertEqual(span, Span.frames(_VIDEO, 1, 5))
            self.assertEqual(digest, hashlib.sha256(_encode(row)).hexdigest())
            self.assertEqual(self.requests, [dict(fingerprint=_FP, clip=_CLIP, offset=k) for k in (0, 20)])
            self.assertEqual(_encode([self.history.page(body, True) for body in self.requests]), snapshot)

    def test_equal_display_milliseconds_cannot_substitute_a_different_clip(self):
        next_frame = _VIDEO.key_at(2)
        self.assertEqual(_VIDEO.display_ms(_FIRST), _VIDEO.display_ms(next_frame))
        self.assertEqual(resolve(_VIDEO, _ARCHIVE, next_frame, 3, self.read)[0], Span.frames(_VIDEO, 2, 5))
        self.assertEqual(self.requests[0]["clip"], _NEAR)
        for first, version in ((_FIRST, 3), (next_frame, 2), (_FIRST, 4), (_FIRST, 63)):
            with self.assertRaises(ValueError):
                resolve(_VIDEO, _ARCHIVE, first, version, self.read)

    def test_short_tail_single_frame_and_exact_ten_second_edge(self):
        clip = dict(stream=1, startTicks="610180", stopTicks="622180", firstPts="610000", frames=1)
        _append(self.history, clip, 66)
        self.assertEqual(resolve(_VIDEO, _ARCHIVE, _VIDEO.key_at(5), 66, self.read)[0],
                         Span(_VIDEO.key_at(5), None))
        self.assertEqual(self.requests[-1]["clip"], clip)
        exact = dict(stream=1, startTicks="10180", stopTicks="610180", firstPts="10000", frames=2)
        _append(self.history, exact, 67)
        result, _ = resolve(_VIDEO, _ARCHIVE, _VIDEO.key_at(3), 67, self.read)
        self.assertEqual(result.stop, _VIDEO.key_at(5))

    def test_invalid_source_and_binding_rejected_before_read(self):
        other = Timeline(_FP, 1, Fraction(1, 1000), _ROWS)
        too_long = Timeline(_FP, 1, _TB, [(0, True, None), (2**63-5, False, 10)])
        inputs = [(None, _ARCHIVE, _FIRST, 2), (other, _ARCHIVE, other.key_at(1), 2),
                  (too_long, _ARCHIVE, too_long.key_at(1), 2)]
        inputs.extend((_VIDEO, _ARCHIVE, k, 2) for k in (
            None, 1, FrameKey(_FP, 0, -179, _TB), FrameKey("f"*64, 1, -179, _TB),
            FrameKey(_FP, 1, -179, Fraction(1, 30000)), FrameKey(_FP, 1, -177, _TB)))
        inputs.extend((_VIDEO, s, _FIRST, 2) for s in ("", _ARCHIVE.upper(), _ARCHIVE+"\n", True))
        inputs.extend((_VIDEO, _ARCHIVE, _FIRST, n) for n in (0, -2, True, 2.0, "2", 10**12))
        for args in inputs:
            with self.subTest(args=args), self.assertRaises(ValueError):
                resolve(*args, self.read)
        self.assertFalse(self.requests)
        with self.assertRaises(ValueError):
            resolve(_VIDEO, _ARCHIVE, _FIRST, 2, None)

    def test_reject_fake_pages_including_after_the_selected_row(self):
        for offset, edit in (
                (0, lambda p: p.update(supported=False)), (0, lambda p: p.update(supported=1)),
                (0, lambda p: p.update(fingerprint="f"*64)), (0, lambda p: p.update(offset=False)),
                (0, lambda p: p.update(total=21.0)), (0, lambda p: p.update(total=10**12)),
                (0, lambda p: p.update(extra=None)), (0, lambda p: p.update(rows=tuple(p["rows"]))),
                (0, lambda p: p["rows"].pop()), (0, lambda p: p["rows"].reverse()),
                (0, lambda p: p["rows"][1].update(version=62)), (20, lambda p: p.update(total=22)),
                (20, lambda p: p.update(offset=0)), (20, lambda p: p["rows"].clear()),
                (20, lambda p: p["rows"][0].update(version=3)),
                (20, lambda p: p["rows"][0].update(previous=1))):
            def bad(archive, body):
                page = self.read(archive, body)
                if body["offset"] == offset:
                    edit(page)
                return page
            with self.subTest(offset=offset, edit=edit), self.assertRaises(ValueError):
                resolve(_VIDEO, _ARCHIVE, _FIRST, 62, bad)

    def test_reject_bad_rows_origins_and_restores(self):
        for index, patch in (
                (0, dict(cameraVersion=0)), (1, dict(courtVersion=3)), (0, dict(version=62.0)),
                (0, dict(extra=True)), (0, dict(clip=_CLIP | dict(stream=True))),
                (0, dict(clip=_CLIP | dict(stopTicks="600002"))), (0, dict(clip=_NEAR)),
                (0, dict(clip=_CLIP | dict(frames=4.0))), (0, dict(clip=_CLIP | dict(firstPts="-0179"))),
                (0, dict(restore=3)), (0, dict(restore=59)), (0, dict(restore=True)),
                (0, dict(answers=_GOOD | dict(feet="good"))), (0, dict(observed=True)),
                (0, dict(origins=dict.fromkeys(_GOOD, 5))), (1, dict(observed=0)),
                (1, dict(origins=dict.fromkeys(_GOOD, 2))), (1, dict(answers=_GOOD)),
                (1, dict(answers=_GOOD | dict(shake="keep"))), (1, dict(answers={})),
                (1, dict(origins=dict.fromkeys(_GOOD, True))), (1, dict(previous=56.0))):
            def bad(archive, body):
                page = self.read(archive, body)
                if body["offset"] == 0:
                    page["rows"][index].update(patch)
                return page
            with self.subTest(index=index, patch=patch), self.assertRaises(ValueError):
                resolve(_VIDEO, _ARCHIVE, _FIRST, 62, bad)
