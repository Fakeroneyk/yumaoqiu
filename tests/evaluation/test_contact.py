"""TEST-018E e01–06. Synthetic pre-review contact cohorts and raw transmissions."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.rl_evaluation.contact import Kind, evaluate
from tools.rl_evaluation.pairing import Axis, Contact, Time
from tools.rl_evaluation.truth import Scene, Source


A, B, C, D = (x * 64 for x in "abcd")


def view(src=A, events=("one",)):
    return Source(Axis(src, 2, -30, Fraction(1, 60000), 2999970), src, "gym", "validation", events)


def span(src=A, start=0, stop=50000, label="singles"):
    return Scene(src, Time(ms=start), Time(ms=stop), label)


def hit(name, ms, kind="drive", *, src=A, player="p", visible=True):
    return Contact(name, src, player, Time(ms=ms), kind, visible)


def report(refs, rows):
    return evaluate([view()], [A], [span()], refs, rows)


def target(out):
    # An unmatched prediction for "other" sorts ahead of the target player "p".
    group, = (g for g in out.events.groups if g.key == (A, "p"))
    return group


def cohort():
    # Only the first two contacts can share a candidate at the 100 ms boundary.
    refs, rows = [], []
    for i in range(120):
        ms = 1200 if i == 1 else 1000 + 400 * i
        kind = "drive" if i < 36 or 90 <= i < 94 else "drop"
        refs.append(hit(f"t{i}", ms, kind, visible=i < 100))
        if i < 95:
            rows.append(hit(f"p{i}", ms + (100 if i < 90 else 101), kind))
    return refs, rows


class ContactCounts(unittest.TestCase):
    def test_e01_exp009_cohort(self):
        refs, rows = cohort()
        out = report(refs, rows)
        counts = out.events.total
        self.assertEqual((counts.truth, counts.excluded, counts.predictions), (100, 20, 95))
        self.assertEqual((counts.matched, counts.missed, counts.extra), (90, 10, 5))
        self.assertEqual((out.shortfall, out.occlusion_rate, out.wrong_rate), (0, Fraction(1, 6), 0))
        self.assertIs(out.quota_met, True)
        self.assertEqual(out.types, (Kind("drive", 40, 36, 0, 0, 0), Kind("drop", 60, 54, 0, 0, 0)))
        self.assertEqual(out.confusion, (("drive", ("drive",), 36), ("drop", ("drop",), 54)))
        self.assertEqual(out.extra, tuple(range(90, 95)))
        for rate in (out.occlusion_rate, out.wrong_rate, *(k.wrong_rate for k in out.types)):
            self.assertIs(type(rate), Fraction)
        group, = out.events.groups
        self.assertEqual(group.excluded, tuple(t.id for t in refs[100:]))
        self.assertEqual(group.missed, tuple(t.id for t in refs[90:100]))
        self.assertEqual(group.extra, tuple(p.id for p in rows[90:]))
        self.assertEqual([(p.truth, p.pred, p.value) for p in group.pairs],
                         [(f"t{i}", f"p{i}", Fraction(1, 10)) for i in range(90)])

    def test_e02_duplicate_at_shared_endpoint(self):
        refs, rows = cohort()
        for duplicate, extra in ((rows[0], 1), (hit("a", 1100), 0), (hit("z", 1100, "drop"), 1)):
            with self.subTest(duplicate=duplicate):
                out = report(refs, [rows[0], duplicate, *rows[2:]])
                counts = out.events.total
                self.assertEqual((counts.matched, counts.missed, counts.extra), (89, 11, 6))
                self.assertEqual(out.extra, (extra, 90, 91, 92, 93, 94))
                self.assertIs(out.quota_met, False)
                pair = target(out).pairs[0]
                self.assertEqual(pair.transmissions, tuple(sorted(("p0", duplicate.id))))
                self.assertEqual((pair.pred, pair.truth), (pair.transmissions[0], "t0"))
                wrong = int(duplicate.kind != "drive")
                self.assertEqual((counts.conflicts, counts.wrong_kind), (wrong, wrong))
        # Near-identical but distinct instants must remain independently eligible.
        out = report(refs, [hit("l", 1099), hit("r", 1101), *rows[2:]])
        self.assertIs(out.quota_met, True)
        self.assertEqual([p.value for p in target(out).pairs[:2]],
                         [Fraction(99, 1000), Fraction(-99, 1000)])

    def test_e02_signed_exact_deltas_and_minimum_error(self):
        ref = hit("t", 1000)
        for sign, step in product((-1, 1), (5999, 6000, 6001)):
            predicted = replace(hit("m", 0), at=Time(pts=59970 + sign * step))
            for left, right, direction in ((ref, predicted, sign), (predicted, ref, -sign)):
                out = report([left], [right])
                group, = out.events.groups
                if step <= 6000:
                    pair, = group.pairs
                    self.assertEqual(pair.value, Fraction(direction * step, 60000))
                    self.assertIs(type(pair.value), Fraction)
                    self.assertEqual(out.extra, ())
                else:
                    self.assertEqual((group.pairs, group.missed, out.extra), ((), (left.id,), (0,)))
        # Maximize cardinality before minimizing error. Never favor the correct label.
        refs = [ref, hit("u", 1150)]
        rows = [hit("a", 900), hit("b", 1060, "drop")]
        out = report(refs, rows)
        self.assertEqual([p.pred for p in target(out).pairs], ["a", "b"])
        out = report(refs, rows + [hit("c", 1120)])
        self.assertEqual([(p.pred, p.value) for p in target(out).pairs],
                         [("b", Fraction(3, 50)), ("c", Fraction(-3, 100))])
        self.assertEqual((out.extra, out.wrong_rate), ((0,), Fraction(1, 2)))

    def test_e03_exhaustive_transmission_order(self):
        # Compute the consumed row from raw IDs, independently of the pairing records.
        options = [hit("z", 1000), hit("a", 1000, "drop"), hit("b", 1000, "unknown"),
                   hit("c", 1000, player="other"), hit("d", 1101)]
        for n in range(4):
            for rows in product(options, repeat=n):
                out = report([hit("t", 1000)], rows)
                eligible = [(r.id, i) for i, r in enumerate(rows) if r.player == "p" and r.at.ms == 1000]
                used = min(eligible)[1] if eligible else None
                claims = tuple(sorted({rows[i].kind for _, i in eligible}))
                self.assertEqual(out.extra, tuple(i for i in range(n) if i != used), rows)
                self.assertEqual(out.confusion, (("drive", claims, 1),) if claims else ())
                self.assertEqual(out.events.total.matched, int(bool(claims)))
                self.assertEqual(out.events.total.conflicts, int(len(claims) > 1))
                if claims:
                    pair, = target(out).pairs
                    self.assertEqual(pair.transmissions, tuple(sorted(name for name, _ in eligible)))
                    self.assertEqual(out.wrong_rate, int(claims != ("drive",)))
                else:
                    self.assertIsNone(out.wrong_rate)

    def test_e03_confusion_and_missing_denominators(self):
        refs = [hit("t", 1000), hit("u", 2000), hit("v", 3000), hit("w", 4000, "conflict"),
                hit("x", 5000, "drop"), hit("y", 6000, "lob", visible=False)]
        rows = [hit("z", 1000), hit("a", 1000, "drop"), hit("b", 2000, "unknown"),
                hit("c", 3000), hit("k", 3000), hit("d", 4000, "conflict"), hit("e", 6000)]
        out = report(refs, rows)
        self.assertEqual(out.types, (Kind("conflict", 1, 1, 0, 0, 0),
                                     Kind("drive", 3, 3, 2, 1, Fraction(2, 3)),
                                     Kind("drop", 1, 0, 0, 0, None)))
        self.assertEqual(out.confusion, (("conflict", ("conflict",), 1), ("drive", ("drive",), 1),
                                         ("drive", ("drive", "drop"), 1), ("drive", ("unknown",), 1)))
        self.assertEqual((out.wrong_rate, out.extra), (Fraction(1, 2), (0, 4, 6)))
        for subset, rate in ((refs[-1:], 1), ([], None)):
            out = report(subset, [])
            self.assertEqual((out.types, out.confusion, out.occlusion_rate), ((), (), rate))
            self.assertIsNone(out.wrong_rate)
            self.assertIsNone(out.quota_met)
            self.assertEqual(out.shortfall, 100)

    def test_e04_quota(self):
        refs, rows = cohort()
        for n in (1, 89, 90, 99):
            out = report(refs[:n] + refs[100:], rows)
            self.assertEqual((out.shortfall, out.events.total.matched), (100 - n, min(90, n)))
            self.assertIsNone(out.quota_met)
        with self.assertRaises(ValueError):
            report([*refs[:100], replace(refs[100], visible=True)], rows)

    def test_e04_active_boundaries_and_uncensored_outputs(self):
        views = [view(), view(B)]
        scenes = [span(A, 0, 1000, "rest"), span(A, 1000, 2000, "training"),
                  span(A, 2000, 3000, "dispute"), span(A, 3000, 4000, "doubles"),
                  span(A, 4000, 50000, "rest"), span(B)]
        refs = [hit("t", 1000), hit("u", 1999), hit("v", 3000), hit("w", 3999)]
        rows = [hit("a", 900), hit("b", 2000), hit("c", 3000, src=B),
                hit("d", 3000, player="q"), hit("e", 4000), hit("f", 45000)]
        out = evaluate(views, [A], scenes[::-1], refs, rows)
        self.assertEqual((out.events.total.matched, out.extra), (3, (2, 3, 5)))
        self.assertEqual(target(out).missed, ("v",))
        for item in (hit("x", 999), hit("x", 2000), hit("x", 4000), hit("x", 1500, src=B)):
            for visible in (True, False):
                with self.subTest(item=item, visible=visible), self.assertRaises(ValueError):
                    evaluate(views, [A], scenes, [replace(item, visible=visible)], rows)

    def test_e05_partition_and_tables(self):
        main, side = view(events=("one", "two")), view(B)
        tune = replace(view(C, ("tune",)), venue="dev", split="tune")
        scenes = [span(), span(B)]
        ref, row = hit("t", 1000), hit("u", 1000)
        tables = [[main, side, tune], [A], scenes, [ref], [row]]
        self.assertEqual(evaluate(*tables).axes, (main.axis, side.axis))
        for i, bad in ((0, [main, side, replace(tune, recording=B)]),
                       (0, [main, side, replace(tune, venue="gym")]),
                       (0, [main, side, replace(tune, events=("one",))]), (0, [main, main]),
                       (1, []), (1, [A, A]), (1, [A, B]), (1, [B]), (2, [span()]),
                       (2, [span(A, 1), span(B)]), (3, [replace(ref, source=C)]),
                       (4, [replace(row, source=C)])):
            with self.subTest(table=i, value=bad), self.assertRaises(ValueError):
                evaluate(*tables[:i], bad, *tables[i + 1:])
        for i, limit in enumerate((2048, 2048, 50000, 10000, 50000)):
            first = tables[i][0]
            missing = object.__new__(type(first)) if i != 1 else None
            for bad in (iter(tables[i]), [first] * (limit + 1), [missing], [object()]):
                with self.subTest(table=i), self.assertRaises(ValueError):
                    evaluate(*tables[:i], bad, *tables[i + 1:])

    def test_e05_fields_and_duplicate_payload(self):
        ref, row = hit("t", 1000), hit("u", 1000)
        tick = Time(pts=59970)
        for at in (Time(ms=True), Time(pts=False), Time(ms=50000), Time(pts=2999970),
                   Time(ms=1000, pts=59970), Time(), object.__new__(Time), 1000):
            with self.subTest(at_type=type(at)), self.assertRaises(ValueError):
                report([replace(ref, at=at)], [row])
            with self.assertRaises(ValueError):
                report([ref], [replace(row, at=at)])
        for bad in (replace(ref, kind="unknown"), replace(ref, visible=1),
                    replace(ref, id="x" * 65), replace(ref, player=[]), replace(ref, source=D)):
            with self.assertRaises(ValueError):
                report([bad], [row])
        for bad in (replace(row, visible=False), replace(row, at=tick), replace(row, player="q"),
                    replace(row, visible=1), replace(row, kind="drop")):
            with self.assertRaises(ValueError):
                report([ref], [row, bad])
        with self.assertRaises(ValueError):
            report([ref], [replace(row, visible=False)])
        with self.assertRaises(ValueError):
            report([ref, replace(ref, at=Time(ms=2000))], [])
        with self.assertRaises(ValueError):
            report([ref, replace(ref, at=tick, id="other", player="q", visible=False)], [])

    def test_e06_mixed_axes_order_and_snapshot(self):
        other = replace(view(C, ("two",)), axis=Axis(C, 3, 17, Fraction(1, 1000), 50017))
        views = [other, view(B), view()]
        refs = [hit("a", 1000), hit("b", 2000), hit("c", 1000, "drop", src=C)]
        rows = [hit("b", 2000, player="q"), replace(hit("z", 0), at=Time(pts=59971)),
                hit("s", 2000, src=B), replace(hit("a", 0, src=C), at=Time(pts=916)),
                hit("a2", 1000, src=C)]
        original = [views, [C, A], [span(C), span(B), span()], refs, rows]
        for reverse in (False, True):
            tables = [t[::-1] if reverse else t[:] for t in original]
            before = deepcopy(tables)
            out = evaluate(*tables)
            self.assertEqual(tables, before)
            for table in tables:
                table.clear()
            self.assertEqual((out.contacts, out.predictions), (tuple(before[3]), tuple(before[4])))
            self.assertEqual((out.primary, out.axes), ((A, C), (view().axis, view(B).axis, other.axis)))
            self.assertEqual(out.extra, (1, 2, 4) if reverse else (0, 2, 3))
            self.assertEqual(target(out).missed, ("b",))
            pairs = [p for g in out.events.groups for p in g.pairs]
            self.assertEqual([(p.truth, p.pred, p.value) for p in pairs],
                             [("a", "z", Fraction(1, 60000)), ("c", "a2", 0)])
            self.assertEqual(out.types, (Kind("drive", 2, 1, 0, 0, 0), Kind("drop", 1, 1, 1, 0, 1)))
            for obj, name in ((out, "extra"), (out.types[0], "truth"), (out.contacts[0], "visible"),
                              (out.predictions[0], "kind"), (pairs[0], "pred"), (out.axes[0], "stream")):
                with self.assertRaises(AttributeError):
                    setattr(obj, name, None)
            for values in (out.axes, out.primary, out.types, out.confusion, out.confusion[0],
                           out.confusion[0][1], out.extra, out.contacts, out.predictions):
                self.assertIs(type(values), tuple)


if __name__ == "__main__":
    unittest.main(verbosity=2)
