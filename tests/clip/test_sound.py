"""TEST-017H h03/h04/h06. Real MP4 tracks plus bounded parser fault injection."""
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from fractions import Fraction
from io import BytesIO
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/timeline")]
import check as fixture
from experiments.exp012 import run as handles
import rl_files as files
import rl_media as media
from rl_audio.window import Track, Window, plan
from rl_clip import sound
from rl_timeline import reader
from rl_timeline.index import Timeline


_AREA = ROOT / ".local/017h-sound"
_KEY = "8" * 64
_NEVER = handles.never
_EVIDENCE = []


@contextmanager
def _make(folder, samples=96096, rate=48000, channels=2, order="va", delay=0, edit=True):
    # The 10 s video outlasts most audio tracks. All tracks start at PTS
    # zero unless a deliberate edit is requested. No media path is passed.
    args = ["-v", "error", "-xerror", "-nostdin", "-nostats",
            "-f", "lavfi", "-i", "testsrc2=size=96x64:rate=5:duration=10"]
    if "a" in order:
        args += ["-f", "lavfi", "-i", f"sine=frequency=853:sample_rate={rate}:duration=10"]
    for kind in order:
        args += ["-map", "1:a" if kind == "a" else "0:v"]
    if "a" in order:
        filters = f"atrim=end_sample={samples}"
        if delay:
            filters += f",asetpts=PTS+{delay}"
        args += ["-c:a", "aac", "-profile:a", "aac_low", "-ac:a", str(channels),
                 "-af", filters]
    if not edit:
        args += ["-use_editlist", "0"]
    args += ["-map_metadata", "-1", "-c:v", "libx264", "-bf", "0", "-threads:v", "1",
             "-movie_timescale", str(math.lcm(120000, rate)), "-video_track_timescale", "60000",
             "-f", "mp4", "-fd", "1", "fd:"]
    with ExitStack() as stack:
        with handles.temporary(folder) as dest:
            with media._tool("ffmpeg.exe", _NEVER) as exe:
                proc = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=dest,
                                      stderr=subprocess.PIPE, cwd=media._BIN,
                                      env={"SystemRoot": os.environ["SystemRoot"]}, timeout=20,
                                      close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
            if proc.returncode or proc.stderr or not 0 < dest.seek(0, 2) < 2**20:
                raise ValueError("fixture encode")
            source = stack.enter_context(handles.readonly(dest))
        key = handles.digest(source)
        yield source, key
        if source.closed or handles.digest(source) != key:
            raise ValueError("fixture changed")
        _EVIDENCE.append(dict(order=order, fingerprint=key, samples=samples if "a" in order else None,
                              rate=rate if "a" in order else None, channels=channels if "a" in order else None,
                              delay=delay, edit=edit))


def _window(rate=48000, channels=2):
    # This window uses the exact PTS from EXP-014 g01 and g02.
    src = Timeline(_KEY, 0, Fraction(1, 60000), [(17017, True, 120120)])
    return plan(src, src.key_at(0), src.key_at(0), Track(_KEY, 1, rate, channels, 0, 3 * rate))


class Sound(unittest.TestCase):
    def tearDown(self):
        self.assertEqual(list(self.folder.iterdir()), [])

    def denied(self, fn, *args, code=("INVALID", "format")):
        with self.assertRaises(media.IngestError) as ctx:
            fn(*args)
        self.assertEqual((ctx.exception.code, ctx.exception.hint), code)

    def test_long_source_audio_first_and_empty_tail(self):
        n = 8 * 48000
        with (_make(self.folder, n, order="av") as (source, key),
              _make(self.folder, n) as (output, out_key),
              _make(self.folder, order="v") as (silent, muted_key)):
            track = sound.scan(source, key, _NEVER)
            self.assertEqual(track, Track(key, 0, 48000, 2, 0, n))
            self.assertIsNone(sound.scan(silent, muted_key, _NEVER))
            with reader.open_video(source, key, _NEVER) as video:
                t = video.index
                self.assertEqual((t.stream, t.duration, len(t)), (1, Fraction(10), 50))
                head = plan(t, t.key_at(0), t.key_at(39), track)
                tail = plan(t, t.key_at(40), t.key_at(49), track)
                absent = plan(t, t.key_at(40), t.key_at(49), None)
            self.assertEqual((head.count, tail.status, tail.count), (n, "empty", 0))
            self.assertIsNone(sound.verify(output, out_key, head, _NEVER))
            self.denied(sound.verify, source, key, head, _NEVER)
            self.denied(sound.verify, silent, muted_key, head, _NEVER)
            for window in (tail, absent):
                self.assertIsNone(sound.verify(silent, muted_key, window, _NEVER))
                self.denied(sound.verify, output, out_key, window, _NEVER)

    def test_fractional_bounds_and_short_audio(self):
        window = _window(44100)
        self.assertEqual((window.skip, window.count), (12507, 88289))
        for n in (88288, 88289, 88290):
            with self.subTest(n=n), _make(self.folder, n, 44100) as (output, key):
                self.assertEqual(sound.scan(output, key, _NEVER).samples, n)
                if n == window.count:
                    self.assertIsNone(sound.verify(output, key, window, _NEVER))
                else:
                    self.denied(sound.verify, output, key, window, _NEVER)
        for n in (1, 1024, 1025):
            with self.subTest(n=n), _make(self.folder, n, channels=1) as (output, key):
                base = _window(channels=1)
                early = replace(base, track=replace(base.track, samples=base.start + n))
                self.assertEqual(early.count, n)
                self.assertIsNone(sound.verify(output, key, early, _NEVER))
                late = replace(base, track=replace(base.track, start=base.start + 1, samples=n))
                self.assertEqual((late.offset, late.count), (1, n))
                self.denied(sound.verify, output, key, late, _NEVER)

    def test_malformed_or_unsupported_tracks(self):
        cases = [dict(order="vaa"), dict(rate=32000), dict(edit=False), dict(delay=2048)]
        for case in cases:
            with self.subTest(case=case), _make(self.folder, **case) as (source, key):
                self.denied(sound.scan, source, key, _NEVER)
        with _make(self.folder) as (source, key):
            self.denied(sound.verify, source, key, _window(channels=1), _NEVER)
            self.denied(sound.scan, source, "C" * 64, _NEVER)
            self.denied(sound.verify, source, key, None, _NEVER)
        self.denied(sound.scan, source, key, _NEVER)
        with handles.temporary(self.folder) as writable:
            self.denied(sound.scan, writable, _KEY, _NEVER)

    def test_cancel_during_scan_and_pcm_then_reuse(self):
        popen = subprocess.Popen
        with _make(self.folder) as (source, key):
            window = _window()
            for fn, args, number in ((sound.scan, (), 2), (sound.verify, (window,), 3)):
                launched = []

                def observe(*a, **kw):
                    launched.append(popen(*a, **kw))
                    return launched[-1]

                with patch.object(subprocess, "Popen", side_effect=observe):
                    self.denied(fn, source, key, *args, lambda: len(launched) == number,
                                code=("DENIED", "cancelled"))
                self.assertEqual(len(launched), number)
                self.assertTrue(all(p.poll() is not None for p in launched))
                fn(source, key, *args, _NEVER)
            with patch.object(Window, "trim", side_effect=ValueError("bad PCM")) as trim:
                self.denied(sound.verify, source, key, window, _NEVER)
                trim.assert_called_once()

    def test_bounded_metadata(self):
        info = dict(index=0, codec_name="aac", profile="LC", codec_type="audio",
                    sample_rate="48000", time_base="1/48000", start_pts=0, channels=1,
                    channel_layout="mono", duration_ts=1025, nb_frames="3")

        def packet(fields):
            return json.dumps(dict(streams=[fields], programs=[], stream_groups=[])).encode()

        raw = packet(info)
        self.assertEqual(sound._info(BytesIO(raw), _KEY), (Track(_KEY, 0, 48000, 1, 0, 1025),))
        variants = [raw + b" " * 65536, raw.replace(b'"index": 0', b'"index": 0, "index": 0')]
        for k, v in (("index", False), ("channels", True), ("sample_rate", "048000"),
                     ("start_pts", 0.0), ("time_base", "2/96000"), ("profile", "HE"),
                     ("nb_frames", "2"), ("channel_layout", "stereo"), ("duration_ts", 0)):
            variants.append(packet(dict(info, **{k: v})))
        for bad in variants:
            with self.assertRaises((ValueError, media.IngestError)):
                sound._info(BytesIO(bad), _KEY)

    def test_streamed_packets_frames_and_pcm_limits(self):
        track = Track(_KEY, 0, 48000, 1, 0, 1025)
        records = [b"packet|0|-1024|-1024|1024|KD_|Skip Samples|1024|0|0|0",
                   b"packet|0|0|0|1024|K__", b"frame|0|0|1024|1024|1|mono",
                   b"packet|0|1024|1024|1|K__", b"frame|0|1024|1|1024|1|mono"]
        for eol in (b"\n", b"\r\n"):
            raw = eol.join(records) + eol
            self.assertEqual(sound._frames(BytesIO(raw), track, False), [])
            self.assertEqual(sound._frames(BytesIO(raw), track, True), [(0, 1024), (1024, 1024)])
            cases = [raw[:-1], raw + eol, raw + records[-1] + eol, b"x" * 128 + raw]
            for row in records:
                cases.extend((raw.replace(row + eol, b""), raw.replace(row, row + eol + row)))
                for field in range(len(row.split(b"|"))):
                    changed = row.split(b"|")
                    changed[field] = b"1" if changed[field] == b"0" else b"0"
                    cases.append(raw.replace(row, b"|".join(changed)))
            for bad in cases:
                self.denied(sound._frames, BytesIO(bad), track, True)
        for n in (4095, 4097, 8192):
            channel = BytesIO(bytes(n))
            self.denied(sound._pcm, channel, 4096)
            self.assertLessEqual(channel.tell(), 4097)


def inputs():
    paths = [Path(__file__).resolve(), Path(sound.__file__), Path(handles.__file__),
             ROOT / "components/rl_clip/__init__.py", ROOT / "components/rl_audio/window.py",
             ROOT / "components/rl_audio/__init__.py", ROOT / "tools/bundle_check.py"]
    return fixture.inputs() | {p.relative_to(ROOT).as_posix(): fixture.digest(p) for p in paths}


@contextmanager
def workspace():
    files.require_local(_AREA)
    with ExitStack() as stack:
        for path in (*reversed(_AREA.parents), _AREA):
            if path == Path(_AREA.anchor):
                continue
            if path in (_AREA.parent, _AREA):
                path.mkdir(exist_ok=True)
            stack.enter_context(files.pin(path))
        folder = Path(tempfile.mkdtemp(dir=_AREA))
        stack.enter_context(files.pin(folder))
        print(folder.name, flush=True)
        yield folder


def main():
    if not __debug__ or fixture.PINS != media._SHA:
        raise ValueError("unexpected test configuration")
    package = fixture.checked_bundle(fixture.current())
    stamp = fixture.digest(package / "bundle.json")
    before = inputs()
    _EVIDENCE.clear()
    with workspace() as folder, patch.object(media, "_BIN", package / "core/media"):
        Sound.folder = folder
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Sound)
        cases = [case.id().split(".")[-1] for case in suite]
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        stable = (fixture.checked_bundle(fixture.current()) == package
                  and fixture.digest(package / "bundle.json") == stamp and before == inputs())
        residue = len(list(folder.iterdir()))
        passed = (result.wasSuccessful() and not result.skipped and result.testsRun == len(cases)
                  and stable and not residue)
        report = dict(passed=passed, tests=result.testsRun, skipped=len(result.skipped), cases=cases,
                      failed=[case.id() for case, _ in result.errors + result.failures],
                      stable=stable, build=package.name, manifest=stamp, inputs=before, tools=fixture.PINS,
                      synthetic=_EVIDENCE, residue=residue)
        with (folder / "result.json").open("x", encoding="ascii", newline="\n") as file:
            file.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
        print("result", fixture.digest(folder / "result.json"), flush=True)
        return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
