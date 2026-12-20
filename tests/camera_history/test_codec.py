"""In-memory tests for the source-bound camera event payloads."""
from dataclasses import replace
from fractions import Fraction as F
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "components"))
from rl_camera.intervals import Evidence, Level, Opinion, Risk, Span, partition
from rl_camera.plane import Plane
from rl_camera_history import codec
from rl_timeline.index import FrameKey, Timeline


_FP = "e"*64
_TB = F(1, 60000)
_ROWS = [(-12, True, None), (0, False, None), (1, False, None), (456, True, 9)]
_VIDEO = Timeline(_FP, 3, _TB, _ROWS)
_ALL = Span.frames(_VIDEO, 0, 4)
_SCOPE = Span.frames(_VIDEO, 1, 3)
_CLAIM = Opinion("切换①", _SCOPE, Level.NORMAL, _VIDEO.key_at(1), "cut")
_EVIDENCE = Evidence(
    (_ALL,), (_SCOPE, _ALL), (Risk(_SCOPE, "uncertain"), Risk(_SCOPE, "lines")),
    (_CLAIM, replace(_CLAIM, level=Level.FINE, cut=_VIDEO.key_at(2), reason="motion"),
     replace(_CLAIM, level=Level.MANUAL, reason="dismiss", cut=None)))
_Z, _H, _O = F(0), F(1, 2), F(1)
_SCALE = F(-123456789012345678901, 10**27)
_CHECK = (F(1, 3), F(2, 7))
_PLANE = Plane(((_Z, _Z), (_O, _Z), (_O, _O), (_Z, _O)),
               ((_SCALE, _Z, _Z), (_Z, _SCALE, _Z), (_Z, _Z, _SCALE)),
               ((_Z, _H), (_O, _H)), ((_CHECK, _CHECK),), F(1, 10**37))


def _roundtrip(obj):
    return json.loads(json.dumps(obj, sort_keys=True, allow_nan=False))


class CodecTests(unittest.TestCase):
    def test_source_key_uses_signed_pts_even_with_shared_milliseconds(self):
        self.assertEqual(_VIDEO.display_ms(_VIDEO.key_at(1)), _VIDEO.display_ms(_VIDEO.key_at(2)))
        for i, text in enumerate(("-12", "0", "1", "456")):
            self.assertEqual(codec.dump_key(_VIDEO, _VIDEO.key_at(i)), text)
            self.assertEqual(codec.load_key(_VIDEO, text), _VIDEO.key_at(i))
        for i in (-(2**63-1), 2**63-1):
            axis = Timeline(_FP, 3, _TB, [(i, True, 1)])
            self.assertEqual(codec.load_key(axis, str(i)), axis.key_at(0))

    def test_reject_noncanonical_or_unbound_keys(self):
        for bad in (0, True, None, 1.0, "", "۰", "１", "1.0", "1e0", "+1", "0_0", "01",
                    "-0", "1\n", " 0", "-012", "465", "455", str(2**63), str(-2**63)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                codec.load_key(_VIDEO, bad)
        for bad in (None, 1, "1", FrameKey(_FP, 4, 0, _TB), FrameKey("a"*64, 3, 1, _TB),
                    FrameKey(_FP, 3, 1, F(1, 30000)), FrameKey(_FP, 3, 2, _TB)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                codec.dump_key(_VIDEO, bad)
        for fn, arg in ((codec.dump_key, _VIDEO.key_at(0)), (codec.load_key, "0"),
                        (codec.dump_evidence, Evidence()), (codec.load_span, ["0", None])):
            with self.assertRaises(ValueError):
                fn(None, arg)

    def test_spans_half_open_and_right_sentinel(self):
        for span, obj in ((_ALL, ["-12", None]), (_SCOPE, ["0", "456"]),
                          (Span.frames(_VIDEO, 3, 4), ["456", None])):
            self.assertEqual(codec.dump_span(_VIDEO, span), obj)
            self.assertEqual(codec.load_span(_VIDEO, obj), span)
        for bad in (None, [], [None, None], ["0"], ("0", None), ["1", "0"], ["1", "1"],
                    ["0", False], ["0", "465"], ["0", None, None], {"start": "0", "stop": None}):
            with self.assertRaises(ValueError):
                codec.load_span(_VIDEO, bad)
        for bad in (None, _ALL.start, Span(_ALL.start, _ALL.start), Span(None, None)):
            with self.assertRaises(ValueError):
                codec.dump_span(_VIDEO, bad)

    def test_opinion_levels_conflicts_and_dismissal(self):
        for claim in _EVIDENCE.opinions:
            obj = codec.dump_opinion(_VIDEO, claim)
            self.assertEqual(obj["level"], claim.level.name)
            self.assertEqual(obj["cut"], None if claim.cut is None else str(claim.cut.pts))
            self.assertEqual(codec.load_opinion(_VIDEO, _roundtrip(obj)), claim)
        conflict = Evidence(opinions=(_CLAIM, replace(_CLAIM, cut=_VIDEO.key_at(2))))
        for data in (Evidence(), _EVIDENCE, conflict):
            saved = codec.dump_evidence(_VIDEO, data)
            loaded = codec.load_evidence(_VIDEO, _roundtrip(saved))
            self.assertEqual(data, loaded)
            self.assertEqual(partition(_VIDEO, data), partition(_VIDEO, loaded))
            self.assertEqual(codec.dump_evidence(_VIDEO, loaded), saved)
        self.assertIn("conflict", partition(_VIDEO, conflict).at(_VIDEO.key_at(1)).blocked)

    def test_reject_malformed_opinions_and_scope_changes(self):
        obj = codec.dump_opinion(_VIDEO, _CLAIM)
        for bad in (dict(extra=None), dict(level=True), dict(level="normal"), dict(level=1),
                    dict(level="missing"), dict(scope=["1", "456"]), dict(cut=None),
                    dict(cut="456"), dict(scope=["-12", None], cut="-12"), dict(cut=0),
                    dict(reason="dismiss"), dict(reason=[]), dict(event=" bad"), dict(event=False)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                codec.load_opinion(_VIDEO, obj | bad)
        other = replace(_CLAIM, scope=_ALL)
        with self.assertRaises(ValueError):
            codec.dump_evidence(_VIDEO, Evidence(opinions=(_CLAIM, other)))
        with self.assertRaises(ValueError):
            codec.dump_opinion(_VIDEO, replace(_CLAIM, level=1))
        saved = codec.dump_evidence(_VIDEO, _EVIDENCE)
        saved["opinions"][0]["scope"] = ["-12", None]
        with self.assertRaises(ValueError):
            codec.load_evidence(_VIDEO, saved)

    def test_reject_unknown_fields_aliases_and_bad_risks(self):
        class Alias(str):
            pass

        saved = codec.dump_evidence(_VIDEO, _EVIDENCE)
        for key in saved:
            with self.assertRaises(ValueError):
                codec.load_evidence(_VIDEO, {k: v for k, v in saved.items() if k != key})
        for obj in (None, [], saved | dict(hidden=True), saved | dict(scans=()),
                    saved | dict(stable=[True]), saved | dict(opinions=[None]),
                    saved | dict(risks=[dict(span=["0", None], reason="cut")]),
                    saved | dict(risks=[saved["risks"][0] | dict(version=1)]),
                    {Alias(k): v for k, v in saved.items()}):
            with self.assertRaises(ValueError):
                codec.load_evidence(_VIDEO, obj)
        for bad in (None, Evidence(scans=[]), Evidence(stable=(None,)), Evidence(risks=(None,)),
                    Evidence(opinions=(replace(_CLAIM, cut=FrameKey("b"*64, 3, 1, _TB)),))):
            with self.assertRaises(ValueError):
                codec.dump_evidence(_VIDEO, bad)

    def test_plane_exact_canonical_fraction_and_shape(self):
        obj = codec.dump_plane(_PLANE)
        self.assertEqual(obj["matrix"][0][0], "-123456789012345678901/1000000000000000000000000000")
        self.assertEqual(obj["net"][0], ["0/1", "1/2"])
        self.assertEqual(obj["holdout"], [[["1/3", "2/7"], ["1/3", "2/7"]]])
        decoded = codec.load_plane(_roundtrip(obj))
        self.assertEqual(decoded, _PLANE)
        self.assertIs(type(decoded.tolerance), F)
        self.assertEqual(codec.dump_plane(decoded), obj)
        obj["holdout"].clear()
        self.assertEqual(decoded, _PLANE)

    def test_plane_reject_fraction_alias_and_invalid_geometry(self):
        obj = codec.dump_plane(_PLANE)
        for bad in ("1", "0", "0/2", "-0/1", "+0/1", "1/0", "1/-1", "1/01", "1/２", "1/8\n",
                    "1e-4", " 0/1", "1/4", "0.5", 0.0, False, F(0), ["0", "1"], None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                codec.load_plane(obj | dict(tolerance=bad))
        for bad in (None, {}, obj | dict(extra=False), obj | dict(holdout=[]),
                    obj | dict(holdout=[[]]), obj | dict(corners=obj["corners"][::-1]),
                    obj | dict(matrix=[obj["matrix"][0]]*3), obj | dict(net=tuple(obj["net"]))):
            with self.assertRaises(ValueError):
                codec.load_plane(bad)
        for bad in (None, replace(_PLANE, holdout=()), replace(_PLANE, tolerance=0.0)):
            with self.assertRaises(ValueError):
                codec.dump_plane(bad)
