"""TEST-018C c01–06. Synthetic pre-review spans and decisions only."""
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import random
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.rl_evaluation import score
from tools.rl_evaluation.pairing import Axis, Rally, Time
from tools.rl_evaluation.scene import evaluate
from tools.rl_evaluation.truth import Scene, Source


A, B, C, D = (x * 64 for x in "abcd")
CLASSES = ("singles", "doubles", "training")
OTHER = ("pending", "candidate", "manual", "skipped", "unscanned")


def view(src, ticks, *, origin=0, base=Fraction(1, 1000), events=(), recording=None):
    axis = Axis(src, 0, origin, base, origin + ticks)
    return Source(axis, recording or src, "venue", "validation", events)


def row(start, end, label, src=A):
    return Scene(src, Time(ms=start), Time(ms=end), label)


def sections(labels, src=A, step=1000):
    return [row(i * step, (i + 1) * step, name, src) for i, name in enumerate(labels)]


def claim(name, start, end, src=A, winner="A"):
    return Rally(name, src, "wrong", "absent", Time(ms=start), Time(ms=end), winner)


class SceneCounts(unittest.TestCase):
    def test_c01_exp009_population_and_input_order(self):
        keys = [f"{i:064x}" for i in range(20)]
        sources = [view(k, 16100, events=(f"e{i}",)) for i, k in enumerate(keys)]
        refs, auto = [], []
        for key in keys:
            refs.extend(sections(CLASSES, key, 5000))
            refs.extend((row(15000, 16000, "rest", key), row(16000, 16100, "dispute", key)))
            for j, name in enumerate(CLASSES):
                t = j * 5000
                auto.extend((row(t, t + 3600, name, key),
                             row(t + 3600, t + 4000, CLASSES[(j + 1) % 3], key),
                             row(t + 4000, t + 4500, "pending", key)))
        tables = sources, keys, refs, auto, []
        original = deepcopy(tables)
        out = evaluate(*tables)
        self.assertEqual(tables, original)
        self.assertEqual(out.predictions, tuple(auto))
        reverse = evaluate(*(tuple(reversed(table)) for table in tables))
        self.assertEqual(reverse, replace(out, predictions=tuple(reversed(auto))))
        self.assertEqual((out.primary, out.mixed, out.shortfalls), (tuple(keys), tuple(keys), ()))
        for j, name in enumerate(CLASSES):
            part = getattr(out, name)
            self.assertEqual((part.segments, part.ground, part.judged, part.correct, part.wrong,
                              part.rejected, part.reported), (20, 100, 80, 72, 8, 20, 80))
            expected = {name: 72, CLASSES[(j + 1) % 3]: 8, "pending": 10, "unscanned": 10}
            self.assertEqual(part.confusion, tuple(sorted(expected.items())))
            self.assertEqual((part.coverage, part.accuracy, part.precision, part.recall),
                             (Fraction(4, 5), Fraction(9, 10), Fraction(9, 10), Fraction(18, 25)))
            self.assertIs(part.coverage_met, True)
            self.assertIs(part.accuracy_met, True)
        self.assertEqual(out.rest, (("unscanned", 20),))
        self.assertEqual((out.dispute, out.disputed), ((("unscanned", 2),), 2))
        self.assertFalse(any(t.excluded for t in out.transitions))
        self.assertEqual(Counter((t.truth is None, t.predicted is None, t.delta) for t in out.transitions),
                         {(False, False, Fraction(-7, 5)): 40, (True, False, None): 20,
                          (False, True, None): 20})

    def test_c02_exact_thresholds_and_one_ms_short(self):
        for i, name in enumerate(CLASSES):
            wrong = CLASSES[(i + 1) % 3]
            for judged, correct in ((800, 720), (799, 720), (800, 719)):
                with self.subTest(name=name, judged=judged, correct=correct):
                    auto = [row(0, correct, name), row(correct, judged, wrong)]
                    out = evaluate([view(A, 1000)], [A], sections([name]), auto, [])
                    part = getattr(out, name)
                    self.assertEqual(part.coverage, Fraction(judged, 1000))
                    self.assertEqual(part.accuracy, Fraction(correct, judged))
                    self.assertIs(part.coverage_met, judged == 800)
                    self.assertIs(part.accuracy_met, correct == 720)
                    self.assertEqual(getattr(out, wrong).precision, 0)
                    # Nine easy seconds of another class would mask either shortfall in a pooled rate.
                    easy = row(1000, 10000, wrong)
                    mixed = evaluate([view(A, 10000)], [A], [row(0, 1000, name), easy], auto + [easy], [])
                    self.assertEqual(getattr(mixed, name), part)
                    self.assertIs(getattr(mixed, wrong).accuracy_met, True)

    def test_c02_empty_denominators_and_quotas(self):
        for n in (0, 19, 20):
            keys = [A, B, C]
            refs, sources = [], []
            for key, name in zip(keys, CLASSES, strict=True):
                labels = [name, "rest", "dispute"] * n or ["rest"]
                sources.append(view(key, len(labels) * 1000))
                refs.extend(sections(labels, key))
            out = evaluate(sources, keys, refs, [], [])
            self.assertEqual(out.shortfalls, (CLASSES if n < 20 else ()) + ("mixed",))
            self.assertEqual(out.mixed, ())
            for name in CLASSES:
                part = getattr(out, name)
                self.assertEqual(part.segments, n)
                self.assertEqual((part.coverage, part.recall), (Fraction(0),) * 2 if n else (None, None))
                self.assertIs(part.coverage_met, False if n else None)
                for value in (part.accuracy, part.precision, part.accuracy_met):
                    self.assertIsNone(value)

    def test_c03_mixed_clocks_rest_and_dispute(self):
        sources = [view(A, 120000, origin=-11, base=Fraction(1, 60000)),
                   view(B, 120, origin=700, base=Fraction(1001, 60000))]
        refs = [Scene(A, Time(ms=0), Time(pts=59990), "singles"),
                Scene(A, Time(pts=59990), Time(ms=2000), "training"),
                Scene(B, Time(pts=700), Time(ms=1001), "singles"),
                Scene(B, Time(pts=760), Time(pts=761), "rest"),
                Scene(B, Time(pts=761), Time(ms=2002), "dispute")]
        auto = [row(0, 2000, "singles"), row(0, 2002, "singles", B)]
        out = evaluate(sources, [B, A], refs, auto, [])
        ground = Fraction(60001 + 60060, 60000)
        reported = Fraction(120000 + 61061, 60000)
        self.assertEqual((out.singles.correct, out.singles.reported), (ground, reported))
        self.assertEqual(out.singles.precision, ground / reported)
        self.assertEqual(out.training.wrong, Fraction(59999, 60000))
        self.assertEqual(out.rest, (("singles", Fraction(1001, 60000)),))
        self.assertEqual(out.disputed, Fraction(59059, 60000))
        self.assertEqual(out.dispute, (("singles", out.disputed),))
        self.assertEqual(out.mixed, (A,))
        for value in (out.disputed, out.training_seconds, out.singles.precision, out.training.correct):
            self.assertIs(type(value), Fraction)

    def test_c03_every_tick_against_raw_rows(self):
        # Exhaustively count small integer clocks, independently of any endpoint sweep.
        rng = random.Random(1803)
        labels = CLASSES + ("rest", "dispute")
        refs = sections(labels, step=10)
        manual = [row(0, 6, "singles")] * 2 + [row(1, 3, "singles"), row(5, 8, "singles"),
                                               row(7, 9, "pending"), row(8, 10, "training")]
        manual += [row(10 + 2 * j, 12 + 2 * j, name) for j, name in enumerate(OTHER)]
        for case in range(65):
            auto = manual if not case else [
                row(lo, hi, rng.choice(CLASSES + ("rest",) + OTHER))
                for lo, hi in (sorted(rng.sample(range(51), 2)) for _ in range(case % 17))]
            out = evaluate([view(A, 50)], [A], refs, auto, [])
            cuts = sorted(set(range(0, 51, 10)) | {t.ms for r in auto for t in (r.start, r.end)})
            self.assertEqual([(s.start, s.end) for s in out.spans],
                             [(Fraction(x, 1000), Fraction(y, 1000)) for x, y in zip(cuts, cuts[1:])])
            matrix = defaultdict(Counter)
            actual = []
            for s in out.spans:
                self.assertEqual(s.source, A)
                self.assertIs(type(s.active), int)
                actual.extend([(s.truth, s.label, s.active)] * int(1000 * (s.end - s.start)))
            for tick in range(50):
                hits = [r.label for r in auto if r.start.ms <= tick < r.end.ms]
                expected = ("conflict" if len(set(hits)) > 1 else hits[0] if hits else "unscanned")
                ref = labels[tick // 10]
                self.assertEqual(actual[tick], (ref, expected, len(hits)), (case, tick))
                matrix[ref][expected] += 1
            for name in labels:
                part = getattr(out, name)
                observed = part.confusion if name in CLASSES else part
                counts = matrix[name]
                self.assertEqual(observed, tuple((k, Fraction(v, 1000)) for k, v in sorted(counts.items())))
                if name in CLASSES:
                    judged = sum(counts[k] for k in CLASSES)
                    reported = sum(matrix[k][name] for k in CLASSES + ("rest",))
                    self.assertEqual((part.ground * 1000, part.judged * 1000, part.correct * 1000,
                                      part.reported * 1000), (10, judged, counts[name], reported))

    def edges(self, labels, auto):
        report = evaluate([view(A, len(labels) * 1000)], [A], sections(labels), auto, [])
        return [(t.before, t.after, t.truth, t.predicted, t.delta, t.excluded) for t in report.transitions]

    def test_c04_pair_in_time_order_and_never_bridge_rejections(self):
        s, d, _ = CLASSES
        auto = [row(0, 50, s), row(50, 100, s), row(100, 600, d), row(600, 970, s),
                row(970, 3650, d), row(3650, 4050, s), row(4050, 5000, d)]
        # The second S->D edge is closer to 1s. The first must still be selected.
        self.assertEqual(self.edges([s, d, s, d, "rest"], auto), [
            (s, d, 1, Fraction(1, 10), Fraction(-9, 10), False),
            (d, s, 2, Fraction(3, 5), Fraction(-7, 5), False),
            (s, d, 3, Fraction(97, 100), Fraction(-203, 100), False),
            (d, s, None, Fraction(73, 20), None, False),
            (d, "rest", 4, None, None, False),
            (s, d, None, Fraction(81, 20), None, False)])
        for name in OTHER + ("conflict",):
            auto = [row(0, 700, s), row(800, 2100, d), row(2100, 3000, "rest")]
            auto.extend([row(700, 800, x) for x in ((s, d) if name == "conflict" else (name,))])
            self.assertEqual(self.edges([s, d, "rest"], auto),
                             [(s, d, 1, None, None, False),
                              (d, "rest", 2, Fraction(21, 10), Fraction(1, 10), False)])

    def test_c04_exclude_disputed_edges_and_isolate_blocks(self):
        s, d, t = CLASSES
        auto = [row(0, 500, s), row(500, 1000, d), row(1000, 2000, s), row(2000, 3000, d)]
        self.assertEqual(self.edges(["dispute", s, d], auto),
                         [(s, d, None, Fraction(1, 2), None, True),
                          (d, s, None, 1, None, True), (s, d, 2, 2, 0, False)])
        auto = sections([s, s, d, s, d])
        self.assertEqual(self.edges([s, d, "dispute", t, s], auto),
                         [(s, d, 1, None, None, False), (s, d, None, 2, None, True),
                          (d, s, None, 3, None, True), (s, d, None, 4, None, False),
                          (t, s, 4, None, None, False)])

    def test_c05_primary_quota_and_all_view_score_errors(self):
        refs = sections(["training", "rest"] * 10)
        refs += sections(["training", "singles"] * 9 + ["training", "dispute"], B)
        auto = sections(["training", "rest"] * 10) + [row(0, 20000, "singles", B)]
        cross = claim("cross", 0, 20000, B)
        rows = [claim("touch", 1000, 2000, B), claim("one", 1000, 2001, B), cross,
                claim("none", 0, 20000, B, None), cross, claim("main", 0, 1)]
        main = view(A, 20000, events=("e",))
        for recording, events in ((A, ("e",)), (B, ("e",)), (A, ())):
            sources = [main, view(B, 20000, recording=recording, events=events)]
            for values in (rows, rows[::-1]):
                out = evaluate(sources, [A], refs, auto, values)
                self.assertEqual(out.shortfalls, CLASSES + ("mixed",))
                self.assertEqual((out.training.segments, out.training.correct), (10, 10))
                self.assertEqual((out.singles.reported, out.disputed, out.mixed), (0, 0, ()))
                self.assertEqual(len(out.transitions), 19)
                self.assertEqual({t.source for t in out.transitions}, {A})
                self.assertEqual({span.source for span in out.spans}, {A, B})
                self.assertEqual(out.predictions, tuple(auto))
                self.assertEqual(out.training_seconds, 20)
                expected = score.evaluate(sources, refs, [], [], values)
                self.assertEqual(out.training_intervals, expected.training)
                self.assertEqual(out.training_errors, expected.training_errors)
                hits = {"one": (1, 2), "cross": (0, 10), "main": (0, 1)}
                self.assertEqual([(e.row, e.id, e.first, e.stop) for e in out.training_errors],
                                 [(i, r.id, *hits[r.id]) for i, r in enumerate(values) if r.id in hits])

    def test_c06_unusable_view_mapping_and_leakage(self):
        a, b = view(A, 1000, events=("one",)), view(B, 1000, events=("two",))
        tune = replace(b, split="tune", venue="dev")
        for i, (sources, primary) in enumerate((
                ([a], []), ([a], [A, A]), ([a], [B]), ([a, b], [A]),
                ([a, tune], [A, B]), ([a, a], [A]),
                ([a, replace(b, recording=A, events=())], [A, B]),
                ([a, replace(b, events=a.events)], [A, B]),
                ([a, replace(b, recording=A)], [A]),
                ([a, replace(b, recording=A, events=(), venue="other")], [A]),
                ([a, b, view(C, 1000, events=("one", "two"))], [A, B]),
                ([a, b, view(C, 1000, recording=A, events=("two",))], [A, B]),
                ([a, b, view(C, 1000, events=("one",)),
                  view(D, 1000, recording=C, events=("two",))], [A, B]),
                ([a, tune], [A, D]), ([a, replace(tune, venue="venue")], [A]),
                ([a, replace(tune, recording=A)], [A]), ([a, replace(tune, events=("one",))], [A]))):
            refs = [row(0, 1000, "rest", x.axis.source) for x in sources if x.split == "validation"]
            with self.subTest(case=i), self.assertRaises(ValueError):
                evaluate(sources, primary, refs, [], [])

    def test_c06_reject_whole_batch_and_incomplete_records(self):
        source, tune = view(A, 1000), replace(view(B, 1000), split="tune", venue="dev")
        ref, pred = row(0, 1000, "singles"), row(0, 500, "pending")
        point = claim("p", 0, 1)
        tables = [[source, tune], [A], [ref], [pred], [point]]
        bad = [
            ([object.__new__(Source)], [replace(source, axis=object.__new__(Axis))],
             [replace(source, axis=replace(source.axis, base=0.001))],
             [replace(source, axis=replace(source.axis, base=Fraction(0)))]),
            ([None], [False], [object()]),
            ([], [pred], [object.__new__(Scene)], [replace(ref, end=object.__new__(Time))],
             [ref, replace(ref, source=B)],
             *([row(0, 500, "singles"), row(x, 1000, name)] for x, name in
               ((500, "singles"), (499, "training"), (501, "training")))),
            ([pred, object.__new__(Scene)], [replace(pred, start=object.__new__(Time))],
             [replace(pred, start=Time(ms=True))], [replace(pred, end=Time(ms=1200))],
             [replace(pred, source=B)], [replace(pred, source=C)], [replace(pred, end=pred.start)],
             *([replace(pred, label=x)] for x in ("unknown", "dispute", "conflict", None, True))),
            ([point, object.__new__(Rally)], [replace(point, end=object.__new__(Time))],
             [point, replace(point, winner="B")], [replace(point, source=B)],
             [replace(point, winner="let")], [replace(point, start=Time(pts=False))])]
        for i, replacements in enumerate(bad):
            n = 2048 if i < 2 else 50000
            for j, table in enumerate((*replacements, iter(tables[i]), [tables[i][0]] * (n + 1))):
                with self.subTest(table=i, case=j), self.assertRaises(ValueError):
                    evaluate(*tables[:i], table, *tables[i+1:])
        with self.assertRaises(ValueError):
            evaluate([source, replace(view(B, 1000), recording=A)], [A], [ref], [], [])
        self.assertEqual(evaluate(*tables).singles.ground, 1)

    def test_c06_snapshot_and_read_only_results(self):
        refs = sections(["singles", "training"])
        tables = [[view(A, 2000)], [A], refs, refs[::-1], [claim("late", 0, 1001)]]
        original = deepcopy(tables)
        out = evaluate(*tables)
        self.assertEqual(tables, original)
        for table in tables:
            table.clear()
        self.assertEqual(out.predictions, tuple(original[3]))
        for obj, name in ((out, "training"), (out.singles, "correct"), (out.spans[0], "active"),
                          (out.transitions[0], "truth"), (out.training_errors[0], "first")):
            with self.assertRaises(AttributeError):
                setattr(obj, name, None)
        for items in (out.primary, out.predictions, out.spans, out.singles.confusion,
                      out.singles.confusion[0], out.transitions, out.training_intervals,
                      out.training_intervals[0][1], out.training_errors, out.rest,
                      out.dispute, out.mixed, out.shortfalls):
            self.assertIs(type(items), tuple)


if __name__ == "__main__":
    unittest.main(verbosity=2)
