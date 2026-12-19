"""TEST-017D d01-d03. Exact inverse lookups, strict encoder records and limits."""
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction as F
import unittest

from rl_preview.mapping import PreviewMap
from rl_timeline.index import Timeline


SOURCE, PREVIEW = "1" * 64, "f" * 64
TB = F(1, 60000)
STATS = (b"0 0 -4 1/120000 1/60000\n"
         b"1 2 -3 1/120000 1/60000\n"
         b"2 12 2 1/120000 1/60000\n")


def timeline(pts=(0, 3, 18), duration=12, stream=0, fp=PREVIEW, tb=TB / 3):
    return Timeline(fp, stream, tb, ((p, i == 0, duration) for i, p in enumerate(pts)))


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.source = timeline((-8, -4, -3, 2, 6), 5, 7, SOURCE, TB)
        self.clip = timeline()
        self.args = dict(source=self.source, preview=self.clip, first=self.source.key_at(1),
                         last=self.source.key_at(3), preview_id=PREVIEW, stats=STATS)

    def reject(self, **changes):
        with self.subTest(changed=list(changes)):
            with self.assertRaises(ValueError):
                PreviewMap(**(self.args | changes))

    def test_d01_nonuniform_negative_window_three_clocks(self):
        for raw in (STATS, STATS.replace(b"\n", b"\r\n")):
            m = PreviewMap(**(self.args | {"stats": raw}))
            self.assertEqual(len(m), 3)
            self.assertEqual(m.stats, raw)
            with self.assertRaises(FrozenInstanceError):
                m.stats = b""
            for i, ticks in enumerate((0, 1, 6)):
                key = self.source.key_at(i + 1)
                self.assertEqual(m.to_source(self.clip.key_at(i)), key)
                self.assertEqual(m.to_preview(key), self.clip.key_at(i))
                self.assertEqual(m.at(TB * ticks), key)
                self.assertEqual(self.source.display_ms(key), 0)
                if i:
                    self.assertEqual(m.at(TB * ticks - TB / 10**9), self.source.key_at(i))
            self.assertEqual(m.at(TB * 10), self.source.key_at(3))

    def test_d01_single_final_frame(self):
        final = self.source.key_at(4)
        out = timeline((0,), 15)
        m = PreviewMap(self.source, out, final, final, PREVIEW, b"0 0 6 1/24 1/60000\n")
        self.assertEqual(m.at(F(0)), final)
        self.assertEqual(m.at(5 * TB), final)
        self.assertEqual(m.to_preview(m.to_source(out.key_at(0))), out.key_at(0))

    def test_d02_wrong_identity_and_ranges(self):
        good = PreviewMap(**self.args)
        first, last = self.args["first"], self.args["last"]
        for field, key in (("first", first), ("last", last)):
            for bad in (None, 0, replace(key, stream=0), replace(key, fingerprint=PREVIEW),
                        replace(key, pts=-5), replace(key, time_base=2 * TB)):
                self.reject(**{field: bad})
                self.assertRaises(ValueError, good.to_preview, bad)
        for wrong in (self.source.key_at(0), self.source.key_at(4), self.clip.key_at(0)):
            self.assertRaises(ValueError, good.to_preview, wrong)
        for bad in (self.source.key_at(1), replace(self.clip.key_at(0), stream=1),
                    replace(self.clip.key_at(1), pts=4), None):
            self.assertRaises(ValueError, good.to_source, bad)
        for bad in (None, 0.0, False, 0, -TB, 10 * TB + TB / 10**6):
            self.assertRaises(ValueError, good.at, bad)
        self.reject(first=last, last=first)
        self.reject(first=self.source.key_at(0))
        self.reject(preview_id=SOURCE, preview=timeline(fp=SOURCE))
        for bad in (None, PREVIEW.upper(), SOURCE, PREVIEW.encode()):
            self.reject(preview_id=bad)
        self.reject(source=None)
        self.reject(preview=None)

    def test_d02_clip_alignment(self):
        for clip in (timeline((1, 4, 19)), timeline((-1, 2, 17)), timeline((0, 4, 18)),
                     timeline(duration=11), timeline(duration=13), timeline(stream=1),
                     timeline(tb=TB), timeline((0, 18)), timeline((0, 3, 15, 18))):
            self.reject(preview=clip)

    def test_d03_corrupt_fields_and_framing(self):
        lines = STATS.splitlines(keepends=True)
        for bad in (None, False, bytearray(STATS), STATS.decode(), b"", STATS[:-1], STATS + b"\n",
                    STATS + lines[1], lines[0] + lines[2], lines[0] + lines[1] * 2,
                    b"".join(reversed(lines)), STATS.replace(b"\n", b"\r\r\n"),
                    b"0" * 129 + b"\n", b"x" * 385, b"\xff" + STATS, b"\0" + STATS):
            self.reject(stats=bad)
        for a, b in ((b"1 2", b"1 3"), (b"1 2", b"01 2"), (b"1 2", b"2 2"),
                     (b"1 2", b"1 02"), (b"1 2", b"1 +2"), (b"1 2", b"1  2"),
                     (b"1 2", b"1\t2"), (b"-4", b"-04"), (b"-4", b"-9223372036854775808"),
                     (b"-3", b"-2"), (b"1/60000", b"2/120000"), (b"1/60000", b"1/060000"),
                     (b"1/120000", b"2/240000"), (b"1/120000", b"1/2147483648"),
                     (b"1/120000", b"1/0"), (b"1/120000", b"0/120000"),
                     (b"1 2 -3 1/120000", b"1 1 -3 1/60000")):
            self.reject(stats=STATS.replace(a, b))

    def test_d03_int64_overflow_before_encoding(self):
        # The elapsed timestamp fits after rescaling, but the encoder tick does not.
        src = timeline((-1, 2**63 - 1), 2, 1, SOURCE, F(1))
        clip = timeline((0, 2**62), 1, tb=F(2))
        log = b"0 0 -1 1/1 1/1\n1 9223372036854775808 9223372036854775807 1/1 1/1\n"
        self.reject(source=src, preview=clip, first=src.key_at(0), last=src.key_at(1), stats=log)

    def test_d03_maximum_window(self):
        limit = 65536
        log = b"".join(f"{i} {i} {i} 1/25 1/25\n".encode() for i in range(limit + 1))
        for count in (limit, limit + 1):
            src = timeline(range(count), 1, 1, SOURCE, F(1, 25))
            clip = timeline(range(count), 1, tb=F(1, 25))
            args = (src, clip, src.key_at(0), src.key_at(count - 1), PREVIEW)
            if count == limit:
                m = PreviewMap(*args, log[:log.rfind(b"\n", 0, -1) + 1])
                self.assertEqual(len(m), limit)
                self.assertEqual(m.at(clip.duration), src.key_at(limit - 1))
            else:
                self.assertRaises(ValueError, PreviewMap, *args, log)
