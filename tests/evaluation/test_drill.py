"""TEST-018D d01–06. Offline, synthetic fixed-drill cohorts only."""
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.rl_evaluation.drill import Attempt, Estimate, Group, evaluate
from tools.rl_evaluation.pairing import Axis, Time
from tools.rl_evaluation.truth import Scene, Source


A, B, C = (x * 64 for x in "abc")
REASONS = ("bad_feed", "wait", "retrieve", "occluded", "refeed", "no_ball",
           "rotation", "rest", "replay", "feeder")
TEN = ("ok",) * 5 + ("fail", "miss", "bad_feed", "bad_feed", "occluded")


def view(src=A, events=("one",)):
    return Source(Axis(src, 0, -30, Fraction(1, 60000), 59970), src, "gym", "validation", events)


def training(src=A):
    return Scene(src, Time(ms=0), Time(ms=1000), "training")


def attempts(labels):
    return tuple(Attempt(str(i), label) for i, label in enumerate(labels))


def group(i=0, labels=TEN):
    return Group(f"g{i}", A, "p", Time(ms=20 * i), Time(ms=20 * i + 20), attempts(labels))


def output(i=0, count=7, details=None):
    return Estimate(f"e{i}", A, f"g{i}", "p", count, details)


def report(groups, rows):
    return evaluate([view()], [A], [training()], groups, rows)


class DrillCounts(unittest.TestCase):
    def test_d01_exp009_cohort(self):
        groups = [group(i) for i in range(20)]
        rows = [output(i, 8 if i < 18 else 9) for i in range(19)]
        out = report(groups, rows)
        self.assertEqual((out.within_one, out.counted, out.missed, out.extra), (18, 19, 1, ()))
        self.assertIs(out.quota_met, True)
        self.assertEqual(out.attempts, tuple(sorted(Counter(TEN * 20).items())))
        self.assertEqual(out.unassessed, tuple(g.id for g in groups))
        self.assertEqual(out.confusion, ())
        for i, item in enumerate(out.groups):
            self.assertEqual((item.group, item.valid, item.success_rate), (groups[i], 7, Fraction(5, 7)))
            self.assertIs(type(item.success_rate), Fraction)
            self.assertEqual(item.error, 1 if i < 18 else 2 if i == 18 else None)
            self.assertIs(item.within_one, i < 18)
            self.assertEqual((item.confusion, item.missing_attempts, item.extra_attempts), (None,) * 3)
        mixed = report(groups, [replace(rows[0], player="coach"), *rows[1:], rows[1]])
        self.assertEqual((mixed.within_one, mixed.missed, mixed.wrong_player, mixed.ambiguous),
                         (16, 2, 1, 1))
        self.assertEqual(mixed.extra, (0, 1, 19))
        self.assertIs(mixed.quota_met, False)
        rejected = report(groups, [output(0, None), *rows[1:]])
        self.assertEqual((rejected.within_one, rejected.rejected, rejected.extra), (17, 1, ()))
        self.assertIs(rejected.quota_met, False)

    def test_d02_quota_and_signed_error(self):
        groups = [group(i) for i in range(21)]
        rows = [output(i) for i in range(20)]
        for n in range(20):
            out = report(groups[:n], rows)
            self.assertEqual((out.shortfall, out.within_one, out.extra), (20 - n, n, tuple(range(n, 20))))
            self.assertIsNone(out.quota_met)
        with self.assertRaises(ValueError):
            report(groups, rows)
        for n in range(17, 21):
            errors = [(-1, 0, 1)[i % 3] if i < n else (-2, 2)[i % 2] for i in range(20)]
            out = report(groups[:20], [output(i, 7 + e) for i, e in enumerate(errors)])
            self.assertEqual([item.error for item in out.groups], errors)
            self.assertEqual((out.shortfall, out.within_one), (0, n))
            self.assertIs(out.quota_met, n >= 18)

    def test_d02_valid_failures_and_exclusions(self):
        for valid in ("ok", "fail", "miss"):
            labels = (*REASONS, valid)
            out = report([group(labels=labels)], [output(count=0)])
            row, = out.groups
            self.assertEqual((row.valid, row.error, row.success_rate), (1, -1, int(valid == "ok")))
            self.assertIs(type(row.success_rate), Fraction)
            self.assertIs(row.within_one, True)
            self.assertEqual(out.attempts, tuple((k, 1) for k in sorted(labels)))
        for labels in ((), REASONS, ("occluded",)):
            with self.assertRaises(ValueError):
                report([group(), group(1, labels)], [output()])

    def test_d03_exhaustive_transmissions(self):
        # Directly filter each reference against all raw rows, including duplicates.
        groups = [group(1), group()]
        options = [output(), replace(output(), id="again"), replace(output(count=9), id="two"),
                   replace(output(count=None), id="none"), replace(output(), id="w", player="q"),
                   output(1), output(3), replace(output(), id="side", source=B)]
        for n in range(4):
            for rows in product(options, repeat=n):
                out = evaluate([view(), view(B)], [A], [training(A), training(B)], groups, rows)
                self.assertEqual(out.predictions, rows)
                consumed, states = set(), Counter()
                for i, ref in enumerate(groups):
                    hits = [k for k, x in enumerate(rows) if x.source == ref.source and x.group == ref.id]
                    same = tuple(k for k in hits if rows[k].player == ref.player)
                    wrong = tuple(k for k in hits if k not in same)
                    states["wrong"] += len(wrong)
                    value = None
                    if len(same) == 1:
                        consumed.add(same[0])
                        value = rows[same[0]].count
                        status = "rejected" if value is None else "counted"
                    else:
                        status = "ambiguous" if same else "missed"
                    states[status] += 1
                    item = out.groups[i]
                    self.assertEqual((item.group, item.rows, item.wrong_rows, item.status),
                                     (ref, same, wrong, status), rows)
                    self.assertEqual(item.error, None if value is None else value - 7)
                    self.assertIs(item.within_one, value == 7)
                for name in ("counted", "rejected", "ambiguous", "missed"):
                    self.assertEqual(getattr(out, name), states[name])
                self.assertEqual(out.wrong_player, states["wrong"])
                self.assertEqual(out.extra, tuple(k for k in range(n) if k not in consumed))

    def test_d04_exact_boundaries(self):
        # PTS 30,000 is 0.5005 s after the first frame. Keep fractional milliseconds.
        start, split, stop = Time(ms=10), Time(pts=30000), Time(ms=900)
        refs = [Scene(A, Time(pts=-30), start, "rest"), Scene(A, start, stop, "training"),
                Scene(A, stop, Time(pts=59970), "dispute")]
        a = replace(group(), start=Time(pts=570), end=split)
        b = replace(group(1), start=split, end=Time(pts=53970))
        other = replace(a, id="q", player="partner")
        out = evaluate([view()], [A], refs[::-1], [b, other, a], [output(1), output()])
        self.assertEqual(tuple(item.group for item in out.groups), (b, other, a))
        self.assertEqual(out.counted, 2)
        for changed in (replace(a, start=Time(pts=569)), replace(b, end=Time(pts=53971)),
                        replace(a, end=start), replace(a, start=stop), replace(b, start=Time(ms=500)),
                        replace(b, start=Time(pts=29999)), replace(a, end=Time(pts=30001))):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                evaluate([view()], [A], refs, [changed, b if changed.id == a.id else a], [])
        for excluded in ("rest", "dispute", "singles"):
            divider = [Scene(A, Time(ms=0), Time(ms=100), "training"),
                       Scene(A, Time(ms=100), Time(ms=101), excluded),
                       Scene(A, Time(ms=101), Time(ms=1000), "training")]
            with self.assertRaises(ValueError):
                evaluate([view()], [A], divider, [a], [])

    def test_d04_registration_and_primary_view(self):
        main, side = view(events=("one", "two")), view(B)
        tune = replace(view(C, ("tune",)), venue="dev", split="tune")
        refs = [training(), training(B)]
        tables = ([main, side, tune], [A], refs, [group()], [output()])
        self.assertEqual(evaluate(*tables).counted, 1)
        for i, value in ((0, [main, side, replace(tune, venue="gym")]),
                         (0, [main, side, replace(tune, recording=B)]),
                         (0, [main, side, replace(tune, events=("two",))]),
                         (1, [A, B]), (1, [B]), (1, []), (2, refs[:1]),
                         (3, [replace(group(), source=B)])):
            with self.subTest(i=i, value=value), self.assertRaises(ValueError):
                evaluate(*tables[:i], value, *tables[i + 1:])
        for key in (C, "d" * 64):
            with self.assertRaises(ValueError):
                evaluate(*tables[:3], [replace(group(), source=key)], [])
            with self.assertRaises(ValueError):
                evaluate(*tables[:4], [replace(output(), source=key)])

    def test_d05_confusion_ties_and_missing_evidence(self):
        ref = (Attempt("z", "ok"), Attempt("b", "bad_feed"), Attempt("a", "miss"),
               Attempt("y", "wait"), Attempt("c", "ok"))
        pred = (Attempt("a", "occluded"), Attempt("b", "fail"), Attempt("z", "ok"),
                Attempt("u", "ok"), Attempt("f", "wait"))
        groups = [replace(group(i), attempts=ref) for i in range(6)]
        rows = [output(0, 3, pred), output(1, 3, ref[::-1]), output(2, 0, ()), output(3, 0),
                output(4, 3, pred), output(4, 3, pred), replace(output(5, 3, pred), player="q")]
        out = report(groups, rows)
        a, b, empty, *unassessed = out.groups
        self.assertEqual((a.error, a.missing_attempts, a.extra_attempts), (0, ("y", "c"), ("u", "f")))
        self.assertEqual(a.confusion, (("bad_feed", "fail", 1), ("miss", "occluded", 1), ("ok", "ok", 1)))
        self.assertEqual((b.missing_attempts, b.extra_attempts), ((), ()))
        self.assertEqual(b.confusion, (("bad_feed", "bad_feed", 1), ("miss", "miss", 1),
                                      ("ok", "ok", 2), ("wait", "wait", 1)))
        self.assertEqual((empty.error, empty.confusion, empty.extra_attempts), (-3, (), ()))
        self.assertEqual(empty.missing_attempts, tuple(x.id for x in ref))
        self.assertEqual(out.unassessed, ("g3", "g4", "g5"))
        for item in unassessed:
            self.assertEqual((item.confusion, item.missing_attempts, item.extra_attempts), (None,) * 3)
        self.assertEqual(out.confusion, (("bad_feed", "bad_feed", 1), ("bad_feed", "fail", 1),
                                         ("miss", "miss", 1), ("miss", "occluded", 1),
                                         ("ok", "ok", 3), ("wait", "wait", 1)))
        for count in (2, 4, None):
            with self.assertRaises(ValueError):
                report(groups, [output(count=count, details=pred)])

    def test_d06_invalid_fields_and_boundaries(self):
        g, p = group(), output()
        tables = [[view()], [A], [training()], [g], [p]]
        for i, value in enumerate(tables):
            broken = object.__new__(type(value[0])) if i != 1 else "?"
            for bad in (iter(value), value * ((2048, 2048, 50000, 20, 50000)[i] + 1), [None], [broken]):
                with self.subTest(table=i), self.assertRaises(ValueError):
                    evaluate(*tables[:i], bad, *tables[i + 1:])
        for base in (0.001, Fraction(0), object.__new__(Fraction)):
            with self.assertRaises(ValueError):
                evaluate([replace(view(), axis=replace(view().axis, base=base))], *tables[1:])
        for target, keys in ((g, ("id", "player", "source")), (p, ("id", "group", "player", "source"))):
            for key, bad in product(keys, ("", "non ascii", "x" * 65, False, None)):
                changed = replace(target, **{key: bad})
                with self.subTest(field=key), self.assertRaises(ValueError):
                    if target is g:
                        report([changed], [p])
                    else:
                        report([g], [changed])
        for invalid, count in ((list(g.attempts), 7), ((Attempt("q", "ok"), Attempt("q", "fail")), 2),
                               ((Attempt("s", "ok"), Attempt("x", "unknown")), 1),
                               ((Attempt(False, "ok"),), 1), ((None,), 1),
                               ((object.__new__(Attempt),), 1), ((Attempt("!", "ok"),), 1)):
            with self.assertRaises(ValueError):
                report([replace(g, attempts=invalid)], [])
            with self.assertRaises(ValueError):
                report([g], [output(count=count, details=invalid)])
        with self.assertRaises(ValueError):
            report([g, replace(group(1), id=g.id)], [])
        with self.assertRaises(ValueError):
            report([replace(g, start=object.__new__(Time))], [])
        for n in (-1, True, False, 1.0, 2**31):
            with self.assertRaises(ValueError):
                report([g], [output(count=n)])
        for different in (replace(p, count=None), replace(p, group="other"), replace(p, player="other"),
                          replace(p, attempts=g.attempts)):
            with self.assertRaises(ValueError):
                report([g], [p, different])
        self.assertEqual(report([g], [output(count=2**31 - 1)]).groups[0].error, 2**31 - 8)

    def test_d06_aggregate_attempt_limit(self):
        # Unique in each group. Each transmission contributes its entire detail tuple.
        detail = attempts(("miss",) * 5001)
        with self.assertRaises(ValueError):
            report([replace(group(i), attempts=detail) for i in range(20)], [])
        with self.assertRaises(ValueError):
            report([group()], [output(count=len(detail), details=detail)] * 20)

    def test_d06_immutable_snapshot(self):
        g = group()
        tables = [[view()], [A], [training()], [g], [output(details=g.attempts)]]
        original = deepcopy(tables)
        out = evaluate(*tables)
        self.assertEqual(tables, original)
        for table in tables:
            table.clear()
        row, = out.groups
        self.assertEqual((row.group, out.predictions), (g, tuple(original[-1])))
        for obj, field in ((out, "extra"), (row, "status"), (row.group, "player"),
                           (out.predictions[0], "count"), (row.group.attempts[0], "label")):
            with self.assertRaises(AttributeError):
                setattr(obj, field, None)
        for values in (out.groups, out.predictions, out.extra, out.attempts, out.attempts[0],
                       out.unassessed, out.confusion, out.confusion[0], row.rows, row.wrong_rows,
                       row.missing_attempts, row.extra_attempts, row.confusion, row.confusion[0]):
            self.assertIs(type(values), tuple)


if __name__ == "__main__":
    unittest.main(verbosity=2)
