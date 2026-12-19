"""TEST-018A p01–04 and p06. Synthetic event records only, no media or release verdict."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.rl_evaluation.pairing import Axis, Time, Rally, Contact, match_contacts, match_rallies
from tools.rl_evaluation import assign


SOURCE = "a" * 64
OTHER = "b" * 64
BASE = Fraction(1, 60000)
STOP = 12_000_000
AXIS = Axis(SOURCE, 0, 0, BASE, STOP)
AXES = (AXIS,)
GROUP = (SOURCE, "event", "g0")


def ms(value):
    return value if isinstance(value, Time) else Time(ms=value)


def rally(label, start=0, end=200, winner="A", *, source=SOURCE, event="event", game="g0"):
    return Rally(label, source, event, game, ms(start), ms(end), winner)


def hit(label, at=0, kind="drop", *, source=SOURCE, player="player", visible=True):
    return Contact(label, source, player, ms(at), kind, visible)


class Pairing(unittest.TestCase):
    def check_counts(self, counts, **expected):
        for name, value in expected.items():
            with self.subTest(field=name):
                found = getattr(counts, name)
                self.assertIs(type(found), type(value))
                self.assertEqual(found, value)

    def check_order(self, match, truth, predictions, axes=AXES):
        # Reverse either table independently. Also check that neither input was sorted in place.
        report = match(axes, truth, predictions)
        for left, right in ((truth[::-1], predictions), (truth, predictions[::-1]),
                            (truth[::-1], predictions[::-1])):
            args = [list(axes[::-1]), list(left), list(right)]
            before = [items.copy() for items in args]
            self.assertEqual(match(*args), report)
            self.assertEqual(args, before)
        self.assertIsInstance(report.groups, tuple)
        for group in report.groups:
            for items in (group.pairs, group.missed, group.excluded, group.extra):
                self.assertIsInstance(items, tuple)
            self.check_counts(group.counts, matched=len(group.pairs), missed=len(group.missed),
                              extra=len(group.extra), excluded=len(group.excluded))
            for pair in group.pairs:
                self.assertIs(type(pair.value), Fraction)
                self.assertEqual(pair.pred, min(pair.transmissions))
        return report

    def test_p01_signed_tick_errors_before_display_rounding(self):
        for origin in (-(1 << 63) + 1, -30000, 0, 42013, (1 << 63) - 1 - STOP):
            axis = Axis(SOURCE, 31, origin, BASE, origin + STOP)
            for delta in (-6001, -6000, -5999, 5999, 6000, 6001):
                with self.subTest(origin=origin, delta=delta):
                    predicted = hit("p", Time(pts=origin + 60000 + delta))
                    group, = match_contacts([axis], [hit("t", 1000)], [predicted]).groups
                    if abs(delta) <= 6000:
                        pair, = group.pairs
                        self.assertIs(type(pair.value), Fraction)
                        self.assertEqual(pair.value, Fraction(delta, 60000))
                    else:
                        self.assertEqual((group.pairs, group.missed, group.extra), ((), ("t",), ("p",)))

    def test_p01_same_instant_and_adjacent_ticks(self):
        axis = Axis(SOURCE, 1, -60, BASE, STOP - 60)
        # First two predictions both mean 1 ms. The third displays 1 ms but is a tick later.
        truth = [hit("t1", 1), hit("t2", Time(pts=1))]
        predicted = [hit("z", 1), hit("a", Time(pts=0)), hit("c", Time(pts=1))]
        group, = self.check_order(match_contacts, truth, predicted, (axis,)).groups
        self.assertEqual([(p.truth, p.pred, p.value) for p in group.pairs],
                         [("t1", "a", 0), ("t2", "c", 0)])
        self.assertEqual(tuple(group.pairs[0].transmissions), ("a", "z"))
        self.assertEqual(group.extra, ("z",))
        truth = [rally("t1", 0, 1), rally("t2", 1, Time(pts=1))]
        predicted = [rally("z", 0, 1), rally("a", Time(pts=-60), Time(pts=0)),
                     rally("c", Time(pts=0), Time(pts=1))]
        group, = self.check_order(match_rallies, truth, predicted, (axis,)).groups
        self.assertEqual([(p.pred, p.value) for p in group.pairs], [("a", 1), ("c", 1)])
        self.assertEqual(group.extra, ("z",))

    def test_p01_nondecimal_clock_and_exclusive_stop(self):
        axis = Axis(SOURCE, 0, 91, Fraction(1001, 60000), 97)
        prediction = hit("p", Time(pts=96))
        pair, = match_contacts([axis], [hit("t", 80)], [prediction]).groups[0].pairs
        self.assertEqual(pair.value, Fraction(205, 60000))
        whole = rally("t", Time(pts=91), Time(pts=97))
        pair, = match_rallies([axis], [whole], [rally("p", 0, 100)]).groups[0].pairs
        self.assertEqual(pair.value, Fraction(6000, 6006))
        with self.assertRaises(ValueError):
            match_contacts([axis], [hit("t", Time(pts=97))], [])

    def test_p02_exact_half_and_touching_endpoints(self):
        truth = [rally("t", 0, 200000)]
        for tick in (STOP // 2 - 1, STOP // 2, STOP // 2 + 1):
            with self.subTest(tick=tick):
                group, = match_rallies(AXES, truth, [rally("p", 0, Time(pts=tick))]).groups
                self.assertEqual([p.value for p in group.pairs],
                                 [Fraction(tick, STOP)] if tick * 2 >= STOP else [])
        self.check_counts(match_rallies(AXES, [rally("t")], [rally("p", 200, 400)]).total,
                          matched=0, missed=1, extra=1, outputs=1, winner_accuracy=Fraction(0))

    def test_p02_group_isolation_exclusions_and_wrong_group_penalties(self):
        axes = (AXIS, Axis(OTHER, 0, 0, BASE, STOP))
        truth = [rally("t"), rally("again", 200, 400, "let")]
        predicted = [rally("p", 200, 400), rally("event", event="other"),
                     rally("game", game="other"), rally("source", source=OTHER)]
        report = self.check_order(match_rallies, truth, predicted, axes)
        self.check_counts(report.total, truth=1, excluded=1, matched=0, outputs=4, extra=4,
                          recall=Fraction(0), coverage=Fraction(0), winner_accuracy=Fraction(0))
        groups = {group.key: group for group in report.groups}
        self.assertEqual(set(groups), {GROUP, (SOURCE, "other", "g0"), (SOURCE, "event", "other"),
                                      (OTHER, "event", "g0")})
        group = groups[GROUP]
        self.assertEqual((group.excluded, group.missed, group.extra), (("again",), ("t",), ("p",)))
        truth = [hit("t"), hit("hidden", 500, visible=False)]
        predicted = [hit("wrong", player="other"), hit("elsewhere", source=OTHER), hit("late", 500)]
        report = self.check_order(match_contacts, truth, predicted, axes)
        self.check_counts(report.total, truth=1, excluded=1, matched=0, extra=3, missed=1,
                          recall=Fraction(0), coverage=None, winner_accuracy=None)
        groups = {g.key: g for g in report.groups}
        self.assertEqual(set(groups), {(SOURCE, "player"), (SOURCE, "other"), (OTHER, "player")})
        self.assertEqual(groups[SOURCE, "player"].excluded, ("hidden",))

    def test_p02_empty_and_predictions_only(self):
        for match, factory in ((match_rallies, rally), (match_contacts, hit)):
            with self.subTest(match=match.__name__):
                empty = match([], [], [])
                self.assertEqual(empty.groups, ())
                self.check_counts(empty.total, truth=0, predictions=0, matched=0, missed=0,
                                  extra=0, recall=None, coverage=None, winner_accuracy=None)
                report = match(AXES, [], [factory("p")])
                self.check_counts(report.total, truth=0, predictions=1, matched=0, extra=1,
                                  recall=None, coverage=None)
                self.assertEqual(report.groups[0].extra, ("p",))

    def test_p02_time_ties_do_not_use_labels_or_ids(self):
        # The later prediction has a smaller ID and the right label. Neither may break a tie.
        balls = [hit("z", 900, "drive"), hit("a", 1100)]
        pair, = self.check_order(match_contacts, [hit("t", 1000)], balls).groups[0].pairs
        self.assertEqual((pair.pred, pair.value, pair.correct), ("z", Fraction(-1, 10), False))
        points = [rally("z", 0, 100, "B"), rally("a", 100, 200)]
        pair, = self.check_order(match_rallies, [rally("t")], points).groups[0].pairs
        self.assertEqual((pair.pred, pair.value, pair.conflict), ("z", Fraction(1, 2), True))

    def test_p03_review_020_retransmission_boundaries(self):
        # Five synthetic 15:5 games. Replace the first two predictions by a single
        # physical interval with equal tIoU against two adjacent points.
        truths = [rally(f"r{i}", 200 * i, 200 * (i + 1),
                        "B" if i % 20 in (1, 4, 8, 12, 16) else "A", game=f"g{i // 20}")
                  for i in range(100)]
        others = [rally(f"p{i}", 200 * i, 200 * (i + 1),
                        truths[i].winner if i < 70 else None, game=f"g{i // 20}")
                  for i in range(2, 90)]
        contacts = [hit(f"t{i}", 10200 + 200 * i if i < 2 else 11000 + 500 * i)
                    for i in range(100)]
        # 88 ordinary matches and five predictions 101 ms too late.
        normal = [hit(f"h{i}", 11000 + 500 * i + (101 if i >= 90 else 0)) for i in range(2, 95)]
        for ids in (["b"], ["b", "b"], ["b", "a"], ["b", "b", "a", "a", "z"],
                    ["b"] * 64, [f"alias_{i}" for i in range(64)]):
            with self.subTest(count=len(ids), aliases=len(set(ids))):
                n = len(ids)
                points = [rally(name, 0, 400) for name in ids]
                report = self.check_order(match_rallies, truths, points + others)
                self.check_counts(report.total, truth=100, matched=89, missed=11, predictions=88 + n,
                                  extra=n - 1, decided=69, correct=69, outputs=68 + n, conflicts=0,
                                  recall=Fraction(89, 100), coverage=Fraction(69, 100),
                                  winner_accuracy=Fraction(69, 68 + n))
                group = next(g for g in report.groups if g.key == GROUP)
                pair = group.pairs[0]
                self.assertEqual((pair.truth, pair.pred, pair.value), ("r0", min(ids), Fraction(1, 2)))
                self.assertEqual(list(pair.transmissions), sorted(ids))
                self.assertEqual(group.missed, ("r1",))
                self.assertCountEqual(group.extra, sorted(ids)[1:])
                balls = [hit(name, 10300) for name in ids]
                report = self.check_order(match_contacts, contacts, balls + normal)
                self.check_counts(report.total, truth=100, matched=89, missed=11, predictions=93 + n,
                                  extra=4 + n, correct=89, wrong_kind=0, conflicts=0,
                                  recall=Fraction(89, 100), coverage=None, winner_accuracy=None)
                group, = report.groups
                self.assertEqual(group.pairs[0].truth, "t0")
                self.assertEqual(list(group.pairs[0].transmissions), sorted(ids))
                self.assertCountEqual(group.extra, sorted(ids)[1:] + [f"h{i}" for i in range(90, 95)])

        contrary = [rally("a", 0, 400), rally("b", 0, 400, "B")]
        report = self.check_order(match_rallies, truths, contrary + others)
        self.check_counts(report.total, truth=100, matched=89, outputs=70, correct=68,
                          decided=68, conflicts=1, extra=1, winner_accuracy=Fraction(68, 70))
        disagree = [hit("a", 10300), hit("b", 10300, "drive")]
        report = self.check_order(match_contacts, contacts, disagree + normal)
        self.check_counts(report.total, matched=89, extra=6, wrong_kind=1, conflicts=1, correct=88)

    def test_p04_unmatched_candidates_can_veto_but_cannot_supply_a_decision(self):
        for winner, other, stop, decided, conflict in (
            (None, "A", 100, False, False),
            ("A", "A", 100, True, False),
            ("A", None, 100, True, False),
            ("A", "B", 99, True, False),
            ("A", "B", 100, False, True),
        ):
            with self.subTest(selected=winner, unselected=other, end=stop):
                predictions = [rally("z", winner=winner), rally("a", 0, stop, other)]
                group, = self.check_order(match_rallies, [rally("t")], predictions).groups
                pair, = group.pairs
                self.assertEqual((pair.pred, pair.value), ("z", 1))
                self.assertIs(pair.conflict, conflict)
                self.assertIs(pair.decided, decided)
                self.assertIs(pair.correct, decided)
                self.check_counts(group.counts, matched=1, extra=1, conflicts=int(conflict),
                                  decided=int(decided), correct=int(decided))
        # The unselected node has two contradictory claims, one matching the selected winner.
        report = match_rallies(AXES, [rally("t")],
                               [rally("p"), rally("a", 0, 100), rally("b", 0, 100, "B")])
        self.check_counts(report.total, conflicts=1, outputs=3, decided=0, correct=0, extra=2)

    def test_p04_other_selected_node_cannot_veto(self):
        truth = [rally("t1"), rally("t2", 200, 400, "B")]
        predictions = [rally("p1"), rally("p2", 0, 400, "B")]
        report = self.check_order(match_rallies, truth, predictions)
        self.check_counts(report.total, matched=2, decided=2, correct=2, conflicts=0)
        self.assertEqual([(p.truth, p.pred) for p in report.groups[0].pairs],
                         [("t1", "p1"), ("t2", "p2")])

    def test_p04_null_wrong_and_repeated_claims(self):
        truth = [rally("t")]
        blank = rally("a", winner=None)
        report = match_rallies(AXES, truth, [blank])
        self.check_counts(report.total, matched=1, decided=0, correct=0, outputs=0,
                          coverage=Fraction(0), winner_accuracy=None)
        report = match_rallies(AXES, truth, [blank, rally("z", winner="B")])
        self.check_counts(report.total, matched=1, extra=1, outputs=1, decided=1, correct=0,
                          conflicts=0, winner_accuracy=Fraction(0))
        pair, = report.groups[0].pairs
        self.assertEqual((pair.pred, pair.decided, pair.correct), ("a", True, False))
        # An adjacent but non-identical interval may supply a separate decision.
        truth = [rally("t1"), rally("t2", 200, 400)]
        report = match_rallies(AXES, truth, [rally("p", 0, 400), rally("q", 0, Time(pts=23999))])
        self.check_counts(report.total, matched=2, outputs=2, decided=2, correct=2, extra=0)

    def test_p04_type_conflict_and_unknown(self):
        truth = [hit("t1"), hit("t2", 300), hit("t3", 600)]
        predictions = [hit("a"), hit("b", 0, "drive"), hit("c", 300, "unknown"),
                       hit("d", 600, "drive")]
        report = self.check_order(match_contacts, truth, predictions)
        self.check_counts(report.total, matched=3, conflicts=1, wrong_kind=3, extra=1, correct=0,
                          outputs=0, decided=0)
        self.assertEqual([(p.conflict, p.correct) for p in report.groups[0].pairs],
                         [(True, False), (False, False), (False, False)])

    def test_p06_invalid_axis(self):
        invalid = (
            Axis("A" * 64, 0, 0, BASE, STOP), Axis(SOURCE[1:], 0, 0, BASE, STOP),
            Axis("g" * 64, 0, 0, BASE, STOP), Axis(SOURCE, False, 0, BASE, STOP),
            Axis(SOURCE, -1, 0, BASE, STOP), Axis(SOURCE, 32, 0, BASE, STOP),
            Axis(SOURCE, 0, None, BASE, STOP), Axis(SOURCE, 0, -(1 << 63), BASE, STOP),
            Axis(SOURCE, 0, 0, BASE, 1 << 63), Axis(SOURCE, 0, 0, BASE, True),
            Axis(SOURCE, 0, 1, BASE, 1), Axis(SOURCE, 0, 1, BASE, 0),
            Axis(SOURCE, 0, 0, 0.01, STOP), Axis(SOURCE, 0, 0, Fraction(0), STOP),
            Axis(SOURCE, 0, 0, -BASE, STOP), Axis(SOURCE, 0, 0, Fraction(1 << 31), STOP),
            Axis(SOURCE, 0, 0, Fraction(1, 1 << 31), STOP),
        )
        for index, axis in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(ValueError):
                match_rallies([axis], [], [])
        for other in (AXIS, Axis(SOURCE, 1, 0, BASE, STOP)):
            with self.assertRaises(ValueError):
                match_contacts([AXIS, other], [hit("t")], [])

    def test_p06_invalid_times_and_rows(self):
        for index, time in enumerate((Time(), Time(pts=0, ms=0), Time(pts=False), Time(ms=True),
                                      Time(pts=1.0), Time(ms=1.0), Time(ms=-1), Time(pts=-1),
                                      Time(pts=STOP + 1), Time(pts=1 << 63), Time(ms=200001))):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    match_rallies(AXES, [rally("t")], [rally("p", end=time)])
                with self.assertRaises(ValueError):
                    match_contacts(AXES, [hit("t", time)], [])
        for record in (rally("r", 100, 100), rally("r", 120, 100), rally("r", winner=None),
                       rally("r", winner="unknown"), rally("r", source=OTHER), rally("r", event=""),
                       rally("r", game="bad.id"), rally("r", winner=[]), hit("r"), {}):
            with self.subTest(row=record), self.assertRaises(ValueError):
                match_rallies(AXES, [record], [])
        with self.assertRaises(ValueError):
            match_rallies(AXES, [], [rally("p", winner="let")])
        for record in (hit("h", Time(pts=STOP)), hit("h", player=""), hit("h", visible=1),
                       hit("h", kind="unknown"), hit("h", kind=""), hit("h", source=OTHER),
                       hit("h", kind=None), Contact("h", SOURCE, "player", 0, "drop"), None):
            with self.subTest(row=record), self.assertRaises(ValueError):
                match_contacts(AXES, [record], [])
        with self.assertRaises(ValueError):
            match_contacts(AXES, [hit("t")], [hit("p", visible=False)])

    def test_p06_identifiers_and_duplicate_truth(self):
        good = "_-" + "X" * 62
        self.check_counts(match_contacts(AXES, [hit(good)], [hit("p")]).total, matched=1)
        for label in ("", "a" * 65, "x\n", "姓名", "a b", "a.b", False, 1, [], None):
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    match_rallies(AXES, [rally("t")], [rally(label)])
                with self.assertRaises(ValueError):
                    match_contacts(AXES, [hit(label)], [hit("p")])
        for records in ([rally("a"), rally("a", 200, 400)], [rally("a"), rally("b", 199, 400)],
                        [rally("a"), rally("b", winner="let")]):
            with self.assertRaises(ValueError):
                match_rallies(AXES, records, [])
        for records in ([hit("a"), hit("a", 1)], [hit("a"), hit("b", Time(pts=0), player="other")]):
            with self.assertRaises(ValueError):
                match_contacts(AXES, records, [])

    def test_p06_same_id_different_payload(self):
        for match, original, variants in (
            (match_rallies, rally("p"), [rally("p", winner="B"), rally("p", game="g1"),
                                          rally("p", end=201), rally("p", Time(pts=0))]),
            (match_contacts, hit("p"), [hit("p", kind="drive"), hit("p", player="other"),
                                         hit("p", 1), hit("p", Time(pts=0)), hit("p", Time(ms=False))]),
        ):
            for changed in variants:
                with self.subTest(changed=changed), self.assertRaises(ValueError):
                    match(AXES, [], [original, changed])

    def test_p06_container_types_and_input_limits(self):
        for args in ((None, [], []), (iter(AXES), [], []), (AXES, {}, []), (AXES, [], set())):
            with self.assertRaises(ValueError):
                match_rallies(*args)
        with self.assertRaises(ValueError):
            match_contacts([Axis(f"{i:064x}", 0, 0, BASE, STOP) for i in range(2049)], [], [])
        with self.assertRaises(ValueError):
            match_contacts(AXES, [hit(f"t{i}", i) for i in range(10001)], [])
        with self.assertRaises(ValueError):
            match_rallies(AXES, [], [rally("repeat")] * 50001)

    def test_p06_reject_without_entering_custom_protocols(self):
        calls = []

        class Meta(type):
            def __eq__(self, other):
                calls.append("equal")
                return True

        class Table(metaclass=Meta):
            def __len__(self):
                calls.append("length")
                return 0

            def __iter__(self):
                calls.append("iter")
                return iter(())

        for match in (match_rallies, match_contacts):
            for i in range(3):
                args = [AXES, [], []]
                args[i] = Table()
                with self.subTest(table=i), self.assertRaises(ValueError):
                    match(*args)
                self.assertEqual(calls, [])

    def test_p06_noncanonical_timebase(self):
        for n, d in ((1.0, 60000), (True, 60000), (1, True), (1, 60000.0), (2, 120000)):
            class Bad(int):
                numerator = n
                denominator = d

            malformed = Fraction(Bad(1))
            self.assertIs(type(malformed), Fraction)
            axes = [Axis(SOURCE, 0, 0, malformed, STOP)]
            for match, make in ((match_contacts, hit), (match_rallies, rally)):
                for left, right in (([], []), ([make("t")], [make("p")])):
                    with self.subTest(n=n, d=d, empty=not left), self.assertRaises(ValueError):
                        match(axes, left, right)

    def test_p06_missing_slots(self):
        missing = object.__new__(Fraction)
        for match, kind, factory in ((match_rallies, Rally, rally), (match_contacts, Contact, hit)):
            for axis in (object.__new__(Axis), Axis(SOURCE, 0, 0, missing, STOP)):
                with self.subTest(case="axis"), self.assertRaises(ValueError):
                    match([axis], [], [])
            for row in (object.__new__(kind), factory("bad", object.__new__(Time))):
                for left, right in (([row], []), ([], [row])):
                    with self.subTest(case="event"), self.assertRaises(ValueError):
                        match(AXES, left, right)
        for solver, data in ((assign.contacts, (missing,)), (assign.rallies, ((missing, BASE),)),
                             (assign.rally_edges, ((Fraction(0), missing),))):
            for left, right in ((data, ()), ((), data)):
                with self.subTest(solver=solver.__name__), self.assertRaises(ValueError):
                    solver(left, right)

    def test_p06_immutable_report(self):
        truth = rally("t")
        report = match_rallies(AXES, [truth], [rally("p")])
        group, = report.groups
        pair, = group.pairs
        self.assertIsInstance(pair.transmissions, tuple)
        for record, field in ((truth, "winner"), (report, "groups"), (group, "pairs"),
                              (report.total, "matched"), (pair, "truth")):
            with self.subTest(field=field), self.assertRaises(AttributeError):
                setattr(record, field, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
