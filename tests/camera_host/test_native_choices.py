"""TEST-244. Manual choices at the native parser, before any archive lookup."""
import json
import unittest

import channel  # Set up the same source imports as the real pipe tests.
from rl_camera_commands import parse


LAST = 10**12 - 1
OPTION = "a" * 32
MIN_PTS, MAX_PTS = str(1 - 2**63), str(2**63 - 1)
BAD_PTS = ("", "+1", "-0", "-01", "01", " 1", "1\n", "１", "1.0", "1e2",
           str(-2**63), str(2**63), True, 0, [], {})


def span(first="-12", stop="20"):
    return dict(first=first, stop=stop)


def choices():
    zero, half, one = "0/1", "1/2", "1/1"
    return [
        dict(kind="adopt", scan=1),
        dict(kind="edit", option=OPTION, span=span(), cut="-10", reason="cut"),
        dict(kind="adjust", scan=2, index=0, span=span()),
        dict(kind="undo", edit=3),
        dict(kind="confirm", span=span()),
        dict(kind="survey", extent=span(), anchors=["19", "-12", "0"], target="一号场 🏸",
             direction="baseline-a", corners=[[zero, zero], [one, zero], [one, one], [zero, one]],
             net=[[zero, half], [one, half]], holdout=[[[half, half], [half, half]]]),
        dict(kind="remove", court=4),
        dict(kind="link", first="-9", version=5, court=4),
    ]


def choice(kind, **updates):
    return next(item for item in choices() if item["kind"] == kind) | updates


def request(item):
    return dict(v=1, op="camera.choose", id="1"*32, archive="2"*32, rev=LAST,
                body=dict(window="3"*32, session="4"*32, choice=item))


def encode(obj, escaped=True):
    return json.dumps(obj, ensure_ascii=escaped, sort_keys=True, separators=(",", ":")).encode("utf-8")


class NativeChoices(unittest.TestCase):
    def accept(self, item, escaped=True):
        expected = request(item)
        actual = parse(encode(expected, escaped))
        self.assertEqual(actual, expected)
        self.assertEqual(encode(actual), encode(expected))

    def reject(self, item):
        wire = encode(request(item))
        with self.subTest(choice=item), self.assertRaises(ValueError):
            parse(wire)

    def test_exact_choice_fields(self):
        for item in choices():
            self.accept(item)
            for name in item:
                self.reject({k: v for k, v in item.items() if k != name})
                self.reject(item | {name: {"unexpected": True}})
            self.reject(item | {"operation": OPTION})
            wire = encode(request(item)).replace(b'"kind":', b'"kind":"edit","kind":')
            with self.subTest(kind=item["kind"]), self.assertRaises(ValueError):
                parse(wire)

    def test_no_raw_event_or_commit(self):
        for bad in (None, False, 1, [], "edit", {}, {"kind": []}, {"kind": "scan"},
                    {"kind": "save"}, {"kind": "prepare"}, {"kind": "ADOPT", "scan": 1}):
            self.reject(bad)
        for name, field, value in (("edit", "event", OPTION), ("edit", "level", "MANUAL"),
                                   ("adjust", "evidence", []), ("survey", "matrix", []),
                                   ("survey", "parameters", "a"*64), ("survey", "tolerance", "0/1"),
                                   ("link", "row_digest", "b"*64), ("link", "seal", "c"*64),
                                   ("confirm", "observed", True), ("adopt", "path", "file.mp4")):
            self.reject(choice(name, **{field: value}))

    def test_revisions_and_risk_index(self):
        for name, field in (("adopt", "scan"), ("adjust", "scan"), ("undo", "edit"),
                            ("remove", "court"), ("link", "court"), ("link", "version"),
                            ("adjust", "index")):
            for value in (LAST, 0 if field == "index" else 1):
                self.accept(choice(name, **{field: value}))
            for value in (False, True, -1, LAST + 1, 1.0, "1", "a"*64, []):
                self.reject(choice(name, **{field: value}))
            if field != "index":
                self.reject(choice(name, **{field: 0}))
            if (name, field) != ("link", "court"):
                self.reject(choice(name, **{field: None}))
        self.accept(choice("adjust", span=None))
        self.accept(choice("link", court=None))

    def test_half_open_spans(self):
        for name, field in (("edit", "span"), ("confirm", "span"), ("adjust", "span"),
                            ("survey", "extent")):
            self.accept(choice(name, **{field: span(MIN_PTS, MAX_PTS)}))
            self.accept(choice(name, **{field: span(stop=None)}))
            for bad in ([], [MIN_PTS, MAX_PTS], {"first": "-12"}, {"stop": "20"},
                        span() | {"end": None}, span(None), span("-11", "-11"), span("5", "-1")):
                self.reject(choice(name, **{field: bad}))
            if name != "adjust":
                self.reject(choice(name, **{field: None}))
        self.accept(choice("confirm", span=span("9", "10")))
        self.accept(choice("confirm", span=span(MAX_PTS, None)))
        self.reject(choice("confirm", span=span("10", "9")))

    def test_canonical_timestamps_everywhere(self):
        self.accept(choice("link", first=MIN_PTS))
        self.accept(choice("link", first=MAX_PTS))
        for value in BAD_PTS:
            self.reject(choice("link", first=value))
            self.reject(choice("confirm", span=span(value)))
            self.reject(choice("confirm", span=span(MIN_PTS, value)))
            self.reject(choice("edit", cut=value))
            self.reject(choice("survey", anchors=["-1", value]))

    def test_edit_and_dismiss(self):
        for reason in ("cut", "lines", "motion"):
            self.accept(choice("edit", option=None, reason=reason, cut="-12"))
            self.accept(choice("edit", reason=reason, cut="19"))
            self.reject(choice("edit", reason=reason, cut=None))
        self.accept(choice("edit", cut=None, reason="dismiss"))
        self.reject(choice("edit", option=None, cut=None, reason="dismiss"))
        for reason in ("dismiss", "CUT", "unknown", None, 0, []):
            self.reject(choice("edit", reason=reason))
        for cut in ("-13", "20", "21"):
            self.reject(choice("edit", cut=cut))
        for option in ("", "a"*31, "a"*33, "A"*32, "g"*32, OPTION+"\n", [], False, 1):
            self.reject(choice("edit", option=option))

    def test_survey_anchors(self):
        self.accept(choice("survey", anchors=["0"]))
        self.accept(choice("survey", anchors=[MAX_PTS, MIN_PTS], extent=span(MIN_PTS, None)))
        for anchors in ([], None, "0", {}, ["-13"], ["20"], ["0", "19", "0"], [None]):
            self.reject(choice("survey", anchors=anchors))

    def test_survey_text_and_direction(self):
        for direction in ("baseline-a", "baseline-b", "sideline-a", "sideline-b"):
            self.accept(choice("survey", direction=direction), escaped=False)
        self.accept(choice("survey", target="🏸"*128))
        for direction in ("baseline", "baseline-c", "sideline-b ", [], False, None):
            self.reject(choice("survey", direction=direction))
        for target in ("", "场"*129, " 甲", "甲 ", "甲\n乙", "甲\x00乙", "\ud800", "\udfff", None, [], 1):
            self.reject(choice("survey", target=target))

    def test_survey_array_shapes(self):
        survey = choice("survey")
        for key in ("corners", "net", "holdout"):
            for bad in (None, [], "0/1", {}, survey[key][:-1]):
                self.reject(survey | {key: bad})
            if key != "holdout":
                self.reject(survey | {key: survey[key] + [survey[key][0]]})
        for bad in (None, "0/1", [], ["0/1"], ["0/1"]*3, {"x": "0/1", "y": "0/1"}):
            self.reject(choice("survey", net=[survey["net"][0], bad]))
            self.reject(choice("survey", holdout=[[bad, survey["net"][1]]]))
        self.reject(choice("survey", holdout=survey["net"]))
        self.reject(choice("survey", holdout=[survey["corners"]]))

    def test_large_coordinate_at_exact_byte_limit(self):
        # The decimal components are strings. Precision is bounded by the
        # wire size here, not by the process-wide limit on int(string).
        item = choice("survey", target="训练场 🏸")
        point = item["corners"][0]
        point[0] = "1/9"
        room = 65536 - len(encode(request(item), escaped=False))
        self.assertGreater(room, 5000)
        point[0] += "9" * room
        wire = encode(request(item), escaped=False)
        self.assertEqual(len(wire), 65536)
        self.assertEqual(parse(wire), request(item))
        with self.assertRaises(ValueError):
            parse(wire + b" ")
        point[0] = "3/" + "9" * (room + 1)
        with self.assertRaises(ValueError):
            parse(encode(request(item), escaped=False))

    def test_coordinates_are_exact_unit_fractions(self):
        fine = "1/" + "9"*320
        self.accept(choice("survey", holdout=[[[fine, "2/3"], ["1/3", "2/3"]],
                                             [["1/2", "1/2"], ["1/2", "1/2"]]]))
        for value in ("0", "0.5", "1/0", "-1/2", "2/1", "1/-2", "1/02", "+1/2", "01/2",
                      "1/2 ", "1/2\n", "1/２", "１/2", "-0/1", "0/2", "2/2", "2/4",
                      True, None, 0, 0.5, [], {}):
            for field, indices in (("corners", (3, 1)), ("net", (0, 0)),
                                   ("holdout", (0, 0, 1)), ("holdout", (0, 1, 0))):
                item = choice("survey")
                array = item[field]
                for i in indices[:-1]:
                    array = array[i]
                array[indices[-1]] = value
                self.reject(item)
