"""109B1 b01–04 and in-memory history. All names are fictitious."""
import base64
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/core"))
from rl_labels import Labels, clean, from_wire, to_wire


def text(session="", opponent="", goal=""):
    return dict(session=session, opponent=opponent, goal=goal)


def rows(count):
    return {str(i): dict(name="接杀.mp4", size=i + 1, mode="reference") for i in range(count)}


class Search(unittest.TestCase):
    def test_empty_and_legacy(self):
        db = Labels()
        self.assertEqual(db.page({}, 0, text()), dict(offset=0, matched=0, recordings=0, rows=[]))
        row = db.page(rows(1), 0, text())["rows"][0]
        self.assertEqual((row["labels"], row["version"], row["prior"]), (text(), 0, None))
        self.assertFalse(db.page(rows(1), 0, text(goal="接杀"))["matched"])

    def test_intersection(self):
        db = Labels()
        original = text("周六 晚 Ａ２", "Straße / 小林", "接杀(*)  É")
        db.apply("0", 0, original, 4)
        db.apply("1", 0, text(opponent="Straße / 小林"), 5)
        hit = db.page(rows(2), 0, text(" a2　", "STRASSE", "杀(*)  e\u0301"))
        self.assertEqual(hit["matched"], 1)
        self.assertEqual(hit["rows"][0]["labels"], original)
        self.assertEqual(db.page(rows(2), 0, text(opponent="小林"))["matched"], 2)
        for query in (text("周六", "小林", "杀(*) É"), text("小林"), text(goal=".*"), text(goal="周六")):
            self.assertEqual(db.page(rows(2), 0, query)["matched"], 0)

    def test_whole_snapshot(self):
        recordings = rows(43)
        db = Labels()
        for i in range(21):
            db.apply(str(i), 0, text("晚场", "甲" if i else "乙"), 50 + i)
        query = text("场")
        first = db.page(recordings, 0, query)
        second = db.page(recordings, 20, query)
        self.assertEqual((first["recordings"], first["matched"], len(first["rows"])), (43, 21, 20))
        self.assertEqual(second["matched"], 21)
        self.assertEqual([t["fingerprint"] for t in first["rows"] + second["rows"]],
                         list(map(str, reversed(range(21)))))
        self.assertFalse(db.page(recordings, 20, text(opponent="甲"))["rows"])
        self.assertEqual(db.page(recordings, 40, query)["rows"], [])
        self.assertEqual(len(db.page(recordings, 40, text())["rows"]), 3)
        for bad in (-20, False, 0.0, 1, 21, 2147483660):
            self.assertRaises(ValueError, db.page, recordings, bad, query)

    def test_revision_history_isolated(self):
        db = Labels()
        recordings = rows(2)
        db.apply("0", 0, text(goal="甲"), 3)
        db.apply("0", 3, text(goal="乙"), 4)
        recordings["0"].update(name="改名.mov", mode="managed")
        self.assertFalse(db.page(recordings, 0, text(goal="甲"))["matched"])
        row = db.page(recordings, 0, text())["rows"][1]
        self.assertEqual((row["name"], row["version"], row["prior"]), ("改名.mov", 4, text(goal="甲")))
        row["labels"]["goal"] = row["prior"]["goal"] = "外部修改"
        self.assertEqual(db.current("0"), (4, text(goal="乙"), text(goal="甲")))
        db.apply("0", 4, text(), 5)
        db.apply("0", 5, db.current("0")[2], 6)
        self.assertEqual(db.current("0"), (6, text(goal="乙"), text()))
        for invalid in (False, 0, 5, 7):
            self.assertRaises(ValueError, db.apply, "0", invalid, text(), 7)

    def test_content(self):
        v = text("🏸" * 80, "<b>双打</b>", "　")
        self.assertEqual(from_wire(to_wire(clean(v))), text(v["session"], v["opponent"]))
        for value in (None, 1, True, {}, [], "🏸" * 81, "x" * 80 + " ", "\x00", "\n", "\r", "\x7f",
                      "\u0085", "\u061c", "\u200e", "\u2029", "\u202e", "\u2069", "\ud800"):
            self.assertRaises(ValueError, clean, text(goal=value))
        for invalid in (None, [], {}, dict(text(), extra=""), {"session": "", "goal": ""}):
            self.assertRaises(ValueError, from_wire, invalid)
        for bad in ("AAAA\n", "YQ", "YR==", "中", "*", "/w==", True, 1, "YQ===",
                    base64.b64encode(b"x" * 81).decode()):
            self.assertRaises(ValueError, from_wire, text(goal=bad))


if __name__ == "__main__":
    unittest.main(verbosity=2)
