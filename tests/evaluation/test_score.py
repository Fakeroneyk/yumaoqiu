"""TEST-018B b04–07. Synthetic match records only, never a model verdict."""
from collections import Counter
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.rl_evaluation.pairing import Axis, Counts, Rally, Time
from tools.rl_evaluation.score import evaluate
from tools.rl_evaluation.truth import Game, Scene, Source


def ms(value):
    return Time(ms=value)


def batch(singles=5, doubles=5, *, training=True):
    """Recreate the EXP-009 game and scene populations in native event types."""
    sources, scenes, games, rallies = [], [], [], []
    for i in range(20):
        source, event, game = f"{i:064x}", f"e{i:02}", f"g{i:02}"
        axis = Axis(source, 0, -733, Fraction(1, 60000), -733 + 16100 * 60)
        sources.append(Source(axis, f"orig{i}", "test", "validation", (event,)))
        scenes.extend([Scene(source, ms(0), ms(5000), "singles"),
                       Scene(source, ms(5000), ms(10000), "doubles")])
        if training:
            scenes.append(Scene(source, ms(10000), ms(15000), "training"))
        scenes.extend([Scene(source, ms(15000 if training else 10000), ms(16000), "rest"),
                       Scene(source, ms(16000), ms(16100), "dispute")])
        if i >= singles + doubles:
            continue
        start = 0 if i < singles else 5000
        games.append(Game(source, event, game, ms(start), ms(start + 5000),
                          15, (15, 5), True, (0, 0)))
        for n, winner in enumerate(["A"] * 14 + ["B"] * 5 + ["let", "A"]):
            begin = start + n * 200
            rallies.append(Rally(f"r{i:02}_{n:02}", source, event, game,
                                 ms(begin), ms(begin + 200), winner))
    sources.append(Source(replace(axis, source="f" * 64), "dev", "dev", "tune", ("dev",)))
    return sources, scenes, games, rallies


def predict(row, **changes):
    return replace(row, id="p" + row.id, **changes)


class Score(unittest.TestCase):
    def check_trace(self, report, reference, predicted):
        # Reconstruct the population and the denominators from the submitted rows and trace.
        groups = report.events.groups
        pairs = [p for g in groups for p in g.pairs]
        self.assertCountEqual([r.id for r in reference],
                              [p.truth for p in pairs] + [x for g in groups for x in g.missed + g.excluded])
        self.assertCountEqual([r.id for r in predicted],
                              [p.pred for p in pairs] + [x for g in groups for x in g.extra])
        excluded = sum(r.winner == "let" for r in reference)
        expected = Counts("rally", len(reference) - excluded, excluded, len(predicted), len(pairs),
                          sum(r.winner is not None for r in predicted), sum(p.decided for p in pairs),
                          sum(p.correct for p in pairs), sum(p.conflict for p in pairs), 0)
        self.assertEqual(report.events.total, expected)
        self.assertEqual(report.total.counts, expected)
        parts = report.singles, report.doubles, report.unassigned
        self.assertEqual(sum(p.games for p in parts), report.total.games)
        for attr in ("truth", "excluded", "predictions", "matched", "outputs", "decided",
                     "correct", "conflicts", "wrong_kind", "missed", "extra"):
            self.assertEqual(sum(getattr(p.counts, attr) for p in parts), getattr(expected, attr), attr)
            self.assertEqual(sum(getattr(g.counts, attr) for g in groups), getattr(expected, attr), attr)

    def run_ordered(self, tables, predictions):
        args = (*tables, predictions)
        before = tuple(list(t) for t in args)
        report = evaluate(*args)
        self.assertEqual(tuple(list(t) for t in args), before)
        self.check_trace(report, tables[3], predictions)
        self.assertEqual(evaluate(*(tuple(reversed(t)) for t in tables), predictions), report)
        return report

    def test_b04_exp009_totals_mask_singles_error(self):
        tables = batch()
        predictions = []
        for i, r in enumerate(tables[3]):
            game, pos = divmod(i, 21)
            if pos < 18:
                predictions.append(predict(r, winner=r.winner if pos < 14 else None))
            elif r.winner == "let" and game < 2:
                predictions.append(predict(r, winner="A"))
        report = self.run_ordered(tables, predictions)
        self.assertEqual(report, evaluate(*tables, predictions[::-1]))
        self.assertEqual(report.shortfalls, ())
        self.assertEqual(report.disputed, Fraction(2))
        self.assertIs(type(report.training_seconds), Fraction)
        self.assertEqual(report.training_seconds, Fraction(100))
        self.assertEqual(report.training_errors, ())
        self.assertEqual(report.singles.counts, Counts("rally", 100, 5, 92, 90, 72, 70, 70, 0, 0))
        self.assertEqual(report.doubles.counts, Counts("rally", 100, 5, 90, 90, 70, 70, 70, 0, 0))
        self.assertEqual((report.total.counts.missed, report.total.counts.extra), (20, 2))
        self.assertEqual(Counter(x for g in report.events.groups for x in g.extra),
                         Counter(["pr00_19", "pr01_19"]))
        for part, games, pred, accuracy, met in (
            (report.singles, 5, 92, Fraction(70, 72), False),
            (report.doubles, 5, 90, Fraction(70, 70), True),
            (report.total, 10, 182, Fraction(140, 142), True),
        ):
            self.assertEqual(part.games, games)
            self.assertIs(type(part.f1), Fraction)
            self.assertEqual(part.f1, Fraction(36 * games, 20 * games + pred))
            self.assertEqual(part.counts.recall, Fraction(9, 10))
            self.assertEqual(part.counts.coverage, Fraction(7, 10))
            self.assertEqual(part.counts.winner_accuracy, accuracy)
            self.assertIs(part.recall_met, True)
            self.assertIs(part.coverage_met, True)
            self.assertIs(part.accuracy_met, met)

    def test_b04_retransmitted_boundary_and_conflicting_claim(self):
        tables = batch(5, 0)
        points = [r for r in tables[3] if r.winner != "let"]
        rest = [predict(r, winner=r.winner if i < 70 else None) for i, r in enumerate(points[:90]) if i >= 2]
        bridge = predict(points[0], end=points[1].end)
        for second, conflict in ((bridge, 0), (replace(bridge, id="alias"), 0),
                                 (replace(bridge, id="opposite", winner="B"), 1)):
            with self.subTest(second=second.id):
                rows = [bridge, second, *rest]
                report = self.run_ordered(tables, rows)
                self.assertEqual(evaluate(*tables, rows[::-1]), report)
                c = report.singles.counts
                self.assertEqual(c, Counts("rally", 100, 5, 90, 89, 70, 69 - conflict,
                                           69 - conflict, conflict, 0))
                self.assertEqual((c.missed, c.extra), (11, 1))
                self.assertIs(report.singles.recall_met, False)
                self.assertIs(report.singles.coverage_met, False)
                self.assertIs(report.singles.accuracy_met, not conflict)

    def test_b05_game_quota_and_empty_denominators(self):
        for a, b, has_training, missing in (
            (0, 0, False, ("games", "singles", "doubles", "training")),
            (4, 5, True, ("games",)), (9, 1, True, ()), (1, 9, False, ("training",)),
            (10, 0, True, ("doubles",)), (0, 10, False, ("singles", "training")),
        ):
            with self.subTest(singles=a, doubles=b, training=has_training):
                report = self.run_ordered(batch(a, b, training=has_training), [])
                self.assertCountEqual(report.shortfalls, missing)
                self.assertIs(type(report.training_seconds), Fraction)
                self.assertEqual(report.training_seconds, Fraction(100 if has_training else 0))
                for part, n in ((report.singles, a), (report.doubles, b), (report.unassigned, 0),
                                (report.total, a + b)):
                    self.assertEqual(part.games, n)
                    self.assertEqual(part.counts.truth, 20 * n)
                    self.assertEqual(part.f1, Fraction(0) if n else None)
                    self.assertIs(part.recall_met, False if n else None)
                    self.assertIs(part.coverage_met, False if n else None)
                    self.assertIsNone(part.accuracy_met)
                    self.assertIsNone(part.counts.winner_accuracy)
        tables = batch(1, 0)
        rejected = [predict(r, winner=None) for r in tables[3] if r.winner != "let"]
        part = self.run_ordered(tables, rejected).singles
        self.assertEqual(part.f1, Fraction(1))
        self.assertIs(part.recall_met, True)
        self.assertIs(part.coverage_met, False)
        self.assertIsNone(part.accuracy_met)

    def test_b05_independent_thresholds_exact_and_one_short(self):
        tables = batch(5, 0)
        truth = [r for r in tables[3] if r.winner != "let"]
        for hit, decided, wrong, recall, coverage, accurate in (
            (90, 70, 0, True, True, True), (89, 70, 0, False, True, True),
            (90, 69, 0, True, False, True), (100, 100, 2, True, True, True),
            (100, 100, 3, True, True, False),
        ):
            with self.subTest(hit=hit, decided=decided, wrong=wrong):
                rows = [predict(r, winner="B" if i < wrong else r.winner if i < decided else None)
                        for i, r in enumerate(truth[:hit])]
                part = self.run_ordered(tables, rows).singles
                self.assertEqual(part.counts.winner_accuracy, Fraction(decided - wrong, decided))
                self.assertIs(part.recall_met, recall)
                self.assertIs(part.coverage_met, coverage)
                self.assertIs(part.accuracy_met, accurate)

    def test_b05_weight_by_rows_instead_of_averaging_games(self):
        tables = batch(2, 0)
        games, points = tables[2:]
        # Replace the second game by a legal 21 to 19. Match 20/20 and 32/40.
        games[1] = replace(games[1], target=21, final=(21, 19))
        points[21:] = [replace(points[21], id=f"long{i}", start=ms(100*i), end=ms(100*i + 100), winner=side)
                       for i, side in enumerate("A" * 20 + "B" * 19 + "A")]
        scoring = [r for r in points if r.winner != "let"]
        rows = [predict(r, winner=r.winner if i < 36 else None) for i, r in enumerate(scoring[:52])]
        part = self.run_ordered(tables, rows).singles
        self.assertEqual(part.counts.recall, Fraction(52, 60))
        self.assertEqual(part.counts.coverage, Fraction(36, 60))
        self.assertIs(part.recall_met, False)
        self.assertIs(part.coverage_met, False)
        rows = [predict(r) for r in scoring] + [predict(points[19], winner="A")]
        part = self.run_ordered(tables, rows).singles
        self.assertEqual(part.counts.winner_accuracy, Fraction(60, 61))
        self.assertIs(part.accuracy_met, True)

    def test_b06_class_from_reference_key_not_clock_or_game_alone(self):
        tables = batch(1, 1)
        sources, _, games, truth = tables
        # Two events share one recording and a game name. The other camera remains registered.
        main, alternate = sources[0].axis.source, sources[1].axis.source
        sources[0] = replace(sources[0], events=("e00", "e01"))
        games[1] = replace(games[1], source=main, game="g00")
        truth[21:] = [replace(r, source=main, game="g00") for r in truth[21:]]
        point = predict(truth[21])
        rows = [point, replace(point, id="wrong_event", event="missing"),
                replace(point, id="wrong_game", game="missing"),
                replace(point, id="wrong_view", source=alternate),
                replace(point, id="unscored", event="missing", winner=None),
                replace(point, id="wrong_clock", event="e00")]
        report = self.run_ordered(tables, rows)
        self.assertEqual(report, evaluate(*tables, rows[::-1]))
        self.assertEqual(report.singles.counts, Counts("rally", 20, 1, 1, 0, 1, 0, 0, 0, 0))
        self.assertEqual(report.doubles.counts, Counts("rally", 20, 1, 1, 1, 1, 1, 1, 0, 0))
        self.assertEqual(report.unassigned.counts, Counts("rally", 0, 0, 4, 0, 3, 0, 0, 0, 0))
        self.assertEqual(report.unassigned.games, 0)
        self.assertEqual(report.unassigned.f1, Fraction(0))
        self.assertIsNone(report.unassigned.recall_met)
        self.assertIsNone(report.unassigned.coverage_met)
        self.assertIs(report.unassigned.accuracy_met, False)
        self.assertEqual(report.total.counts.winner_accuracy, Fraction(1, 5))

    def test_b06_tick_contacts_multi_span_and_transmissions(self):
        a, b, c = "b" * 64, "a" * 64, "c" * 64
        axes = [Axis(a, 3, -711, Fraction(1, 60000), 360000 - 711),
                Axis(b, 0, 720, Fraction(1001, 60000), 1080),
                Axis(c, 1, 0, Fraction(1, 1000), 6000)]
        sources = [Source(ax, f"source{i}", "venue", "validation", ()) for i, ax in enumerate(axes)]
        scenes = [Scene(a, ms(i * 1000), ms((i+1) * 1000), "training" if i % 2 else "rest")
                  for i in range(6)]
        scenes.extend([Scene(b, ms(0), Time(pts=780), "training"),
                       Scene(b, ms(1001), Time(pts=1080), "dispute"),
                       Scene(c, ms(0), ms(6000), "rest")])
        tables = sources, scenes, [], []
        intervals = {a: tuple((Fraction(i), Fraction(i+1)) for i in (1, 3, 5)),
                     b: ((Fraction(0), Fraction(1001, 1000)),), c: ()}

        def tick(n):
            return Time(pts=n - 711)

        def claim(key, start, end, *, winner="B", source=a):
            return Rally(key, source, "missing", "unknown", start, end, winner)

        repeated = claim("same", tick(119999), ms(2000))
        candidates = [
            claim("to_edge", ms(250), tick(60000)), claim("between", ms(2000), tick(180000)),
            claim("into", ms(900), tick(60001)), claim("last", tick(359999), ms(6000)),
            repeated, claim("refused", ms(0), ms(6000), winner=None),
            claim("cross", tick(119999), tick(180001)), repeated,
            claim("other", ms(0), ms(6000), source=c),
            claim("fraction", Time(pts=779), ms(1001), source=b),
            claim("outside", Time(pts=780), Time(pts=1080), source=b),
            claim("three", tick(0), tick(360000)), claim("alias", tick(119999), ms(2000)),
        ]

        def exact(source, instant):
            if instant.ms is not None:
                return Fraction(instant.ms, 1000)
            axis = next(item for item in axes if item.source == source)
            return (instant.pts - axis.origin) * axis.base

        for rows in (candidates, candidates[::-1]):
            report = self.run_ordered(tables, rows)
            self.assertEqual(report.disputed, Fraction(300 * 1001, 60000))
            self.assertEqual(report.training, tuple(sorted(intervals.items())))
            self.assertIs(type(report.training_seconds), Fraction)
            self.assertEqual(report.training_seconds, Fraction(4001, 1000))
            expected = []
            for i, row in enumerate(rows):
                start, end = exact(row.source, row.start), exact(row.source, row.end)
                # Independent exhaustive intersections, including one tick on either side.
                overlap = [n for n, (lo, hi) in enumerate(intervals[row.source])
                           if min(hi, end) - max(lo, start) > 0]
                if overlap and row.winner is not None:
                    expected.append((i, row.id, row.source, start, end, min(overlap), max(overlap) + 1))
            self.assertEqual(len(expected), 8)
            self.assertEqual([(e.row, e.id, e.source, e.start, e.end, e.first, e.stop)
                              for e in report.training_errors], expected)
            for error in report.training_errors:
                for stamp in (error.start, error.end):
                    self.assertIs(type(stamp), Fraction)
                for position in (error.row, error.first, error.stop):
                    self.assertIs(type(position), int)
            self.assertEqual(report.total.counts, report.unassigned.counts)
            self.assertEqual((report.total.counts.extra, report.total.counts.outputs), (13, 12))
            self.assertCountEqual(report.shortfalls, ("games", "singles", "doubles"))

    def test_b06_matched_but_extending_into_training(self):
        tables = batch(0, 1)
        points = tables[3]
        points[-1] = replace(points[-1], start=ms(9800), end=ms(10000))
        end = Time(pts=600001 - 733)
        over = predict(points[-1], end=end)
        report = self.run_ordered(tables, [over, over])
        self.assertEqual(report.doubles.counts, Counts("rally", 20, 1, 2, 1, 2, 1, 1, 0, 0))
        self.assertEqual([e.row for e in report.training_errors], [0, 1])
        report = self.run_ordered(tables, [over, replace(over, winner="B", id="opposite")])
        self.assertEqual(report.doubles.counts, Counts("rally", 20, 1, 2, 1, 2, 0, 0, 1, 0))
        self.assertEqual([e.row for e in report.training_errors], [0, 1])
        self.assertEqual(report.training_errors[0].end, Fraction(600001, 60000))

    def test_b07_invalid_predictions_reject_the_entire_batch(self):
        tables = batch(1, 0)
        point = predict(tables[3][0])
        bad = (replace(point, id="tune", source=tables[0][-1].axis.source),
               replace(point, id="unknown", source="d" * 64),
               replace(point, winner="B"), replace(point, id="replay", winner="let"),
               replace(point, id="wrong", start=Time(ms=True)), None,
               object.__new__(Rally), replace(point, start=object.__new__(Time)))
        for i, row in enumerate(bad):
            with self.subTest(case=i), self.assertRaises(ValueError):
                evaluate(*tables, [point, row])
        for table in (iter([point]), None, [point] * 50001):
            with self.assertRaises(ValueError):
                evaluate(*tables, table)
        self.assertEqual(evaluate(*tables, [point]).total.counts.correct, 1)

    def test_b07_read_only_reports(self):
        tables = batch(1, 0)
        row = predict(tables[3][0], start=ms(10000), end=ms(10200))
        rows = [row]
        report = self.run_ordered(tables, rows)
        rows.clear()
        self.assertEqual(report.training_errors[0].id, row.id)
        for record, field in ((report, "shortfalls"), (report.total, "f1"),
                              (report.training_errors[0], "id"), (report.events, "groups")):
            with self.subTest(field=field), self.assertRaises(AttributeError):
                setattr(record, field, None)
        for items in (report.training, report.training[0][1], report.training_errors, report.shortfalls):
            self.assertIs(type(items), tuple)


if __name__ == "__main__":
    unittest.main(verbosity=2)
