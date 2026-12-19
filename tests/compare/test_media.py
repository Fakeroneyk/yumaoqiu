"""TEST-017I i06/i07. Synthetic inputs, two real encodes and four independent RGB controls."""
from contextlib import ExitStack, contextmanager
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp012 import run as h
import rl_ingest as ingest
from rl_clip.preview import open_preview
from rl_compare.alignment import Alignment, NoOverlap, Pair, SkewError, Span
from rl_timeline.index import FrameKey
from rl_timeline.reader import open_video


media, never = h.media, h.never
AREA = ROOT / ".local/compare-media"
OUTPUT = None
EVIDENCE = {}
TICK = Fraction(1, 60000)
PTS = {"A": tuple(i * 2002 for i in range(120)),
       "B": tuple(i * 1200 for i in range(200) if i % 5 != 2)}
END = {"A": 240240, "B": 240000}
ANCHOR = {"A": 38, "B": 72}
PICKS = {0: [(1, 22), (52, 90), (103, 158)], 1200: [(0, 22), (52, 91), (103, 159)]}


@contextmanager
def generated(side):
    rate = "30000/1001" if side == "A" else "50"
    args = ["-v", "error", "-nostdin", "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate={rate}:duration=4"]
    if side == "B":
        args += ["-vf", r"select=not(eq(mod(n\,5)\,2))"]
    args += ["-fps_mode", "passthrough", "-c:v", "libx264", "-threads:v", "1", "-g", "25",
             "-video_track_timescale", "60000", "-movie_timescale", "120000", "-f", "mp4", "-fd", "1", "fd:"]
    with ExitStack() as stack:
        with h.temporary(OUTPUT) as dest:
            with media._tool("ffmpeg.exe", never) as exe:
                child = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=dest, stderr=subprocess.PIPE,
                                       cwd=media._BIN, env={"SystemRoot": os.environ["SystemRoot"]},
                                       timeout=30, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
            if child.returncode or child.stderr or dest.seek(0, 2) <= 0:
                raise ValueError("synthetic generator")
            handle = stack.enter_context(h.readonly(dest))
        yield handle


def snapshot(stream):
    return ingest._identity(ingest._handle(stream)), h.digest(stream)


def sequential(stream, count, selected):
    # Read the entire stream in display order. No seeks, time filters or frame selection in FFmpeg.
    args = ["-xerror", "-nostdin", "-nostats", "-copyts", "-noautorotate", "-err_detect", "explode",
            *media._INPUT, "-map", "0:0", "-an", "-fps_mode", "passthrough", "-pix_fmt", "rgb24",
            "-threads:v", "1", "-f", "rawvideo", "pipe:1"]

    def collect(out):
        size = 320 * 180 * 3
        frames = {}
        for i in range(count):
            data = out.read(size)
            if len(data) != size:
                raise ValueError("short RGB frame")
            if i in selected:
                frames[i] = data
        if out.read(1):
            raise ValueError("extra RGB data")
        return frames

    return media._run("ffmpeg.exe", args, stream, collect, never)


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: self.assertEqual(list(OUTPUT.iterdir()), []))
        self.sources, self.spans = {}, {}
        for side, anchor in ANCHOR.items():
            source = self.sources[side] = self.enterContext(generated(side))
            before = snapshot(source)
            self.addCleanup(self.check_snapshot, source, before)
            with open_video(source, before[1], never) as video:
                index = video.index
                self.check_timeline(side, index, before[1])
            self.spans[side] = Span(index, index.key_at(0), index.key_at(len(index)-1), index.key_at(anchor))
        self.assertNotEqual(self.spans["A"].index.fingerprint, self.spans["B"].index.fingerprint)

    def check_snapshot(self, stream, before):
        self.assertFalse(stream.writable())
        self.assertTrue(snapshot(stream) == before, "media identity, times or digest changed")

    def check_timeline(self, side, index, fingerprint, factor=1):
        self.assertEqual(len(index), len(PTS[side]))
        self.assertEqual(index.duration, END[side] * TICK)
        for i, pts in enumerate(PTS[side]):
            self.assertEqual(index.key_at(i), FrameKey(fingerprint, 0, pts * factor, TICK / factor))

    def enumerate_pairs(self, shift):
        a, b = self.spans["A"], self.spans["B"]
        alignment = Alignment(a, b, shift * TICK)
        # Independent integer arithmetic over the generator's timestamps, including B's holes.
        left = [pts - 76076 for pts in PTS["A"]]
        right = [pts - 108000 - shift for pts in PTS["B"]]
        lo, hi = max(left[0], right[0]), min(END["A"] - 76076, END["B"] - 108000 - shift)
        self.assertEqual((alignment.lower, alignment.upper), (lo * TICK, hi * TICK))
        ii = [i for i, t in enumerate(left) if lo <= t < hi]
        jj = [j for j, t in enumerate(right) if lo <= t < hi]
        self.assertEqual(list(alignment.left_range), ii)
        self.assertEqual(list(alignment.right_range), jj)
        self.assertEqual((alignment.left_range, alignment.right_range), (range(104), range(22, 160)))
        pairs, accepted, refused = [], [], []
        for i in ii:
            j = min(jj, key=lambda n: (abs(right[n] - left[i]), right[n]))
            skew = right[j] - left[i]
            key = a.index.key_at(i)
            if abs(skew) > 1200:
                with self.assertRaises(SkewError) as caught:
                    alignment.match(key)
                self.assertEqual((caught.exception.relative, caught.exception.skew), (left[i] * TICK, skew * TICK))
                refused.append((i, skew))
                continue
            pair = alignment.match(key)
            self.assertEqual(pair, Pair(key, b.index.key_at(j), left[i] * TICK, skew * TICK))
            pairs.append(pair)
            accepted.append((i, j, left[i], skew))
        self.assertEqual(refused, [(0, 1676)] if shift == 0 else [])
        self.assertEqual(len(accepted), 103 if shift == 0 else 104)
        maximum = max(abs(row[3]) for row in accepted)
        self.assertEqual(maximum, 928 if shift == 0 else 530)
        picks = (0, len(accepted) // 2, -1)
        self.assertEqual([accepted[k][:2] for k in picks], PICKS[shift])
        summary = dict(bounds_ticks=[lo, hi], candidates=len(ii), matched=len(pairs),
                       refused_ordinal_skew_ticks=refused, max_abs_skew_ticks=maximum, selected=PICKS[shift],
                       pairs_sha256=hashlib.sha256(json.dumps(accepted).encode("ascii")).hexdigest())
        return pairs, [pairs[k] for k in picks], summary

    def test_i06_alignment(self):
        results = {str(shift): self.enumerate_pairs(shift)[2] for shift in PICKS}
        with self.assertRaises(NoOverlap):
            Alignment(self.spans["A"], self.spans["B"], Fraction(10))
        sources = {side: dict(sha256=span.index.fingerprint, count=len(span.index),
                              anchor=span.anchor.pts, end_ticks=END[side]) for side, span in self.spans.items()}
        EVIDENCE["i06"] = dict(sources=sources, tick=str(TICK), offsets_ticks=results, no_overlap_10s=True)

    def check_images(self, side, stream, fingerprint, keys, factor):
        before = snapshot(stream)
        self.assertEqual(before[1], fingerprint)
        # The control ordinals are taken from the frozen example, independently of the decoded keys.
        ordinals = [row[0 if side == "A" else 1] for rows in PICKS.values() for row in rows]
        reference = sequential(stream, len(PTS[side]), set(ordinals))
        hashes = []
        with open_video(stream, fingerprint, never) as video:
            self.check_timeline(side, video.index, fingerprint, factor)
            for key, ordinal in zip(keys, ordinals, strict=True):
                self.assertEqual(key, video.index.key_at(ordinal))
                frame = video.read(key)
                self.assertEqual((frame.key, frame.width, frame.height), (key, 320, 180))
                self.assertTrue(frame.rgb24 == reference[ordinal], (side, factor, ordinal))
                hashes.append(hashlib.sha256(frame.rgb24).hexdigest())
        self.check_snapshot(stream, before)
        return dict(sha256=fingerprint, ordinals=ordinals, sequential_frames=len(PTS[side]), rgb_sha256=hashes)

    def previews(self, stack):
        return {side: stack.enter_context(open_preview(self.sources[side], span.index.fingerprint,
                                                        span.first, span.last, OUTPUT, never))
                for side, span in self.spans.items()}

    def test_i07_roundtrip(self):
        pairs, selected = [], []
        for shift in PICKS:
            accepted, picks, _ = self.enumerate_pairs(shift)
            pairs.extend(accepted)
            selected.extend(picks)
        samples = {"A": [p.left for p in selected], "B": [p.right for p in selected]}
        baseline = set(OUTPUT.iterdir())
        images = {}
        for side, span in self.spans.items():
            images[side] = self.check_images(side, self.sources[side], span.index.fingerprint, samples[side], 1)

        with ExitStack() as stack:
            clips = self.previews(stack)
            for side, clip in clips.items():
                index = self.spans[side].index
                self.assertEqual((clip.audio.status, clip.duration), ("absent", index.duration))
                self.check_timeline(side, clip.mapping.preview, clip.fingerprint, 2)
                for i in range(len(index)):
                    src, dst = index.key_at(i), clip.mapping.preview.key_at(i)
                    self.assertEqual(clip.mapping.to_preview(src), dst)
                    self.assertEqual(clip.mapping.to_source(dst), src)
                keys = [clip.mapping.to_preview(key) for key in samples[side]]
                images[side + "_preview"] = self.check_images(side, clip.stream, clip.fingerprint, keys, 2)
            for pair in pairs:
                for side, key in (("A", pair.left), ("B", pair.right)):
                    mapping = clips[side].mapping
                    self.assertEqual(mapping.to_source(mapping.to_preview(key)), key)
        self.assertTrue(all(clip.stream.closed for clip in clips.values()))
        self.assertEqual(set(OUTPUT.iterdir()), baseline)

        # A consumer rejecting synchronization must unwind both borrowed previews too.
        with self.assertRaises(NoOverlap), ExitStack() as stack:
            rejected = self.previews(stack)
            Alignment(self.spans["A"], self.spans["B"], Fraction(10))
        self.assertTrue(all(clip.stream.closed for clip in rejected.values()))
        self.assertEqual(set(OUTPUT.iterdir()), baseline)
        reads = sum(len(item["rgb_sha256"]) for item in images.values())
        self.assertEqual((len(pairs), reads), (207, 24))
        EVIDENCE["i07"] = dict(images=images, reads=reads, pair_roundtrips=len(pairs),
                               mapped_frames=sum(len(span.index) for span in self.spans.values()),
                               clean_success_and_rejection=True)


def inputs():
    paths = [Path(__file__).resolve(), Path(h.__file__).resolve(), ROOT / "tools/bundle_check.py"]
    for name in ("rl_clip", "rl_audio", "rl_preview", "rl_compare"):
        paths.extend(sorted((ROOT / "components" / name).glob("*.py")))
    return h.fixture.inputs() | {p.relative_to(ROOT).as_posix(): h.fixture.digest(p) for p in paths}


def main():
    global OUTPUT
    fixture = h.fixture
    if not __debug__ or media._SHA != fixture.PINS:
        raise RuntimeError("verification configuration")
    package = fixture.checked_bundle(fixture.current())
    media._BIN = package / "core/media"
    before = inputs()
    manifest = fixture.digest(package / "bundle.json")
    with ExitStack() as stack:
        h.files.require_local(AREA)
        for p in (*reversed(AREA.parents), AREA):
            if p == Path(AREA.anchor):
                continue
            if p in (AREA.parent, AREA):
                p.mkdir(exist_ok=True)
            stack.enter_context(h.files.pin(p))
        OUTPUT = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(h.files.pin(OUTPUT))
        print(OUTPUT.name, flush=True)
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(MediaTests))
        stable = (inputs() == before and fixture.checked_bundle(fixture.current()) == package
                  and fixture.digest(package / "bundle.json") == manifest and media._SHA == fixture.PINS)
        residue = len(list(OUTPUT.iterdir()))
        passed = (result.wasSuccessful() and not result.skipped and result.testsRun == 2 and stable
                  and set(EVIDENCE) == {"i06", "i07"} and residue == 0)
        report = dict(build=package.name, manifest=manifest, inputs=before, stable=stable, tools=fixture.PINS,
                      passed=passed, tests=result.testsRun, skipped=len(result.skipped), residue=residue,
                      failed=[case.id() for case, _ in result.errors + result.failures], cases=EVIDENCE)
        record = OUTPUT / "result.json"
        record.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="ascii", newline="\n")
        print("result", fixture.digest(record), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
