"""TEST-017I i05. Exhaustive matching from generated source ticks only."""
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from math import lcm
from pathlib import Path
from random import Random
import sys
import tracemalloc
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "components"))
from rl_compare.alignment import Alignment, NoOverlap, Pair, SkewError, Span
from rl_timeline.index import FrameKey, Timeline


SEED = 0x017105
CASES = 2048
BASES = (Fraction(1, 1000), Fraction(1, 60000), Fraction(1, 90000),
         Fraction(1001, 60000), Fraction(1, 1000003))


@dataclass(frozen=True)
class Source:
    fingerprint: str
    stream: int
    base: Fraction
    pts: tuple[int, ...]
    tail: int
    first: int
    last: int
    anchor: int

    def key(self, i):
        return FrameKey(self.fingerprint, self.stream, self.pts[i], self.base)

    def span(self):
        rows = ((p, i % 7 == 0, self.tail if i == len(self.pts) - 1 else None)
                for i, p in enumerate(self.pts))
        index = Timeline(self.fingerprint, self.stream, self.base, rows)
        return Span(index, self.key(self.first), self.key(self.last), self.key(self.anchor))

    def ticks(self, scale, shift):
        # Append one sentinel only for the exclusive end of the last frame.
        step = self.base.numerator * (scale // self.base.denominator)
        return [(p - self.pts[self.anchor]) * step - shift
                for p in (*self.pts, self.pts[-1] + self.tail)]


def generate(rng, identity):
    base = rng.choice(BASES)
    limit = 2**63 - 10**9
    start = rng.choice((-limit, limit, rng.randint(-50000, 50000)))
    gap = max(1, Fraction(1, 10) // base)
    pts = [start]
    for _ in range(rng.randint(1, 31)):
        pts.append(pts[-1] + rng.choice((1, rng.randint(1, gap), rng.randint(1, gap))))
    first = rng.randrange(len(pts))
    last = rng.randint(first, len(pts) - 1)
    return Source(f"{identity:064x}", rng.randrange(4), base, tuple(pts),
                  rng.randint(1, gap), first, last, rng.randint(first, last))


def adjustment(rng, case, b):
    # Include shifts placing the A anchor exactly halfway between two B frames.
    j = min(b.anchor, len(b.pts) - 2)
    middle = (b.pts[j] + b.pts[j + 1] - 2 * b.pts[b.anchor]) * b.base / 2
    offsets = (Fraction(0), Fraction(1, 50), Fraction(-1, 50), middle,
               -b.base, b.base, Fraction(rng.randint(-3000, 3000), 10007))
    return offsets[case % len(offsets)]


class OracleTests(unittest.TestCase):
    def test_exhaustive(self):
        rng = Random(SEED)
        counts = Counter()
        digest = sha256()
        for case in range(CASES):
            a = generate(rng, case * 2)
            b = generate(rng, case * 2 + 1)
            d = adjustment(rng, case, b)
            digest.update(f"{a} {b} {d}\n".encode("ascii"))
            with self.subTest(case=case, seed=SEED):
                self.check_case(a, b, d, counts)

        for kind in ("positive", "negative", "empty", "no_a", "no_b", "outside",
                     "tie", "limit", "early", "late", "paired"):
            self.assertGreater(counts[kind], 0, kind)
        self.assertEqual(counts["eligible"], counts["paired"] + counts["early"] + counts["late"])
        self.assertEqual(CASES, counts["aligned"] + counts["empty"] + counts["no_a"] + counts["no_b"])
        print(f"i05 seed={SEED} cases={CASES} inputs_sha256={digest.hexdigest()}", flush=True)
        print("i05", *(f"{k}={v}" for k, v in sorted(counts.items())), flush=True)

    def check_case(self, a, b, d, counts):
        counts["positive" if d > 0 else "negative" if d < 0 else "zero"] += 1
        scale = lcm(a.base.denominator, b.base.denominator, d.denominator, 50)
        x = a.ticks(scale, 0)
        y = b.ticks(scale, d.numerator * (scale // d.denominator))
        lo = max(x[a.first], y[b.first])
        hi = min(x[a.last + 1], y[b.last + 1])
        left = [i for i in range(a.first, a.last + 1) if lo <= x[i] < hi]
        right = [j for j in range(b.first, b.last + 1) if lo <= y[j] < hi]
        spans = (a.span(), b.span())
        if not left or not right:
            counts["empty" if lo >= hi else "no_a" if not left else "no_b"] += 1
            with self.assertRaises(NoOverlap):
                Alignment(*spans, offset=d)
            return

        actual = Alignment(*spans, offset=d)
        counts["aligned"] += 1
        self.assertIs(type(actual.lower), Fraction)
        self.assertIs(type(actual.upper), Fraction)
        self.assertEqual((actual.lower, actual.upper), (Fraction(lo, scale), Fraction(hi, scale)))
        self.assertEqual(list(actual.left_range), left)
        self.assertEqual(list(actual.right_range), right)
        for i in range(len(a.pts)):
            key = a.key(i)
            if i not in left:
                with self.assertRaises(ValueError) as rejection:
                    actual.match(key)
                self.assertNotIsInstance(rejection.exception, (SkewError, NoOverlap))
                counts["outside"] += 1
                continue
            counts["eligible"] += 1
            # Ascending PTS breaks ties by choosing the first minimum.
            distances = [abs(y[j] - x[i]) for j in right]
            best = min(distances)
            j = right[distances.index(best)]
            counts["tie"] += int(distances.count(best) > 1)
            counts["limit"] += int(best * 50 == scale)
            relative = Fraction(x[i], scale)
            skew = Fraction(y[j] - x[i], scale)
            if best * 50 > scale:
                with self.assertRaises(SkewError) as rejection:
                    actual.match(key)
                result = rejection.exception
                counts["early" if skew < 0 else "late"] += 1
            else:
                result = actual.match(key)
                self.assertIs(type(result), Pair)
                self.assertEqual((result.left, result.right), (key, b.key(j)))
                counts["paired"] += 1
            self.assertIs(type(result.relative), Fraction)
            self.assertIs(type(result.skew), Fraction)
            self.assertEqual((result.relative, result.skew), (relative, skew))

    def test_large_tables(self):
        n = 1_000_000
        base = Fraction(1, 60000)

        def build(source, start):
            rows = ((start + i * 1001, i % 60 == 0, 1001) for i in range(n))
            index = Timeline(source, 0, base, rows)
            return Span(index, index.key_at(0), index.key_at(n - 1), index.key_at(n // 2))

        left = build("a" * 64, -45000)
        right = build("b" * 64, 45000)
        rng = Random(SEED)
        requests = [0, 1, n // 2, n - 1] + [rng.randrange(n) for _ in range(508)]
        tracing = tracemalloc.is_tracing()
        if not tracing:
            tracemalloc.start()
        try:
            tracemalloc.reset_peak()
            before = tracemalloc.get_traced_memory()[0]
            actual = Alignment(left, right, offset=base)
            for i in requests:
                a = FrameKey("a" * 64, 0, -45000 + i * 1001, base)
                # B's first start is one tick before the common interval.
                b = FrameKey("b" * 64, 0, 45000 + max(1, i) * 1001, base)
                relative = (i - n // 2) * 1001 * base
                skew = (1000 if i == 0 else -1) * base
                self.assertEqual(actual.match(a), Pair(a, b, relative, skew))
            peak = tracemalloc.get_traced_memory()[1] - before
        finally:
            if not tracing:
                tracemalloc.stop()
        # One packed PTS array alone would require 8*n bytes.
        print(f"i05 rows_per_side={n} requests={len(requests)} peak_extra_bytes={peak}", flush=True)
        self.assertLess(peak, n)


if __name__ == "__main__":
    unittest.main(verbosity=2)
