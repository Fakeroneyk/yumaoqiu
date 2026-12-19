"""TEST-018B b01–03, b07. Local synthetic references and boundary checks."""
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.rl_evaluation.pairing import Axis, Rally, Time
from tools.rl_evaluation.truth import Game, Prepared, Scene, Source, prepare


KEY, OTHER, DEV = "a" * 64, "b" * 64, "c" * 64
ORIGIN = -6000
MAIN = Source(Axis(KEY, 0, ORIGIN, Fraction(1, 60000), ORIGIN + 6000000),
              "recording", "venue", "validation", ("event", "later"))
SIDE = Source(Axis(OTHER, 2, 100, Fraction(1, 44100), 4410100),
              "other", "venue", "validation", ("event",))
TUNE = Source(Axis(DEV, 0, 0, Fraction(1, 1000), 100000),
              "dev", "gym", "tune", ("dev_event",))


def sec(n):
    return Time(ms=n * 1000)


def tick(second, delta=0):
    return Time(pts=ORIGIN + second * 60000 + delta)


ALL = Scene(KEY, sec(0), sec(100), "singles")
SECOND = replace(ALL, source=OTHER)
GAME = Game(KEY, "event", "g", sec(0), sec(15), 15, (15, 0), True, (0, 0))


def points(game=GAME, sequence="A" * 15, *, offset=0, prefix="r"):
    return [Rally(prefix + str(i), game.source, game.event, game.game,
                  sec(offset + i), sec(offset + i + 1), winner)
            for i, winner in enumerate(sequence)]


class Truth(unittest.TestCase):
    def reject(self, sources=(MAIN,), scenes=(ALL,), games=(), rallies=()):
        with self.assertRaises(ValueError):
            prepare(sources, scenes, games, rallies)

    def test_b01_multiple_events_and_views_do_not_multiply_games(self):
        later = replace(GAME, event="later", start=tick(15), end=sec(30))
        sources = [SIDE, MAIN, TUNE]
        scenes = [SECOND, Scene(KEY, sec(15), sec(100), "doubles"), replace(ALL, end=tick(15))]
        games = [later, GAME]
        rows = points(later, offset=15, prefix="z") + points()
        original = [x.copy() for x in (sources, scenes, games, rows)]
        ref = prepare(sources, scenes, games, rows)
        self.assertIs(type(ref), Prepared)
        self.assertEqual(ref.axes, (MAIN.axis, SIDE.axis))
        self.assertEqual(ref.labels, {(KEY, "event", "g"): "singles", (KEY, "later", "g"): "doubles"})
        self.assertEqual(ref.training, {KEY: (), OTHER: ()})
        self.assertIs(type(ref.disputed), Fraction)
        self.assertEqual(ref.disputed, 0)
        self.assertEqual(ref.rallies, tuple(rows))
        self.assertEqual([sources, scenes, games, rows], original)
        reversed_ref = prepare(*(x[::-1] for x in original))
        self.assertEqual(replace(reversed_ref, rallies=ref.rallies), ref)
        self.assertEqual(reversed_ref.rallies, tuple(rows[::-1]))

    def test_b01_partition_leakage_and_registration_conflicts(self):
        for i, rows in enumerate((
            (), (TUNE,), (MAIN, MAIN), (MAIN, replace(TUNE, axis=MAIN.axis)),
            (MAIN, replace(TUNE, recording=MAIN.recording)), (MAIN, replace(TUNE, venue=MAIN.venue)),
            (MAIN, replace(TUNE, events=("later",))), (replace(MAIN, events=("event", "event")),),
            (replace(MAIN, split="dev"),),
        )):
            with self.subTest(case=i):
                self.reject(sources=rows, scenes=() if not rows or rows == (TUNE,) else (ALL,))
        self.reject([MAIN, replace(SIDE, venue="gym")], [ALL, SECOND])
        self.reject([MAIN, SIDE], [ALL])
        ref = prepare([MAIN, replace(SIDE, recording=MAIN.recording, events=())], [ALL, SECOND], [], [])
        self.assertEqual(ref.axes, (MAIN.axis, SIDE.axis))

    def test_b01_tuning_or_unknown_source_and_wrong_event(self):
        for key in (DEV, OTHER):
            wrong = replace(GAME, source=key)
            with self.subTest(key=key):
                self.reject([MAIN, TUNE], [ALL, replace(ALL, source=key)])
                self.reject([MAIN, TUNE], [ALL], [wrong], points(wrong))
                self.reject([MAIN, TUNE], [ALL], [GAME], points(wrong))
        unregistered = replace(GAME, event="unregistered")
        self.reject(games=[unregistered], rallies=points(unregistered))

    def test_b02_mixed_exact_timebases_and_disputed_duration(self):
        spans = [
            Scene(KEY, sec(0), tick(1, 1), "training"),
            Scene(KEY, tick(1, 1), sec(2), "dispute"),
            Scene(KEY, tick(2), tick(3), "training"),
            Scene(KEY, sec(3), tick(100), "rest"),
            Scene(OTHER, Time(pts=100), Time(pts=101), "dispute"),
            Scene(OTHER, Time(pts=101), sec(100), "training"),
        ]
        ref = prepare([SIDE, MAIN], spans[::-1], [], [])
        one = Fraction(1, 60000)
        two = Fraction(1, 44100)
        self.assertEqual(ref.training, {KEY: ((0, 1 + one), (2, 3)), OTHER: ((two, 100),)})
        for ranges in ref.training.values():
            for span in ranges:
                self.assertTrue(all(type(t) is Fraction for t in span))
        self.assertEqual(ref.disputed, 1 - one + two)
        self.assertIs(type(ref.disputed), Fraction)

    def test_b02_scene_partition_precision_and_shape(self):
        first = replace(ALL, end=sec(50))
        last = Scene(KEY, tick(50), tick(100), "rest")
        self.assertEqual(prepare([MAIN], [first, last], [], []).labels, {})
        for i, scenes in enumerate((
            [], [replace(ALL, start=tick(0, 1))], [replace(ALL, end=tick(100, -1))],
            [first, replace(last, start=tick(50, 1))], [first, replace(last, start=tick(50, -1))],
            [first, replace(last, label="singles")], [replace(ALL, label="unscanned")],
            [replace(ALL, start=tick(0, -1))], [replace(ALL, end=tick(100, 1))],
            [replace(ALL, start=sec(50), end=tick(50)), ALL], [replace(ALL, end=Time(ms=False))],
            [replace(ALL, start=Time(ms=0, pts=ORIGIN))], [replace(ALL, end=sec(-1))],
        )):
            with self.subTest(case=i):
                self.reject(scenes=scenes)

    def test_b02_game_must_fit_one_match_scene(self):
        for label in ("training", "rest", "dispute"):
            self.reject(scenes=[replace(ALL, label=label)], games=[GAME], rallies=points())
        for label in ("doubles", "training"):
            for delta in (0, -1):
                boundary = tick(15, delta)
                scenes = [replace(ALL, end=boundary), Scene(KEY, boundary, sec(100), label)]
                if delta:
                    self.reject(scenes=scenes, games=[GAME], rallies=points())
                else:
                    ref = prepare([MAIN], scenes, [GAME], points())
                    self.assertEqual(ref.labels, {(KEY, "event", "g"): "singles"})

    def test_b03_deuce_caps_lets_and_both_winners(self):
        for target, cap in ((15, 21), (21, 30)):
            for winner in ("A", "B"):
                # Enumerate every possible final by the losing side's score.
                for low in range(cap):
                    high = min(cap, max(target, low + 2))
                    final = (high, low) if winner == "A" else (low, high)
                    seq = [*("AB" * low), "let", *([winner] * (high - low))]
                    game = replace(GAME, target=target, end=tick(len(seq)), final=final)
                    rows = points(game, seq)
                    with self.subTest(score=final, target=target):
                        ref = prepare([MAIN], [ALL], [game], rows[::-1])
                        self.assertEqual(len(ref.rallies), sum(final) + 1)
                        before = replace(game, final=(seq[:-1].count("A"), seq[:-1].count("B")))
                        self.reject(games=[before], rallies=rows[:-1])
                        for extra in ("let", "A", "B"):
                            extended = seq + [extra]
                            actual = extended.count("A"), extended.count("B")
                            later = replace(game, end=sec(len(extended)), final=actual)
                            self.reject(games=[later], rallies=points(later, extended))

    def test_b03_false_completion_and_opening_score(self):
        for i, edits in enumerate((
            dict(initial=(1, 0)), dict(initial=(False, 0)), dict(initial=[0, 0]),
            dict(target=15.0), dict(target=16), dict(target=21), dict(complete=1),
            dict(complete=False), dict(final=(15, 1)), dict(final=(15, False)),
            dict(final=(15, 0.0)), dict(final=(15,)), dict(final=[15, 0]), dict(final=(15, -1)),
            dict(final=(0, 15)), dict(start=tick(0, 1)), dict(end=tick(15, -1)),
            dict(start=sec(16)), dict(end=sec(0)), dict(end=tick(100, 1)),
        )):
            with self.subTest(case=i):
                self.reject(games=[replace(GAME, **edits)], rallies=points())
        self.reject(games=[GAME])
        self.reject(games=[GAME], rallies=points()[:-1])
        self.reject(games=[GAME], rallies=points(sequence=["let"] * 15))

    def test_b03_no_duplicate_quota_across_games_sources_or_events(self):
        for game in ("g", "new"):
            other = replace(GAME, game=game, source=OTHER)
            self.reject([MAIN, SIDE], [ALL, SECOND], [GAME, other], points() + points(other, prefix="s"))
        for event in ("event", "later"):
            game = replace(GAME, event=event, game="new", start=tick(15, -1), end=sec(30))
            self.reject(games=[GAME, game], rallies=points() + points(game, offset=15, prefix="s"))
        duplicate = replace(GAME, start=sec(15), end=sec(30))
        self.reject(games=[GAME, duplicate], rallies=points() + points(duplicate, offset=15, prefix="s"))
        legal = replace(duplicate, game="next")
        rows = points() + points(legal, offset=15, prefix="s")
        ref = prepare([MAIN], [ALL], [GAME, legal], rows)
        self.assertEqual(len(ref.labels), 2)
        rows[-1] = replace(rows[-1], id=rows[0].id)
        self.reject(games=[GAME, legal], rallies=rows)

    def test_b03_invalid_or_overlapping_rallies(self):
        rows = points()
        for i, edits in enumerate((
            dict(id=rows[0].id), dict(winner=None), dict(winner="A?"), dict(game="wrong"),
            dict(event="later"), dict(source=OTHER), dict(start=tick(1, -1)), dict(end=tick(1)),
            dict(end=tick(2, 1)), dict(start=Time(ms=1000.0)), dict(end=Time()),
        )):
            with self.subTest(case=i):
                self.reject(games=[GAME], rallies=[rows[0], replace(rows[1], **edits), *rows[2:]])
        self.reject(games=[GAME], rallies=[*rows, replace(rows[0], id="let", winner="let")])
        self.reject(rallies=rows)

    def test_b07_strict_identifiers_and_record_types(self):
        for value in ("", "a" * 65, "id\n", "a.b", "甲", True, 1, [], None):
            for field in ("recording", "venue", "split"):
                self.reject(sources=[replace(MAIN, **{field: value})])
            self.reject(sources=[replace(MAIN, events=(value,))])
            self.reject(scenes=[replace(ALL, source=value)])
            self.reject(scenes=[replace(ALL, label=value)])
            for field in ("source", "game", "event"):
                self.reject(games=[replace(GAME, **{field: value})], rallies=points())
        for invalid in (None, {}, object.__new__(Source), replace(MAIN, events=["event"]),
                        replace(MAIN, axis=replace(MAIN.axis, stream=False))):
            self.reject(sources=[invalid])
        for cls, position in ((Scene, 1), (Game, 2), (Rally, 3)):
            for invalid in (None, {}, object.__new__(cls)):
                args = [[MAIN], [ALL], [GAME], points()]
                args[position] = [invalid]
                self.reject(*args)

    def test_b07_foreign_types_must_not_run_protocols(self):
        def forbidden(*args):
            raise AssertionError("untrusted protocol called")

        class Meta(type):
            __eq__ = forbidden

        class Untrusted(metaclass=Meta):
            __eq__ = __iter__ = __hash__ = __len__ = forbidden

        bad = Untrusted()
        for i in range(4):
            args = [[MAIN], [ALL], [GAME], points()]
            args[i] = bad
            self.reject(*args)
        for fields in (dict(split=bad), dict(events=bad), dict(events=(bad,)), dict(axis=bad)):
            self.reject(sources=[replace(MAIN, **fields)])
        for fields in (dict(label=bad), dict(source=bad), dict(start=bad)):
            self.reject(scenes=[replace(ALL, **fields)])
        for fields in (dict(target=bad), dict(final=bad), dict(initial=(bad, 0)), dict(complete=bad)):
            self.reject(games=[replace(GAME, **fields)], rallies=points())

    def test_b07_table_limits_and_total_event_references(self):
        for i, n in enumerate((2048, 50000, 10000, 10000)):
            args = [[MAIN], [ALL], [GAME], points()]
            args[i] = [None] * (n + 1)
            with self.subTest(table=i), self.assertRaisesRegex(ValueError, "table size"):
                prepare(*args)
        many = replace(MAIN, events=tuple(str(i) for i in range(9999)))
        self.assertEqual(prepare([many, TUNE], [ALL], [], []).axes, (MAIN.axis,))
        self.reject(sources=[many, replace(TUNE, events=("a", "b"))])


if __name__ == "__main__":
    unittest.main(verbosity=2)
