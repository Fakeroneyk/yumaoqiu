"""TEST-018F f01–06. Synthetic references and post-review score sheets."""
from copy import deepcopy
from dataclasses import fields, replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.rl_evaluation import review
from tools.rl_evaluation.pairing import Axis, Rally, Time
from tools.rl_evaluation.truth import Game, Scene, Source


A, B, C = (x * 64 for x in "abc")
MAX = (1 << 63) - 1


def ms(value):
    return Time(ms=value)


def view(src=A, events=("e0",)):
    return Source(Axis(src, 2, -300, Fraction(1, 60000), 599700), src, "gym", "validation", events)


def match(src=A, event="e0", number="g", start=0, target=15, points="AAB" + "A" * 13):
    # IDs decrease with time. A sorted ID list would also reverse the two lets.
    key = src, event, number
    game = Game(*key, ms(start), ms(start + 1000), target,
                (points.count("A"), points.count("B")), True, (0, 0))
    prefix = f"{event}_{number}_"
    expected = tuple(review.Point(prefix + str(99 - i), side) for i, side in enumerate(points))
    raw = list(expected)
    raw.insert(2, review.Point(prefix + "z", None))
    raw.insert(-1, review.Point(prefix + "a", None))
    rallies = [Rally(p.id, *key, ms(start + i * 10), ms(start + (i + 1) * 10), p.winner or "let")
               for i, p in enumerate(raw)]
    return game, rallies, review.Review(*key, expected, 0, 0)


def single():
    game, refs, sheet = match()
    scene = Scene(A, ms(0), ms(10000), "singles")
    return [[view()], [A], [scene], [game], refs, [sheet]]


def tournament():
    events = tuple(f"e{i}" for i in range(10))
    scenes, games, rallies, sheets = [], [], [], []
    for i, event in enumerate(events):
        target, cap = (15, 21) if i % 4 < 2 else (21, 30)
        # Win by two after deuce, or win by one at the hard cap.
        sides = "AB" * (target - 1) + "AA" if i % 2 == 0 else "AB" * (cap - 1) + "B"
        game, refs, sheet = match(A, event, "g", i * 1000, target, sides)
        scenes.append(Scene(A, game.start, game.end, "singles" if i % 2 == 0 else "doubles"))
        games.append(game)
        rallies.extend(refs)
        sheets.append(replace(sheet, swaps=i, elapsed_ms=100 + i))
    return [[view(A, events)], [A], scenes, games, rallies, sheets]


class Reconciliation(unittest.TestCase):
    def test_f01_ten_complete_games_and_shuffled_inputs(self):
        tables = tournament()
        cases = [tables, [tuple(reversed(t)) for t in tables], [t[1::2] + t[::2] for t in tables]]
        for tables_in in cases:
            before = deepcopy(tables_in)
            out = review.evaluate(*tables_in)
            self.assertEqual(tables_in, before)
            self.assertEqual(out.rallies, tuple(before[4]))
            self.assertIs(out.all_balanced, True)
            self.assertEqual((out.shortfalls, out.missing), ((), ()))
            self.assertEqual(out.singles, review.Totals(5, 5, 5, 20, 520))
            self.assertEqual(out.doubles, review.Totals(5, 5, 5, 25, 525))
            self.assertEqual(out.total, review.Totals(10, 10, 10, 45, 1045))
            for row, scene, game, sheet in zip(out.games, *tables[2:4], tables[5], strict=True):
                lets = (game.event + "_g_z", game.event + "_g_a")
                self.assertEqual(row, review.Result(game, scene.label, sheet.points, lets,
                                                    sheet, game.final, (), True))
                self.assertIs(row.balanced, True)

    def test_f02_same_score_different_identity_or_winner(self):
        tables = single()
        sheet, = tables[-1]
        p = sheet.points
        cases = [
            ((p[1], p[0], *p[2:]), (1, 2)),
            ((p[0], p[0], *p[2:]), (2,)),
            ((p[0], replace(p[1], winner="B"), replace(p[2], winner="A"), *p[3:]), (2, 3)),
            ((*p[:-1], review.Point("unseen", "A")), (16,)),
            ((p[0], review.Point("e0_g_z", "A"), *p[2:]), (2,)),
        ]
        for points, changed in cases:
            with self.subTest(first=points[:3], last=points[-1]):
                actual = replace(sheet, points=points, swaps=4, elapsed_ms=5)
                out = review.evaluate(*tables[:-1], [actual])
                row, = out.games
                self.assertIs(out.all_balanced, False)
                self.assertIs(row.balanced, False)
                self.assertEqual(out.total, review.Totals(1, 1, 0, 4, 5))
                self.assertEqual((row.expected, row.review, row.actual_score), (p, actual, (15, 1)))
                self.assertEqual(row.differences, tuple(
                    review.Difference(i, p[i - 1], points[i - 1]) for i in changed))

    def test_f02_no_realignment_or_deduplication(self):
        tables = single()
        sheet, = tables[-1]
        p = sheet.points
        for points, score, positions in (
            (p[:1] + p[2:], (14, 1), range(2, 17)),
            (p[:3] + p[2:], (15, 2), range(4, 18)),
            (p + (review.Point("replay", "A"), review.Point("drill", "B")), (16, 2), (17, 18)),
            (p + (p[-1],), (16, 1), (17,)),
        ):
            sheet_in = replace(sheet, points=points)
            row, = review.evaluate(*tables[:-1], [sheet_in]).games
            self.assertEqual((row.review, row.actual_score), (sheet_in, score))
            self.assertIs(row.balanced, False)
            self.assertEqual(row.differences, tuple(review.Difference(
                i, p[i - 1] if i <= len(p) else None, points[i - 1] if i <= len(points) else None)
                for i in positions))

    def test_f03_no_games_or_incomplete_cohorts(self):
        tables = single()
        out = review.evaluate(*tables[:3], [], [], [])
        self.assertIsNone(out.all_balanced)
        self.assertEqual((out.games, out.missing), ((), ()))
        self.assertEqual(out.shortfalls, ("games", "singles", "doubles"))
        for counts in (out.singles, out.doubles, out.total):
            self.assertEqual(counts, review.Totals(0, 0, 0, None, None))
        for label, missing in (("singles", "doubles"), ("doubles", "singles")):
            tables[2] = [replace(tables[2][0], label=label)]
            out = review.evaluate(*tables)
            self.assertIs(out.all_balanced, True)
            self.assertEqual(out.shortfalls, ("games", missing))
            self.assertEqual(out.total, review.Totals(1, 1, 1, 0, 0))
        source, primary, scenes, games, refs, sheets = tournament()
        out = review.evaluate(source, primary, scenes, games[:-1],
                              [r for r in refs if r.event != "e9"], sheets[:-1])
        self.assertEqual(out.shortfalls, ("games",))
        self.assertIs(out.all_balanced, True)

    def test_f03_missing_empty_or_pending(self):
        tables = single()
        sheet, = tables[-1]
        p = sheet.points
        missing = tuple(review.Difference(i, point, None) for i, point in enumerate(p, 1))
        pending = replace(p[-1], winner=None)
        for actual, score, errors in (
            (None, None, missing),
            (replace(sheet, points=()), (0, 0), missing),
            (replace(sheet, points=p[:-1]), (14, 1), missing[-1:]),
            (replace(sheet, points=p[:-1] + (pending,)), (14, 1),
             (review.Difference(16, p[-1], pending),)),
        ):
            out = review.evaluate(*tables[:-1], [] if actual is None else [actual])
            row, = out.games
            self.assertIs(out.all_balanced, False)
            self.assertIs(row.balanced, False)
            self.assertEqual((row.review, row.actual_score, row.differences), (actual, score, errors))
            self.assertEqual(out.missing, ((A, "e0", "g"),) if actual is None else ())
            counts = review.Totals(1, 0, 0, None, None) if actual is None else review.Totals(1, 1, 0, 0, 0)
            self.assertEqual((out.total, out.singles), (counts, counts))

    def test_f03_mixed_delivery_and_foreign_points(self):
        tables = tournament()
        submitted = tables[-1]
        # Same game number and identical winners from another event.
        wrong = replace(submitted[0], points=submitted[4].points)
        out = review.evaluate(*tables[:-1], [submitted[2], wrong])
        self.assertEqual(out.missing, tuple((A, "e" + str(i), "g") for i in (1, 3, 4, 5, 6, 7, 8, 9)))
        self.assertEqual(out.shortfalls, ())
        self.assertIs(out.all_balanced, False)
        self.assertEqual(out.total, review.Totals(10, 2, 1, 2, 202))
        self.assertEqual(out.doubles, review.Totals(5, 0, 0, None, None))
        self.assertEqual(out.singles, review.Totals(5, 2, 1, 2, 202))
        self.assertEqual(out.games[0].actual_score, out.games[0].game.final)
        self.assertEqual(len(out.games[0].differences), len(wrong.points))
        self.assertIs(out.games[2].balanced, True)

    def test_f04_reject_partition_primary_and_scene_errors(self):
        main, side = view(), view(B)
        tune = replace(view(C, ("other",)), split="tune", venue="dev")
        tables = single()
        scenes = [*tables[2], replace(tables[2][0], source=B)]
        tables[:3] = [[main, side, tune], [A], scenes]
        self.assertEqual(review.evaluate(*tables).axes, (main.axis, side.axis))
        for index, bad in (
            (0, [main, side, replace(tune, recording=B)]),
            (0, [main, side, replace(tune, venue="gym")]),
            (0, [main, side, replace(tune, events=("e0",))]),
            (1, []), (1, [C]), (1, [A, A]), (1, [A, B]), (1, [B]),
            (2, scenes[:1]), (2, [scenes[0], replace(scenes[1], start=ms(1))]),
            (2, [replace(scenes[0], label="training"), scenes[1]]),
            (2, [replace(scenes[0], end=ms(999)), Scene(A, ms(999), ms(10000), "rest"), scenes[1]]),
        ):
            with self.subTest(index=index, bad=bad), self.assertRaises(ValueError):
                review.evaluate(*tables[:index], bad, *tables[index + 1:])
        # The reference on its own is a valid game, but it is only on the secondary view.
        with self.assertRaises(ValueError):
            review.evaluate(tables[0], [B], scenes, *tables[3:5], [])

    def test_f04_invalid_games_rallies_and_unknown_sheets(self):
        src, primary, scenes, games, refs, sheets = single()
        game, = games
        sheet, = sheets
        for changes in (dict(initial=(1, 0)), dict(target=11), dict(final=(15, 0)), dict(complete=False)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                review.evaluate(src, primary, scenes, [replace(game, **changes)], refs, sheets)
        with self.assertRaises(ValueError):
            review.evaluate(src, primary, scenes, [game, game], refs, sheets)
        late_let = replace(refs[-1], id="late", start=refs[-1].end, end=game.end, winner="let")
        for bad in (refs[:-1], refs + [late_let], [replace(refs[0], winner=None), *refs[1:]]):
            with self.assertRaises(ValueError):
                review.evaluate(src, primary, scenes, games, bad, sheets)
        for other in (sheet, replace(sheet, source=B), replace(sheet, game="g2"), replace(sheet, event="e1")):
            with self.assertRaises(ValueError):
                review.evaluate(src, primary, scenes, games, refs, [sheet, other])

    def test_f04_adjacent_games_and_source_order(self):
        first, r1, s1 = match(event="z", number="b")
        second, r2, s2 = match(event="z", number="a", start=1000)
        third, r3, s3 = match(B, "a", "b")
        scenes = [Scene(src, ms(0), ms(10000), "singles") for src in (B, A)]
        inputs = [[view(B, ("a",)), view(A, ("z",))], [B, A], scenes, [third, first, second],
                  r1 + r3 + r2, [s1, s3, s2]]
        out = review.evaluate(*inputs)
        self.assertEqual(tuple(g.game for g in out.games), (second, first, third))
        self.assertEqual(out.primary, (A, B))
        self.assertIs(out.all_balanced, True)
        # Exchange the first rally's time across adjacent games without changing either score.
        for left, right in ((r1, r2), (r2, r1)):
            cross = replace(left[0], start=right[0].start, end=right[0].end)
            with self.assertRaises(ValueError):
                review.evaluate(*inputs[:4], [cross, *left[1:], *right, *r3], inputs[5])

    def test_f05_original_ticks_and_unmodified_review_order(self):
        views = [view(B), view()]
        scenes = [Scene(src, ms(0), ms(10000), "doubles") for src in (A, B)]
        game, refs, sheet = match()
        # 0 and 1/60000 seconds round to the same displayed millisecond.
        refs[0] = replace(refs[0], end=Time(pts=-299))
        refs[1] = replace(refs[1], start=Time(pts=-299), end=Time(pts=-298))
        p = sheet.points
        for points, valid in ((p, True), ((p[1], p[0], *p[2:]), False)):
            row = replace(sheet, points=points, swaps=MAX, elapsed_ms=MAX)
            out = review.evaluate(views, [A], scenes, [game], refs[::-1], [row])
            self.assertEqual((out.axes, out.primary), ((views[1].axis, views[0].axis), (A,)))
            self.assertEqual(out.rallies, tuple(reversed(refs)))
            self.assertEqual(out.total, review.Totals(1, 1, int(valid), MAX, MAX))
            got, = out.games
            self.assertEqual((got.expected, got.review), (p, row))
            self.assertIs(out.all_balanced, valid)
            self.assertEqual(tuple(d.position for d in got.differences), () if valid else (1, 2))

    def test_f06_strict_review_fields_and_identifiers(self):
        class DerivedInt(int):
            pass

        class DerivedStr(str):
            pass

        class DerivedTuple(tuple):
            pass

        tables = single()
        sheet, = tables[-1]
        first = sheet.points[0]
        fields_to_break = {
            "swaps": (True, -1, MAX + 1, 0.0, "1", None, DerivedInt(1)),
            "elapsed_ms": (False, -1, MAX + 1, 0.0, "1", None, DerivedInt(1)),
            "source": (DerivedStr(A), A.upper(), "", [], None),
            "event": (DerivedStr("e0"), "e0\n", "x" * 65, "", [], None),
            "game": (DerivedStr("g"), "g\n", "x" * 65, "", [], None),
            "points": (list(sheet.points), DerivedTuple(sheet.points), iter(sheet.points), None,
                       (first, None), (first, object()), (first, tables[4][1])),
        }
        for name, bad in fields_to_break.items():
            for value in bad:
                with self.subTest(name=name, kind=type(value)), self.assertRaises(ValueError):
                    review.evaluate(*tables[:-1], [replace(sheet, **{name: value})])
        for name, bad in (
            ("id", (None, False, " ", "x" * 65, "x/y", "x\n", "", [], DerivedStr(first.id))),
            ("winner", ("let", "pending", "replay", "training", "unknown", "a", [], 1, True, DerivedStr("A"))),
        ):
            for value in bad:
                point = replace(first, **{name: value})
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    review.evaluate(*tables[:-1], [replace(sheet, points=(*sheet.points, point))])
        valid = review.Point("Z9_-" * 16, None)
        row, = review.evaluate(*tables[:-1], [replace(sheet, points=(valid,))]).games
        self.assertEqual(row.differences[0], review.Difference(1, first, valid))

    def test_f06_incomplete_records_and_table_limits(self):
        class OtherReview(review.Review):
            pass

        class OtherPoint(review.Point):
            pass

        tables = single()
        sheet, = tables[-1]
        point = sheet.points[0]
        for item in (sheet, point):
            for field in fields(item):
                missing = replace(item)
                object.__delattr__(missing, field.name)
                bad = missing if item is sheet else replace(sheet, points=(missing,))
                with self.subTest(name=field.name), self.assertRaises(ValueError):
                    review.evaluate(*tables[:-1], [bad])
        derived = OtherReview(sheet.source, sheet.event, sheet.game, sheet.points, 0, 0)
        for bad in (derived, replace(sheet, points=(OtherPoint(point.id, "A"),))):
            with self.assertRaises(ValueError):
                review.evaluate(*tables[:-1], [bad])
        for i, limit in enumerate((2048, 2048, 50000, 10000, 10000, 10000)):
            first = tables[i][0]
            missing = object.__new__(type(first)) if i != 1 else None
            for bad in (iter(tables[i]), [object()], [missing], [first] * (limit + 1)):
                with self.subTest(index=i), self.assertRaises(ValueError):
                    review.evaluate(*tables[:i], bad, *tables[i + 1:])
        # The point cap applies across sheets, even when identical IDs recur.
        batch = tournament()
        for sizes in ((50001,), (25000, 25001)):
            rows = [replace(batch[-1][i], points=(point,) * n) for i, n in enumerate(sizes)]
            with self.assertRaises(ValueError):
                review.evaluate(*batch[:-1], rows)

    def test_f06_frozen_snapshot_and_rejected_input_unchanged(self):
        tables = single()
        sheet, = tables[-1]
        tables[-1] = [replace(sheet, points=sheet.points[:-1])]
        before = deepcopy(tables)
        out = review.evaluate(*tables)
        self.assertEqual(tables, before)
        tables[-1].append(replace(sheet, event="foreign"))
        rejected = deepcopy(tables)
        with self.assertRaises(ValueError):
            review.evaluate(*tables)
        self.assertEqual(tables, rejected)
        for table in tables:
            table.clear()
        game, = out.games
        self.assertEqual(out.rallies, tuple(before[4]))
        self.assertEqual(game.review, before[-1][0])
        for values in (out.axes, out.primary, out.rallies, out.games, out.missing, out.shortfalls,
                       game.expected, game.lets, game.review.points, game.actual_score, game.differences):
            self.assertIs(type(values), tuple)
        for row in (out, out.total, game, game.expected[0], game.review, game.differences[0]):
            with self.assertRaises(AttributeError):
                setattr(row, fields(row)[0].name, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
