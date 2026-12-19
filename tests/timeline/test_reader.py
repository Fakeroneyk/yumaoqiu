"""Synthetic file integration tests. Sequential control never seeks or filters by PTS."""
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from fractions import Fraction
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

import long_fixture
import rl_files as files
import rl_media as media
from rl_timeline import reader


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = {}
OUTPUT = None
BASE = ROOT / ".local/media-tests"


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def manifest(prefix, sha):
    for p in BASE.glob(prefix + "-*/verified.json"):
        if digest(p) == sha:
            return p.parent, json.loads(p.read_bytes())
    raise RuntimeError("missing pinned synthetic manifest")


def never():
    return False


@contextmanager
def locked(path):
    with ExitStack() as stack:
        files.require_local(path)
        for parent in reversed(path.parents):
            if parent != Path(path.anchor):
                stack.enter_context(files.pin(parent))
        yield stack.enter_context(files._file(path))


def sequential(source, ordinals, size):
    # Decode in presentation order. Only the requested ordinals reach the pipe.
    selector = "+".join(f"eq(n\\,{i})" for i in ordinals)
    args = ["-xerror", "-nostdin", "-noautorotate", *media._INPUT, "-map", "0:V:0",
            "-vf", "select=" + selector, "-fps_mode", "passthrough", "-pix_fmt", "rgb24",
            "-threads:v", "1", "-f", "rawvideo", "pipe:1"]
    data = media._run("ffmpeg.exe", args, source, lambda out: out.read(size * len(ordinals) + 1),
                      never)
    if len(data) != size * len(ordinals):
        raise ValueError("short control")
    return {n: data[i * size:(i + 1) * size] for i, n in enumerate(ordinals)}


class TestReader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base, report = manifest("EXP-011",
                                "614cf24f83f9a0384efb3bbe0f9663f3b82b054ae9ee11987050581ed1e8eaec")
        cls.rows = report["cases"]
        cls.paths = {name: base / row["path"] for name, row in cls.rows.items()}
        base = long_fixture.ensure()
        data = (base / "verified.json").read_bytes()
        if hashlib.sha256(data).hexdigest() != "692c8b598376ac034ab27454927c734973a3c690076e95f0d975f2c837c85237":
            raise RuntimeError("wrong long fixture")
        long = json.loads(data)
        cls.paths["long"] = base / long["file"]
        cls.rows["long"] = long
        cls.before = {name: digest(p) for name, p in cls.paths.items()}
        if any(cls.before[name] != row["sha256"] for name, row in cls.rows.items()):
            raise RuntimeError("synthetic fixture changed")

    @classmethod
    def tearDownClass(cls):
        if cls.before != {name: digest(p) for name, p in cls.paths.items()}:
            raise RuntimeError("source changed")

    def compare(self, name, ordinals, width, height):
        source = self.enterContext(locked(self.paths[name]))
        reference = sequential(source, ordinals, width * height * 3)
        start = time.perf_counter()
        video = self.enterContext(reader.open_video(source, self.before[name], never))
        took = time.perf_counter() - start
        elapsed = []
        for ordinal in reversed(ordinals):
            key = video.index.key_at(ordinal)
            start = time.perf_counter()
            frame = video.read(key)
            elapsed.append(round((time.perf_counter() - start) * 1000))
            self.assertEqual((frame.width, frame.height, frame.key), (width, height, key))
            self.assertIs(type(frame.rgb24), bytes)
            self.assertTrue(frame.rgb24 == reference[ordinal], (name, ordinal))
        self.assertEqual(video.index.seek(video.index.duration)[1], video.index.key_at(len(video.index) - 1))
        EVIDENCE[name] = dict(source=self.before[name], frames=len(video.index), checked=ordinals,
                              rgb_sha256=hashlib.sha256(b"".join(reference.values())).hexdigest(),
                              index_ms=round(took * 1000), reverse_read_ms=elapsed)
        return video.index

    def test_t04_cfr_vfr_main10(self):
        for name in ("a", "vfr", "hevc"):
            with self.subTest(name=name):
                pts = self.rows[name]["pts"]
                index = self.compare(name, [0, len(pts) // 2, len(pts) - 1], 320, 180)
                self.assertEqual([index.key_at(i).pts for i in range(len(index))], pts)
                if name == "vfr":
                    self.assertEqual(index.duration, Fraction(300300 - 120120, 60000))
                    self.assertGreater(index.elapsed(index.key_at(104)), Fraction(171171, 60000))

    def test_t05_reject_tail_substitution_and_cancel(self):
        for name, fp, cancel, code in [
                ("tail", "tail", never, "INVALID"), ("b", "a", never, "CONFLICT"),
                ("a", "a", lambda: True, "DENIED")]:
            with self.subTest(name=name), locked(self.paths[name]) as source:
                with self.assertRaises(media.IngestError) as caught:
                    with reader.open_video(source, self.before[fp], cancel):
                        self.fail("invalid source accepted")
                self.assertEqual(caught.exception.code, code)

    def test_t05_no_success_without_one_picture(self):
        for data in (b"", b"ab", b"abcd", b"abcdef"):
            with self.assertRaises(media.IngestError):
                reader._picture(BytesIO(data), 3)
        self.assertEqual(reader._picture(BytesIO(b"abc"), 3), b"abc")

    def test_t05_invalid_frame_reports(self):
        meta = dict(index=0, start_pts=0, width=2, height=2, nb_frames="1", time_base="1/60000")
        row = b"frame|stream_index=0|key_frame=1|pts=0|duration=1|width=2|height=2\n"
        for line in (b"", row * 2, row[:-1], row.replace(b"index=0", b"index=1"),
                     row.replace(b"pts=0", b"pts=1"), row.replace(b"pts=0", b"pts=N/A"),
                     row.replace(b"width=2", b"width=3"), row.replace(b"=1|pts", b"=2|pts"),
                     row.replace(b"pts=0", b"pts=0|pts=0"), b"x" * 512 + row):
            with self.assertRaises((ValueError, media.IngestError)):
                reader._timeline(BytesIO(line), meta, self.before["a"])

    def test_t06_long_seek(self):
        long = self.rows["long"]
        targets = [0, 48599]
        for t in long["around"]:
            i = int(t) * 60000 // 1001
            targets.extend((i, i + 1))
        index = self.compare("long", sorted(targets), 192, 108)
        self.assertEqual((len(index), index.duration), (48600, Fraction(81081, 100)))
        for t, pair in long["around"].items():
            anchor, target = index.seek(Fraction(t))
            self.assertGreater(anchor.pts, 0)
            self.assertEqual([target.pts, index.key_at(index.ordinal(target) + 1).pts], pair)

    def test_t07_ownership_and_cancellation(self):
        cancel = threading.Event()
        with locked(self.paths["a"]) as source:
            with reader.open_video(source, self.before["a"], cancel.is_set) as video:
                key = video.index.key_at(1)
                first = video.read(key)
                with self.assertRaises(ValueError):
                    video.read(replace(key, fingerprint=self.before["b"]))
                with patch.object(media.subprocess, "Popen", wraps=subprocess.Popen) as spawn:
                    original = spawn._mock_wraps
                    def interrupt(*args, **kwargs):
                        child = original(*args, **kwargs)
                        cancel.set()
                        return child
                    spawn.side_effect = interrupt
                    with self.assertRaises(media.IngestError) as caught:
                        video.read(key)
                    self.assertEqual(caught.exception.hint, "cancelled")
                    self.assertTrue(spawn.called)
                cancel.clear()
                self.assertEqual(video.read(key), first)
            with self.assertRaises(media.IngestError):
                video.read(key)

    def test_t07_concurrent_and_repeat(self):
        with locked(self.paths["a"]) as source:
            with reader.open_video(source, self.before["a"], never) as video:
                start = video.index.key_at(0)
                run = media._run
                def competing(*args):
                    with self.assertRaises(media.IngestError) as caught:
                        video.read(video.index.key_at(1))
                    self.assertEqual(caught.exception.code, "BUSY")
                    return run(*args)
                with patch.object(media, "_run", competing):
                    frame = video.read(start)
                self.assertEqual(frame, video.read(start))

    def test_t08_open_gop(self):
        with media._tool("ffmpeg.exe", never) as ffmpeg:
            p = OUTPUT / "open.mp4"
            args = [ffmpeg, "-nostdin", "-v", "error", "-n", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=stereo:d=6", "-f", "lavfi", "-i",
                    "testsrc2=size=96x64:rate=30000/1001:duration=3.003",
                    "-map", "0:a:0", "-map", "1:v:0", "-c:a", "aac", "-c:v", "libx264",
                    "-preset", "veryfast", "-vf", "setpts=PTS+31", "-fps_mode", "vfr",
                    "-bf", "3", "-x264-params", "threads=2:open-gop=1:scenecut=0:keyint=12",
                    "-video_track_timescale", "90000", p.name]
            result = subprocess.run(args, cwd=OUTPUT, capture_output=True, timeout=30,
                                    stdin=subprocess.DEVNULL, env={"SystemRoot": os.environ["SystemRoot"]},
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual((result.returncode, len(result.stderr)), (0, 0))
        self.paths["open"] = p
        self.before["open"] = digest(p)
        index = self.compare("open", [0, 11, 12, 13, 24, 35, 36, 47, 48, 59, 60, 61,
                                      71, 72, 84, 89], 96, 64)
        self.assertEqual((index.stream, len(index), index.time_base), (1, 90, Fraction(1, 90000)))
        self.assertEqual((index.key_at(0).pts, index.duration), (93060, Fraction(3003, 1000)))

    def test_t08_bounded_fallback(self):
        with locked(self.paths["long"]) as source:
            with reader.open_video(source, self.before["long"], never) as video:
                key = video.index.key_at(48599)
                for code, hint, count in (("INVALID", "format", 4), ("DENIED", "cancelled", 1),
                                          ("UNAVAILABLE", "tool", 1), ("UNAVAILABLE", "timeout", 1),
                                          ("CONFLICT", "changed", 1)):
                    with self.subTest(code=code, hint=hint):
                        with patch.object(media, "_run", side_effect=media.IngestError(code, hint)) as run:
                            with self.assertRaises(media.IngestError) as caught:
                                video.read(key)
                        self.assertEqual(caught.exception.hint, hint)
                        self.assertEqual(run.call_count, count)
                        commands = [call.args[1] for call in run.call_args_list]
                        if count > 1:
                            self.assertNotIn("-ss", commands[-1])
                            starts = [int(cmd[cmd.index("-ss") + 1][:-2]) for cmd in commands[:-1]]
                            self.assertGreater(starts[0], starts[1])
                            self.assertGreater(starts[1], starts[2])
                        for cmd in commands:
                            self.assertIn(f"trim=start_pts={key.pts}:end_pts={key.pts + 1}", cmd)
                with patch.object(media, "_run", side_effect=media.IngestError("INVALID", "format")) as run:
                    with self.assertRaises(media.IngestError):
                        video.read(video.index.key_at(0))
                    self.assertEqual(run.call_count, 1)
