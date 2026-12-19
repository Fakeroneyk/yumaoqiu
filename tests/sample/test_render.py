"""109B3b d08.1–5. Encode and independently read freshly synthesized MP4s."""
from contextlib import contextmanager
import errno
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("src/core", "components", "tests/inspection", "tests/sample")]
import fixtures
import rl_files as files
import rl_media as media
from rl_clip import preview, writer
from rl_session.session import open_session
from rl_timeline.index import FrameKey


AREA = ROOT / ".local/109b3b-render"
TICK = Fraction(1, 60000)
REPORT = None
CASES = []


def never():
    return False


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs():
    paths = [ROOT / "tests/inspection/media_cases.py", ROOT / "components/rl_sample.py",
             Path(__file__).resolve(), Path(fixtures.__file__)]
    paths.extend(ROOT / "src/core" / (name + ".py")
                 for name in ("rl_files", "rl_ingest", "rl_media", "rl_wire"))
    for directory in ("rl_audio", "rl_clip", "rl_preview", "rl_session", "rl_timeline"):
        paths.extend((ROOT / "components" / directory).glob("*.py"))
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}


def corner_colors(rgb):
    colors = []
    for x, y in ((16, 16), (304, 16), (304, 164), (16, 164)):
        start = 3 * (y * 320 + x)
        colors.append(tuple(c > 128 for c in rgb[start:start+3]))
    return colors


class SampleRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools = Path(shutil.which("ffmpeg.exe")).resolve().parent
        cls.enterClassContext(patch.object(media, "_BIN", tools))
        cls.ff = cls.enterClassContext(media._tool("ffmpeg.exe", never))
        cls.probe = cls.enterClassContext(media._tool("ffprobe.exe", never))
        AREA.mkdir(parents=True, exist_ok=True)
        folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory(dir=REPORT or AREA)))
        cls.scratch = folder / "output"
        cls.scratch.mkdir()
        cls.clips = fixtures.create(cls.ff, folder)

    def tearDown(self):
        self.assertEqual(list(self.scratch.iterdir()), [])

    @contextmanager
    def source(self, key):
        path = self.clips[key]
        before = digest(path), path.stat().st_mtime_ns
        try:
            with files._file(path) as source:
                yield source, before[0]
                self.assertFalse(source.closed)
        finally:
            self.assertEqual(before, (digest(path), path.stat().st_mtime_ns))

    @contextmanager
    def movie(self, key):
        with self.source(key) as (source, fingerprint):
            ref = fixtures.decode(self.ff, self.probe, source)
            self.assertEqual(ref.fingerprint, fingerprint)
            self.assertEqual(ref.video["time_base"], "1/60000")
            with open_session(source, fingerprint, never) as session:
                index = session.index
                keys = [FrameKey(fingerprint, ref.video["index"], row["pts"], TICK) for row in ref.frames]
                self.assertEqual([index.key_at(i) for i in range(len(index))], keys)
                tail = ref.frames[-1]["duration"]
                self.assertEqual(index.duration, (keys[-1].pts + tail - keys[0].pts) * TICK)
                yield session, ref

    def rejected(self, context, hint="format"):
        with self.assertRaises(media.IngestError) as error, context:
            self.fail("invalid window delivered")
        self.assertEqual(error.exception.hint, hint)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def picture(self, image, key, ref, ordinal):
        self.assertEqual((image.key, image.width, image.height),
                         (key, ref.video["width"], ref.video["height"]))
        self.assertEqual(hashlib.sha256(image.rgb24).digest(), hashlib.sha256(ref.rgb[ordinal]).digest())

    def samples(self, decoded, rate, channels, valid):
        track = decoded.audio
        self.assertEqual((track["codec_name"], int(track["sample_rate"]), track["channels"],
                          track["time_base"], track["start_pts"], track["duration_ts"]),
                         ("aac", rate, channels, f"1/{rate}", 0, valid))
        self.assertEqual([(r["pts"], r["duration"], r["nb_samples"]) for r in decoded.blocks],
                         [(i, min(1024, valid - i), 1024) for i in range(0, valid, 1024)])
        self.assertEqual(len(decoded.pcm), channels * len(decoded.blocks) * 1024)

    def audio(self, plan, ref, result, begin, end):
        if ref.audio is None:
            self.assertEqual(plan.status, "absent")
            self.assertIsNone(result.audio)
            return
        rate, channels = int(ref.audio["sample_rate"]), ref.audio["channels"]
        valid = ref.audio["duration_ts"]
        self.samples(ref, rate, channels, valid)
        # Round the two absolute timestamps separately. AAC priming and residual
        # padding do not belong to the interval of valid samples.
        start, stop = [(t * rate + 30000) // 60000 for t in (begin, end)]
        count = max(0, min(stop, valid) - start)
        self.assertEqual((plan.start, plan.stop, plan.count, plan.skip, plan.offset),
                         (start, stop, count, min(start, valid), 0))
        if not count:
            self.assertEqual(plan.status, "empty")
            self.assertIsNone(result.audio)
            return
        self.assertEqual(plan.status, "present")
        self.assertEqual(result.audio["index"], 1)
        self.samples(result, rate, channels, count)
        # At the head, centre and tail, compare each channel to the original
        # decoded waveform, including adjacent sample positions as controls.
        worst = 1.0
        drift = []
        for c in range(channels):
            for i in (1024, count // 2, count - 5120):
                observed = result.pcm[i*channels+c:(i+4096)*channels+c:channels]
                scores = []
                shifts = (-1, 0, 1, -start) if (rate, channels) == (48000, 2) else (-1, 0, 1)
                for shift in shifts:
                    offset = (start + i + shift) * channels + c
                    source = ref.pcm[offset:offset+4096*channels:channels]
                    scale = math.sqrt(math.sumprod(source, source) * math.sumprod(observed, observed))
                    scores.append(math.sumprod(source, observed) / scale)
                self.assertGreater(scores[1], max(0.95, scores[0], scores[2]))
                if len(scores) == 4:
                    drift.append(abs(scores[3]))
                    self.assertLess(drift[-1], 0.5)
                worst = min(worst, scores[1])
        return round(worst, 6), round(max(drift), 6) if drift else None

    def render(self, session, ref, position, first, last, end, *, corners=False):
        # 'first', 'last' and 'end' are fixture expectations, independent of seek/window.
        index = session.index
        pts = [f["pts"] for f in ref.frames]
        start = pts[first]
        size = ref.video["width"], ref.video["height"]
        count = last - first + 1
        picks = sorted({0, count // 2, count - 1})
        for n in picks:
            key = index.key_at(first + n)
            self.picture(session.read(key), key, ref, first + n)
        with session.sample(position, self.scratch) as window:
            clip = window.clip
            self.assertFalse(clip.stream.writable())
            self.assertEqual(clip.stream.tell(), 0)
            result = fixtures.decode(self.ff, self.probe, clip.stream)
            self.assertEqual(result.fingerprint, clip.fingerprint)
            self.assertEqual(result.covers, [])
            video = result.video
            self.assertEqual((video["codec_name"], video["pix_fmt"], video["index"], video["time_base"],
                              video["width"], video["height"]), ("h264", "yuv420p", 0, "1/120000", *size))
            span = clip.audio.sample
            self.assertIs(span.source, index)
            self.assertEqual((span.first, span.last, span.frames, span.end_pts),
                             (index.key_at(first), index.key_at(last), count, end))
            self.assertEqual((span.start, span.stop), ((start-pts[0])*TICK, (end-pts[0])*TICK))
            self.assertEqual(span.duration, (end - start) * TICK)
            self.assertEqual(clip.duration, span.duration)
            expected = [(t - start) * 2 for t in pts[first:last+1]] + [(end - start) * 2]
            self.assertEqual([(f["pts"], f["duration"]) for f in result.frames],
                             [(a, b-a) for a, b in zip(expected, expected[1:])])
            mapping = clip.mapping
            self.assertEqual(len(mapping), count)
            self.assertEqual(mapping.at(clip.duration), span.last)
            for n, t in enumerate(expected[:-1]):
                source = index.key_at(first + n)
                dest = FrameKey(result.fingerprint, 0, t, TICK / 2)
                self.assertEqual(mapping.preview.key_at(n), dest)
                self.assertEqual(mapping.to_preview(source), dest)
                self.assertEqual(mapping.to_source(dest), source)
                self.assertEqual(mapping.at(t * TICK / 2), source)
                if n in picks:
                    request = window.key_for(source)
                    self.picture(window.read(request), dest, result, n)
                    # Check the actual content as well as timestamps. Source and
                    # preview differ by lossy encoding, so compare RGB error.
                    rgb = result.rgb[n]
                    err = sum(abs(a-b) for a, b in zip(rgb, ref.rgb[first+n], strict=True))
                    self.assertLess(err, 10 * len(rgb))
                    if len(ref.rgb) <= 12:
                        distances = [sum(abs(a-b) for a, b in zip(rgb[::17], frame[::17]))
                                     for frame in ref.rgb]
                        self.assertEqual(distances.index(min(distances)), first + n)
                    if corners:
                        for picture in (ref.rgb[first+n], rgb):
                            self.assertEqual(corner_colors(picture),
                                             [(1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1)])
            correlation, drift = self.audio(clip.audio, ref, result, start, end) or (None, None)
            evidence = dict(source=ref.fingerprint, preview=result.fingerprint, position=str(position),
                            first=start, end=end, frames=count, decoded=picks, sound=clip.audio.status,
                            start_sample=clip.audio.start, stop_sample=clip.audio.stop,
                            samples=clip.audio.count, min_correlation=correlation, zero_origin_error=drift)
        self.assertTrue(clip.stream.closed)
        with self.assertRaises(media.IngestError):
            window.read(request)
        self.assertEqual(list(self.scratch.iterdir()), [])
        CASES.append(evidence)

    def test_d08_1_one_tick(self):
        for tail, expected in [(600, 599999), (601, 600000), (602, 600000)]:
            with self.subTest(tail=tail), self.movie(tail) as (session, ref):
                index = session.index
                self.assertEqual([index.key_at(i).pts for i in range(len(index))], [9000, 30000, 608399])
                self.assertEqual(index.duration, (599399 + tail) * TICK)
                self.assertEqual((ref.audio["sample_rate"], ref.audio["duration_ts"]), ("48000", 528000))
                self.rejected(session.preview(index.key_at(0), index.key_at(2), self.scratch))
                self.render(session, ref, Fraction(0), 0, 2, 9000 + expected)

    def test_d08_2_held_change_and_exact_end(self):
        with self.movie("held") as (session, ref):
            self.assertEqual([f["pts"] for f in ref.frames],
                             [9100, 129100, 429100, 489100, 729100, 1329100])
            self.assertEqual((ref.audio["sample_rate"], ref.audio["duration_ts"]), ("44100", 573300))
            self.assertEqual(session.index.duration, Fraction(441, 20))
            for t in (-TICK, Fraction(441, 20) + TICK):
                self.rejected(session.sample(t, self.scratch))
            # The frame at 729100 is on the exclusive end. 129100 ticks is
            # 94888.5 samples at 44.1 kHz. The first valid sample is 94889.
            for t, first, last, end in [(Fraction(9, 2), 1, 3, 729100), (Fraction(7), 2, 4, 1029100),
                                         (Fraction(22), 5, 5, 1332100), (Fraction(441, 20), 5, 5, 1332100)]:
                with self.subTest(position=t):
                    self.render(session, ref, t, first, last, end)

    def test_d08_3_corners_and_cover(self):
        for key in ("h264", "hevc"):
            with self.subTest(key=key), self.movie(key) as (session, ref):
                self.assertEqual(ref.video["codec_name"], key)
                self.assertEqual(len(ref.covers), int(key == "hevc"))
                if ref.covers:
                    self.assertEqual(ref.video["pix_fmt"], "yuv420p10le")
                    self.assertEqual((ref.covers[0]["width"], ref.covers[0]["height"]), (96, 96))
                self.render(session, ref, Fraction(0), 0, 11, 72000, corners=True)

    def test_d08_3_wrong_output_tail(self):
        # Change only the encoded MP4's last packet. The source index, encoder
        # log, selected span, output frame count and audio all remain correct.
        original = preview._arguments
        with self.movie(602) as (session, _):
            for duration in (600, 602):
                def alter(*args):
                    command = original(*args)
                    i = command.index("-bsf:v") + 1
                    self.assertIn("eq(N,2),601,", command[i])
                    command[i] = command[i].replace(",601,", f",{duration},")
                    return command

                with self.subTest(duration=duration), patch.object(preview, "_arguments", alter), \
                        patch.object(preview, "PreviewMap", wraps=preview.PreviewMap) as verify:
                    self.rejected(session.sample(Fraction(0), self.scratch))
                    self.assertEqual(verify.call_count, 1)
                    self.assertEqual(verify.call_args.args[1].duration, (599399 + duration) * TICK)

    def test_d08_4_swept_audio_origin(self):
        with self.movie("sweep") as (session, ref):
            self.assertEqual((ref.audio["sample_rate"], ref.audio["channels"]), ("48000", 2))
            self.assertEqual([f["pts"] for f in ref.frames], [9000, 30000, 608399])
            self.render(session, ref, Fraction(0), 0, 2, 609000)
            self.assertEqual(CASES[-1]["start_sample"], 7200)

    def test_d08_4_ambiguous_and_late_audio(self):
        for key in ("two", "late"):
            with self.subTest(key=key), self.source(key) as (source, fingerprint):
                info = fixtures.probe(self.probe, source)["streams"]
                audio = [s for s in info if s["codec_type"] == "audio"]
                self.assertEqual(len(audio), 2 if key == "two" else 1)
                if key == "late":
                    self.assertGreater(audio[0]["start_pts"], 0)
                self.rejected(open_session(source, fingerprint, never))

    def test_d08_5_eight_seconds(self):
        for extra in (0, 1):
            with self.subTest(extra=extra), self.movie(f"eight-{extra}") as (session, ref):
                index = session.index
                self.assertEqual(index.duration, (480000 + extra) * TICK)
                ordinary = session.preview(index.key_at(0), index.key_at(2), self.scratch)
                if extra:
                    self.rejected(ordinary)
                else:
                    with ordinary as window:
                        self.assertEqual(window.clip.duration, 8)
                        self.assertIsNone(window.clip.audio.sample)
                self.render(session, ref, Fraction(0), 0, 2, 480000 + extra)

    def test_d08_5_frame_limit(self):
        with self.movie("dense") as (session, ref):
            self.assertEqual(len(ref.frames), 1025)
            self.assertEqual(session.index.duration, 512500 * TICK)
            self.rejected(session.sample(Fraction(0), self.scratch))
            self.render(session, ref, 500 * TICK, 1, 1024, 512500)

    def test_d08_5_byte_limit(self):
        # Scale both production bounds to the actual size of a small fixture,
        # without generating or retaining a 64 MiB output.
        self.assertEqual(preview._MAX_OUTPUT, 64 * 1024 * 1024)
        self.assertEqual(writer._LIMIT, preview._MAX_OUTPUT)
        with self.movie("h264") as (session, _):
            with session.sample(Fraction(0), self.scratch) as window:
                size = window.clip.stream.seek(0, 2)
                expected = window.clip.fingerprint
            for limit in (size, size - 1):
                with patch.object(preview, "_MAX_OUTPUT", limit), patch.object(writer, "_LIMIT", limit):
                    request = session.sample(Fraction(0), self.scratch)
                    if limit == size:
                        with request as window:
                            self.assertEqual(window.clip.fingerprint, expected)
                    else:
                        self.rejected(request)

    def test_d08_5_failures_and_retry(self):
        encoded = []
        run = writer._run

        def after_encode(exe, args, frames, source, output, check):
            stats = run(exe, args, frames, source, output, check)
            encoded.append(writer._size(output))
            return stats

        with self.source("h264") as (source, fingerprint):
            with open_session(source, fingerprint, lambda: bool(encoded)) as session:
                with patch.object(writer, "_run", after_encode):
                    self.rejected(session.sample(Fraction(0), self.scratch), "cancelled")
                self.assertEqual(len(encoded), 1)
                self.assertGreater(encoded[0], 0)
            with open_session(source, fingerprint, never) as session:
                with patch.object(writer, "_TIMEOUT", 0):
                    self.rejected(session.sample(Fraction(0), self.scratch), "timeout")
                # Inject ENOSPC while the real encoded file is still owned by the writer.
                with patch.object(writer, "_readonly", side_effect=OSError(errno.ENOSPC, "space")):
                    self.rejected(session.sample(Fraction(0), self.scratch), "space")
                with session.sample(Fraction(0), self.scratch) as window:
                    self.assertEqual(window.clip.stream.seek(0, 2), encoded[0])


if __name__ == "__main__":
    AREA.mkdir(parents=True, exist_ok=True)
    REPORT = Path(tempfile.mkdtemp(dir=AREA))
    print(REPORT.name, flush=True)
    before = inputs()
    result = unittest.main(verbosity=2, exit=False).result
    stable = inputs() == before
    evidence = dict(tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                    skips=len(result.skipped), synthetic=True, inputs=before, stable=stable,
                    tools=media._SHA, cases=CASES)
    with (REPORT / "result.json").open("x", encoding="utf8") as out:
        json.dump(evidence, out, indent=2, sort_keys=True)
    sys.exit(0 if result.wasSuccessful() and result.testsRun and not result.skipped and stable else 1)
