"""TEST-109B3e d11a. Exact frame domains, no codec or user files."""
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "components"))

from rl_timeline.index import Timeline
from rl_camera.intervals import (
    Cancelled, Evidence, Level, Opinion, Risk, Span, between, partition,
)


def axis(offset=0):
    return Timeline("ae" * 32, 1, Fraction(1, 60000),
                    [(x + offset, i == 0, 3000)
                     for i, x in enumerate((-6000, -3000, 0, 1, 6000, 12000))])


VIDEO = axis()
key = VIDEO.key_at


def span(a, b):
    return Span.frames(VIDEO, a, b)


ALL = span(0, 6)
FULL = Evidence((ALL,), (ALL,))


def vote(i, event="switch", level=Level.NORMAL, reason="cut", scope=ALL):
    return Opinion(event, scope, level, None if i is None else key(i), reason)


def plan(*opinions, risks=(), base=FULL):
    return partition(VIDEO, replace(base, opinions=opinions, risks=risks))


def ranges(chart):
    return [(s.start, s.stop, s.ticks) for s in chart.sections]


class Intervals(unittest.TestCase):
    def test_a01_a02_signed_domain_and_millisecond_collision(self):
        self.assertEqual(ranges(plan()), [(0, 6, 21000)])
        self.assertEqual(VIDEO.duration, Fraction(7, 20))
        self.assertEqual([VIDEO.display_ms(key(i)) for i in (2, 3)], [100, 100])
        split = plan(vote(3))
        self.assertEqual(ranges(split), [(0, 3, 6001), (3, 6, 14999)])
        self.assertEqual(split.at(key(5)).cuts, ("cut",))
        self.assertEqual(split.at(key(2)).cuts, ())
        self.assertEqual(split.at(key(3)), split.at(key(5)))
        self.assertEqual(split.at(key(5)).span, span(3, 6))

    def test_a03_gap_and_cut_inside(self):
        risk = between(VIDEO, key(1), key(4), "gap", Level.FINE)
        self.assertEqual(risk, Risk(span(2, 4), "uncertain"))
        chart = plan(vote(3), risks=(risk,))
        self.assertEqual(ranges(chart), [(0, 2, 6000), (2, 3, 1), (3, 4, 5999), (4, 6, 9000)])
        self.assertEqual(sum(x.ticks for x in chart.sections if x.blocked), 6000)
        self.assertEqual(chart.at(key(3)).cuts, ("cut",))
        self.assertEqual(chart.at(key(3)).blocked, ("uncertain",))

    def test_a04_union_and_provenance(self):
        risks = (Risk(span(1, 4), "motion"), Risk(span(3, 5), "occlusion"))
        chart = plan(risks=risks + risks[:1])
        self.assertEqual(sum(x.ticks for x in chart.sections if x.blocked), 15000)
        self.assertEqual(chart.at(key(3)).blocked, ("motion", "occlusion"))
        self.assertEqual(chart.at(key(4)).blocked, ("occlusion",))
        self.assertEqual(chart.at(key(5)).blocked, ())
        self.assertEqual(chart.evidence.risks, risks + risks[:1])
        self.assertEqual(plan(risks=risks[::-1]).sections, chart.sections)

    def test_a05_scan_and_stability_are_separate(self):
        partial = span(1, 3)
        chart = plan(base=Evidence((partial,), (partial,)))
        self.assertEqual(chart.scanned_ticks, 3001)
        self.assertEqual(sum(x.ticks for x in chart.sections if "unscanned" in x.blocked), 17999)
        for chart in (plan(base=Evidence()), plan(vote(4), base=Evidence())):
            self.assertEqual(chart.scanned_ticks, 0)
            self.assertEqual(sum(x.ticks for x in chart.sections if x.blocked), 21000)
        chart = plan(base=replace(FULL, scans=(span(0, 2), span(3, 6))))
        self.assertEqual(chart.scanned_ticks, 20999)
        self.assertEqual(chart.at(key(2)).blocked, ("unscanned",))
        self.assertEqual(chart.at(key(2)).ticks, 1)
        self.assertEqual(chart.at(key(3)).start, 3)

    def test_adjacent_stability_needs_a_bridge(self):
        left, right = span(0, 3), span(3, 6)
        self.assertEqual(len(plan(base=Evidence((left, right), (left, right))).sections), 2)
        chart = plan(base=Evidence((left, right), (left, span(2, 4), right)))
        self.assertEqual(ranges(chart), [(0, 6, 21000)])

    def test_a06_adjacent_and_final_cuts(self):
        claims = (vote(2, "one"), vote(3, "two"), vote(3, "three", reason="lines"),
                  vote(5, "four"))
        chart = plan(*claims)
        self.assertEqual(ranges(chart), [(0, 2, 6000), (2, 3, 1), (3, 5, 11999), (5, 6, 3000)])
        self.assertEqual(chart.at(key(3)).cuts, ("cut", "lines"))
        self.assertEqual(chart.sections, plan(*claims[::-1], claims[1]).sections)

    def test_a07_atomic_invalid_inputs(self):
        for ordinal in (False, -1, 1.0, 6, 7):
            with self.assertRaises(ValueError):
                Span.frames(VIDEO, ordinal, 6)
        for stop in (False, -1, 0, 7, 2.0):
            with self.assertRaises(ValueError):
                span(1, stop)
        for bad in (replace(key(0), stream=0), replace(key(0), fingerprint="4" * 64),
                    replace(key(0), pts=-1), replace(key(0), time_base=Fraction(1, 30)), 6):
            with self.assertRaises(ValueError):
                plan(replace(vote(1), cut=bad), vote(None, level=Level.MANUAL, reason="dismiss"))
            with self.assertRaises(ValueError):
                plan(base=Evidence((Span(key(0), bad),)))
            with self.assertRaises(ValueError):
                plan().at(bad)
        for value in (Evidence([ALL]), Evidence((Span(key(4), key(1)),)),
                      Evidence((Span(key(1), key(1)),)), Evidence(stable=(1,)),
                      Evidence(risks=(Risk(ALL, "unknown"),)), Evidence(opinions=(False,))):
            with self.assertRaises(ValueError):
                partition(VIDEO, value)

    def test_a07_cancel_does_not_change_manual_history(self):
        prior = plan(vote(2), vote(3, level=Level.MANUAL))
        original = repr(prior)
        calls = 0

        def cancel():
            nonlocal calls
            calls += 1
            return calls == 4

        with self.assertRaises(Cancelled):
            partition(VIDEO, prior.evidence, cancelled=cancel)
        self.assertEqual(repr(prior), original)
        with self.assertRaises(ValueError):
            partition(VIDEO, FULL, cancelled=lambda: 0)

    def test_a10_neighbors_and_endpoint(self):
        decision = between(VIDEO, key(2), key(3), "adjacent", Level.FINE)
        self.assertEqual(plan(decision).sections, plan(vote(3)).sections)
        self.assertTrue(all(not s.blocked for s in plan(decision).sections))
        self.assertEqual(plan(base=Evidence((ALL,))).at(key(1)).blocked, ("unstable",))
        for left, right in ((3, 3), (3, 1), (None, 3), (key(2), None),
                            (key(3), key(3)), (key(4), key(1))):
            with self.assertRaises(ValueError):
                between(VIDEO, left, right, "bad", Level.FINE)

    def test_a11_precedence_conflict_dismissal_and_undo(self):
        scope = span(1, 5)
        normal = vote(2, scope=scope)
        fine = vote(3, level=Level.FINE, scope=scope)
        correction = vote(None, level=Level.MANUAL, scope=scope, reason="dismiss")
        self.assertEqual(plan(normal, fine).sections, plan(fine).sections)
        conflict = (fine, normal, replace(normal, level=Level.FINE), fine)
        before = plan(*conflict)
        self.assertEqual(before.at(key(1)).blocked, ("conflict",))
        self.assertEqual(before.at(key(4)).blocked, ("conflict",))
        self.assertEqual(before.at(key(5)).blocked, ())
        self.assertEqual(before.sections, plan(*conflict[::-1]).sections)
        self.assertEqual(plan(*conflict, correction, normal).sections, plan().sections)
        self.assertEqual(partition(VIDEO, before.evidence).sections, before.sections)
        other = vote(3, "court", reason="lines")
        risk = Risk(span(2, 4), "occlusion")
        chosen = plan(*conflict, correction, other, risks=(risk,))
        self.assertEqual(chosen.at(key(3)).cuts, ("lines",))
        self.assertEqual(chosen.at(key(3)).blocked, ("occlusion",))
        self.assertEqual(chosen.evidence.opinions[:4], conflict)

    def test_malformed_and_inconsistent_opinions(self):
        normal = vote(3)
        for bad in (vote(0), vote(None), vote(5, scope=span(1, 5)),
                    vote(3, scope=span(1, 4)), replace(normal, event=""),
                    replace(normal, level=True), replace(normal, reason="dismiss")):
            with self.assertRaises(ValueError):
                plan(normal, bad)

    def test_section_retains_original_source(self):
        foreign = Timeline("b" * 64, 1, VIDEO.time_base,
                           [(key(i).pts, not i, 3000) for i in range(6)])
        section = plan(vote(3)).at(key(0))
        self.assertFalse(callable(section.span))
        self.assertEqual(section.span, span(0, 3))
        with self.assertRaises(ValueError):
            section.span.bounds(foreign)

    def test_large_exact_clock(self):
        video = Timeline("3" * 64, 2, Fraction(1, 7), [(-2**62, True, None), (2**62, False, 23)])
        split = Span.frames(video, 0, 1)
        chart = partition(video, Evidence((split,), (split,)))
        self.assertEqual(ranges(chart), [(0, 1, 2**63), (1, 2, 23)])
        self.assertEqual(chart.scanned_ticks, 2**63)
