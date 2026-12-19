"""TASK-017H. Verify the public API on real MP4s built from synthetic inputs only."""
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp014 import run as mixed
from rl_audio.window import Track, plan
from rl_clip import preview
from rl_timeline.index import Timeline


h, media = mixed.h, mixed.media
never = h.never
_REFERENCE = ROOT / "docs/07-算法实验/EXP-014.json"
_DIGEST = "2006cb03655de8aefa3793ab5147a7199e788522f8435070169cbfc237efc15d"
_AREA = ROOT / ".local/clip-tests"
OUTPUT = None
EVIDENCE = {}


@contextmanager
def generated(folder, *, wide=False, odd=False):
    # Explicitly map audio first. The 9.009 s video outlasts sound by 2.002 s.
    video = ("testsrc2=size=1920x1080:rate=60000/1001:duration=0.2002" if wide else
             "testsrc2=size=320x180:rate=60000/1001:duration=9.009")
    args = ["-v", "error", "-nostdin", "-f", "lavfi", "-i", video]
    if not wide:
        args += ["-f", "lavfi", "-i", "sine=frequency=710:sample_rate=48000:duration=7.007",
                 "-map", "1:a:0", "-c:a", "aac"]
    if odd:
        args += ["-vf", "setsar=4/3"]
    args += ["-map", "0:v:0", "-c:v", "libx264", "-preset", "ultrafast", "-threads:v", "1",
             "-g", "30", "-bf", "0", "-video_track_timescale", "60000",
             "-movie_timescale", "240000", "-f", "mp4", "-fd", "1", "fd:"]
    with ExitStack() as stack:
        with h.temporary(folder) as dest:
            with media._tool("ffmpeg.exe", never) as exe:
                child = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=dest, stderr=subprocess.PIPE,
                                       cwd=media._BIN, env={"SystemRoot": os.environ["SystemRoot"]},
                                       timeout=30, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
            if child.returncode or child.stderr or dest.seek(0, 2) <= 0:
                raise ValueError("synthetic generator")
            handle = stack.enter_context(h.readonly(dest))
        yield handle


def open_case(handle, key, first, last, cancelled=never):
    return preview.open_preview(handle, key, first, last, OUTPUT, cancelled)


def index_of(handle, fingerprint):
    with h.reader.open_video(handle, fingerprint, never) as video:
        return video.index


class ClipTests(unittest.TestCase):
    def tearDown(self):
        self.assertEqual(list(OUTPUT.iterdir()), [])

    def refused(self, context, code=None, hint=None):
        with self.assertRaises(media.IngestError) as caught:
            with context:
                self.fail("bad output delivered")
        if code:
            self.assertEqual(caught.exception.code, code)
        if hint:
            self.assertEqual(caught.exception.hint, hint)

    def verify(self, name, handle, key, index, a, b, width=320, height=180):
        before = set(OUTPUT.iterdir())
        first, last = index.key_at(a), index.key_at(b)
        right = index.elapsed(index.key_at(b + 1)) if b + 1 < len(index) else index.duration
        with open_case(handle, key, first, last) as clip:
            output = clip.stream
            self.assertEqual(output.tell(), 0)
            self.assertFalse(output.writable())
            self.assertEqual(output.read(8)[4:], b"ftyp")
            self.assertEqual(h.digest(output), clip.fingerprint)
            self.assertEqual(clip.duration, right - index.elapsed(first))
            self.assertEqual(clip.mapping.preview.fingerprint, clip.fingerprint)
            self.assertEqual(clip.mapping.source.fingerprint, key)
            self.assertEqual(len(clip.mapping), b - a + 1)
            for j in range(a, b + 1):
                target = clip.mapping.to_preview(index.key_at(j))
                self.assertEqual(clip.mapping.to_source(target), index.key_at(j))
                self.assertEqual(clip.mapping.at(index.elapsed(index.key_at(j)) - index.elapsed(first)),
                                 index.key_at(j))
            self.assertEqual(clip.mapping.at(clip.duration), last)
            picks = sorted({0, len(clip.mapping) // 2, len(clip.mapping) - 1})
            frames = h.sequential(output, picks, width * height * 3)
            with h.reader.open_video(output, clip.fingerprint, never) as read:
                for i in reversed(picks):
                    actual = read.read(read.index.key_at(i))
                    self.assertEqual((actual.width, actual.height), (width, height))
                    self.assertEqual(actual.rgb24, frames[i])
            EVIDENCE[name] = dict(source=key, stream=index.stream, preview=clip.fingerprint,
                                  frames=len(clip.mapping), first=a, last=b, duration=str(clip.duration),
                                  size=[width, height], sound=clip.audio.status, samples=clip.audio.count,
                                  stats=mixed.audio.sha(clip.mapping.stats),
                                  rgb=mixed.audio.sha(b"".join(frames.values())))
        self.assertTrue(output.closed)
        with self.assertRaises(ValueError):
            output.read(1)
        self.assertFalse(handle.closed)
        self.assertEqual(h.digest(handle), key)
        self.assertEqual(set(OUTPUT.iterdir()), before)
        return clip

    def test_fixed_and_alternate_windows(self):
        baseline = json.loads(_REFERENCE.read_bytes())["cases"]
        for row in baseline:
            name = row["name"]
            spec = mixed.sources.SPECS[name]
            with self.subTest(name=name), mixed.sources.source(OUTPUT, spec) as (handle, info):
                key = row["fixture"]["source"]
                self.assertEqual(info["source"], key)
                index = index_of(handle, key)
                if name == "multi":
                    self.refused(open_case(handle, key, index.key_at(0), index.key_at(1)), "INVALID")
                    continue
                result = self.verify(name, handle, key, index, spec.first, spec.stop - 1)
                # The same encoder configuration must give the exact known media,
                # including the audio content independently checked in EXP-014.
                self.assertEqual(result.fingerprint, row["preview"])
                self.assertEqual(EVIDENCE[name]["stats"], row["stats"])
                self.assertEqual(EVIDENCE[name]["rgb"], row["preview_rgb"])
                self.assertEqual(result.audio.count, row["audio"].get("effective"))
                if name == "g05":
                    single = self.verify("single", handle, key, index, 90, 90)
                    self.assertEqual(single.duration, Fraction(4004, 60000))
                    self.assertEqual(single.audio.count, 3203)
                if name == "g02":
                    self.assertEqual(result.duration, Fraction(1001, 500))
                    self.assertNotEqual(result.duration, Fraction(88289, 44100))
                    other = self.verify("alternate", handle, key, index, 6, 76)
                    self.assertEqual(other.audio.count, 52238)

    def test_source_longer_than_limit_and_audio_first(self):
        with generated(OUTPUT) as handle:
            key = h.digest(handle)
            index = index_of(handle, key)
            self.assertEqual((len(index), index.stream, index.duration), (540, 1, Fraction(9009, 1000)))
            self.refused(open_case(handle, key, index.key_at(0), index.key_at(539)), "INVALID")
            both = self.verify("audio-first", handle, key, index, 360, 449)
            self.assertEqual(both.audio.track.stream, 0)
            self.assertEqual((both.audio.skip, both.audio.count), (288288, 48048))
            empty = self.verify("empty", handle, key, index, 449, 539)
            self.assertEqual((empty.audio.status, empty.audio.count), ("empty", 0))

    def test_downscale_and_non_square(self):
        with generated(OUTPUT, wide=True) as handle:
            key = h.digest(handle)
            self.verify("wide", handle, key, index_of(handle, key), 0, 11, 1280, 720)
        with generated(OUTPUT, wide=True, odd=True) as handle:
            key = h.digest(handle)
            index = index_of(handle, key)
            self.refused(open_case(handle, key, index.key_at(0), index.key_at(1)), "INVALID")

    def test_cover_and_corrupted_tail(self):
        with ExitStack() as stack:
            base, rows = h.fixtures(stack)
            for name in ("hevc", "tail"):
                item = rows[name]
                key = item["sha256"]
                with h.locked(base / item["path"]) as handle:
                    self.assertEqual(h.digest(handle), key)
                    if name == "hevc":
                        self.verify("cover", handle, key, index_of(handle, key), 114, 179)
                    else:
                        first = preview.FrameKey(key, 0, 0, Fraction(1, 60000))
                        self.refused(open_case(handle, key, first, first), "INVALID")
                    self.assertEqual(h.digest(handle), key)

    def test_window_and_output_limits(self):
        for n in [1024, 1025]:
            index = Timeline("a"*64, 0, Fraction(1, 60000), [(i, True, 1) for i in range(n)])
            if n == 1024:
                self.assertEqual(preview._interval(index, index.key_at(0), index.key_at(n-1)), (1024, 1024))
            else:
                with self.assertRaises(media.IngestError):
                    preview._interval(index, index.key_at(0), index.key_at(n-1))
        for length in [480000, 480001]:
            index = Timeline("a"*64, 0, Fraction(1, 60000), [(10, True, length)])
            if length == 480000:
                self.assertEqual(preview._interval(index, index.key_at(0), index.key_at(0)), (1, 480010))
            else:
                with self.assertRaises(media.IngestError):
                    preview._interval(index, index.key_at(0), index.key_at(0))
        self.assertEqual(preview._fit(3840, 2160), (1280, 720))
        self.assertEqual(preview._fit(1080, 1920), (396, 704))
        with self.assertRaises(media.IngestError):
            preview._fit(4001, 3001)

    def test_wrong_input_and_cancellation(self):
        with h.temporary(OUTPUT) as writable:
            self.refused(open_case(writable, "a"*64, None, None), "DENIED")
        with mixed.sources.source(OUTPUT, mixed.sources.SPECS["g01"]) as (handle, info):
            key = info["source"]
            index = index_of(handle, key)
            a, b = index.key_at(0), index.key_at(5)
            self.refused(open_case(handle, key, a, b, lambda: True), "DENIED", "cancelled")
            self.refused(open_case(handle, "f"*64, a, b), "CONFLICT", "changed")
            for wrong in (None, replace(a, time_base=Fraction(1, 1000)),
                          replace(a, stream=1), replace(a, pts=3), replace(a, fingerprint="b"*64)):
                self.refused(open_case(handle, key, wrong, b), "INVALID")
            self.refused(open_case(handle, key, b, a), "INVALID")
            self.refused(preview.open_preview(handle, key, a, b, Path("relative"), never), "DENIED")
            late = plan(index, a, b, Track(key, 1, 48000, 1, 1, 5000))
            with self.assertRaises(media.IngestError):
                preview._arguments(late, 6006, 6, (320, 180))
            active = False
            verify = preview.sound.verify

            def after(*args):
                nonlocal active
                verify(*args)
                active = True

            with patch.object(preview.sound, "verify", after):
                self.refused(open_case(handle, key, a, b, lambda: active), "DENIED", "cancelled")
            marker = OSError("consumer")
            with self.assertRaises(OSError) as raised:
                with open_case(handle, key, a, b) as clip:
                    raise marker
            self.assertIs(raised.exception, marker)
            self.assertTrue(clip.stream.closed)
            self.assertEqual(h.digest(handle), key)

    def test_probe_thread_failure_and_retry(self):
        with mixed.sources.source(OUTPUT, mixed.sources.SPECS["g01"]) as (source, info):
            key = info["source"]
            index = index_of(source, key)
            first, last = index.key_at(0), index.key_at(3)
            before = set(OUTPUT.iterdir())
            launch, start = subprocess.Popen, threading.Thread.start
            for probe_source in (True, False):
                for position in (1, 2):
                    with self.subTest(source=probe_source, position=position):
                        children, workers = [], []
                        selected = False

                        def monitor(*args, **kwargs):
                            nonlocal selected
                            child = launch(*args, **kwargs)
                            children.append(child)
                            selected = (child.stdout is not None and
                                        (kwargs["stdin"] is source) == probe_source)
                            return child

                        def fail_start(worker):
                            if selected:
                                workers.append(worker)
                                if len(workers) == position:
                                    raise RuntimeError("probe reader unavailable")
                            return start(worker)

                        with patch.object(subprocess, "Popen", monitor), \
                                patch.object(threading.Thread, "start", fail_start):
                            self.refused(open_case(source, key, first, last), "UNAVAILABLE", "tool")
                        self.assertEqual(len(workers), position)
                        self.assertFalse(any(t.is_alive() for t in workers))
                        self.assertTrue(all(c.returncode is not None and c.stderr.closed and
                                            (c.stdout is None or c.stdout.closed) for c in children))
                        self.assertEqual(set(OUTPUT.iterdir()), before)
                        self.assertEqual(h.digest(source), key)
            marker = RuntimeError("consumer")
            with self.assertRaises(RuntimeError) as raised:
                with open_case(source, key, first, last) as clip:
                    self.assertEqual(h.digest(clip.stream), clip.fingerprint)
                    raise marker
            self.assertIs(raised.exception, marker)
            self.assertTrue(clip.stream.closed)
            self.assertEqual(h.digest(source), key)

    def test_corrupt_transcode(self):
        for name, mode in (("g02", "short-audio"), ("g05", "short-tick")):
            spec = mixed.sources.SPECS[name]
            with self.subTest(mode=mode), mixed.sources.source(OUTPUT, spec) as (handle, info):
                key = info["source"]
                index = index_of(handle, key)
                args = preview._arguments

                def damaged(*params):
                    cmd = args(*params)
                    if mode == "short-audio":
                        pos = cmd.index("-af") + 1
                        self.assertIn("end_sample=100796", cmd[pos])
                        cmd[pos] = cmd[pos].replace("end_sample=100796", "end_sample=100795")
                    else:
                        pos = cmd.index("-bsf:v") + 1
                        self.assertIn("4004", cmd[pos])
                        cmd[pos] = cmd[pos].replace("4004", "4003")
                    return cmd

                with patch.object(preview, "_arguments", damaged):
                    self.refused(open_case(handle, key, index.key_at(spec.first), index.key_at(spec.stop-1)),
                                 "INVALID")
                self.assertEqual(h.digest(handle), key)


def inputs():
    paths = [Path(__file__).resolve(), _REFERENCE, *sorted((ROOT / "components/rl_clip").glob("*.py"))]
    return mixed.inputs() | {p.relative_to(ROOT).as_posix(): h.fixture.digest(p) for p in paths}


def main():
    global OUTPUT
    fixture = h.fixture
    if not __debug__ or media._SHA != fixture.PINS or fixture.digest(_REFERENCE) != _DIGEST:
        raise RuntimeError("verification configuration")
    package = fixture.checked_bundle(fixture.current())
    media._BIN = package / "core/media"
    before = inputs()
    manifest = fixture.digest(package / "bundle.json")
    with ExitStack() as stack:
        h.files.require_local(_AREA)
        for p in (*reversed(_AREA.parents), _AREA):
            if p == Path(_AREA.anchor):
                continue
            if p in (_AREA.parent, _AREA):
                p.mkdir(exist_ok=True)
            stack.enter_context(h.files.pin(p))
        folder = Path(tempfile.mkdtemp(dir=_AREA))
        stack.enter_context(h.files.pin(folder))
        print(folder.name, flush=True)
        OUTPUT = folder
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ClipTests))
        stable = (inputs() == before and fixture.checked_bundle(fixture.current()) == package
                  and fixture.digest(package / "bundle.json") == manifest)
        residue = len(list(folder.iterdir()))
        passed = (result.wasSuccessful() and not result.skipped and result.testsRun == 8 and stable
                  and len(EVIDENCE) == 12 and residue == 0)
        report = dict(build=package.name, manifest=manifest, inputs=before, stable=stable, tools=fixture.PINS,
                      passed=passed, tests=result.testsRun, skipped=len(result.skipped), residue=residue,
                      failed=[case.id() for case, _ in result.errors + result.failures], cases=EVIDENCE)
        record = folder / "result.json"
        record.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="ascii", newline="\n")
        print("result", fixture.digest(record), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
