"""109B3a d01–03, d05 and cancellation on generated MP4s and locked source handles."""
from fractions import Fraction
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / ".local/109b3-media"
REPORT = None
sys.path[:0] = [str(ROOT / "src/core"), str(Path(__file__).resolve().parent)]
from media_cases import make_clips, make_vfr, _encode
import rl_files as files
import rl_ingest as ingest
import rl_media as media
import rl_inspection as inspection
from rl_timeline import index, reader


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(tool, *args):
    result = subprocess.run([tool, "-v", "error", *args], capture_output=True, timeout=30,
                            env={"SystemRoot": os.environ["SystemRoot"]},
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or result.stderr:
        raise RuntimeError("fixture verification failed")
    return result.stdout


def _probe(path):
    # Independent verification by filename, for our generated files only.
    with media._tool("ffprobe.exe", lambda: False) as ffprobe:
        return json.loads(_run(ffprobe, "-show_entries",
                               "stream=codec_name,pix_fmt,time_base,duration_ts,nb_frames:"
                               "stream_disposition=attached_pic:frame=stream_index,pts,duration:"
                               "frame_side_data=rotation",
                               "-of", "json", path))


def _corners(path, width, height):
    with media._tool("ffmpeg.exe", lambda: False) as ffmpeg:
        rgb = _run(ffmpeg, "-nostdin", "-i", path, "-frames:v", "1",
                   "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1")
    if len(rgb) != width * height * 3:
        raise ValueError("image size")
    colors = {(True, False, False): "R", (False, True, False): "G",
              (False, False, True): "B", (True, True, True): "W"}
    result = ""
    for x, y in ((16, 16), (width - 16, 16), (width - 16, height - 16), (16, height - 16)):
        pos = 3 * (y * width + x)
        result += colors[tuple(c > 128 for c in rgb[pos:pos + 3])]
    return result


def _expected(codec="h264", stream=0, rotation="0", frames=12, millis=1200):
    return dict(codec=codec, width=320, height=180, rotation=rotation, frames=frames,
                stream=stream, durationMs=millis)


class Inspection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools = Path(shutil.which("ffmpeg.exe")).resolve().parent
        cls.enterClassContext(patch.object(media, "_BIN", tools))
        BASE.mkdir(parents=True, exist_ok=True)
        cls.folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory(dir=REPORT or BASE)))
        with media._tool("ffmpeg.exe", lambda: False) as ff:
            cls.clips = make_clips(ff, cls.folder)
            for n in (600, 601):
                cls.clips[n] = make_vfr(ff, cls.folder, n)
            for angle in ("180", "270", "45"):
                path = cls.folder / (angle + ".mp4")
                _encode(ff, cls.folder, "-display_rotation", angle,
                        "-i", cls.clips["h264"], "-c", "copy", path)
                cls.clips[angle] = path
            cls.clips["conflict"] = cls.folder / "conflict.mp4"
            _encode(ff, cls.folder, "-i", cls.clips["rot90"], "-c", "copy",
                    "-bsf:v", "h264_metadata=display_orientation=insert:rotate=180",
                    cls.clips["conflict"])
            cls.clips["two"] = cls.folder / "two.mp4"
            _encode(ff, cls.folder, "-i", cls.clips["h264"], "-map", "0:v", "-map", "0:v",
                    "-c", "copy", cls.clips["two"])

        # MP4 cover is stored in udta. Move the whole box before trak, keeping offsets.
        data = cls.clips["hevc"].read_bytes()
        track, cover = data.index(b"trak") - 4, data.index(b"udta") - 4
        end = cover + int.from_bytes(data[cover:cover+4], "big")
        if not track < cover < end <= len(data):
            raise ValueError("box order")
        cls.put("cover-first", data[:track] + data[cover:end] + data[track:cover] + data[end:])
        cls.put("cover-only", data.replace(b"trak", b"free", 1))

        # Replace a single timing entry. Verify the resulting timestamps before use.
        data = cls.clips[600].read_bytes()
        pos = data.rindex(b"stts")
        for offset, key in ((16, "duplicate"), (32, "no-tail")):
            cls.put(key, data[:pos+offset] + bytes(4) + data[pos+offset+4:])
        data = cls.clips["h264"].read_bytes()
        pos = data.index(b"ctts") + 24
        for key, offset in (("reverse", 26000), ("missing", 72000)):
            cls.put(key, data[:pos] + offset.to_bytes(4, "big") + data[pos+4:])
        cls.put("broken", data[:-768])
        cls.put("empty", b"")

    @classmethod
    def put(cls, key, data):
        path = cls.folder / (key + ".mp4")
        with path.open("xb") as output:
            output.write(data)
        cls.clips[key] = path

    def describe(self, key, cancelled=lambda: False, progress=lambda *_: None):
        path = self.clips[key]
        before = _digest(path), path.stat().st_mtime_ns
        try:
            with files._file(path) as source:
                source.seek(1)
                try:
                    return inspection.describe(source, before[0], cancelled, progress)
                finally:
                    self.assertFalse(source.closed)
        finally:
            self.assertEqual(before, (_digest(path), path.stat().st_mtime_ns))
            with ingest._private(path, False, read_only=True):
                pass

    def rejected(self, key, hint="format", **kwargs):
        with self.assertRaises(media.IngestError) as caught:
            self.describe(key, **kwargs)
        self.assertEqual(caught.exception.hint, hint)

    def test_d01_cover_order_and_main10(self):
        for key, main in (("hevc", 0), ("cover-first", 1)):
            with self.subTest(key=key):
                streams = _probe(self.clips[key])["streams"]
                self.assertEqual(len(streams), 2)
                self.assertEqual(streams[main]["pix_fmt"], "yuv420p10le")
                self.assertEqual(streams[1-main]["disposition"]["attached_pic"], 1)
                self.assertEqual(self.describe(key), _expected("hevc", main))

    def test_d02_vfr_nonzero_start_long_audio(self):
        for tail, millis in ((600, 9999), (601, 10000)):
            with self.subTest(tail=tail):
                actual = _probe(self.clips[tail])
                audio, video = actual["streams"]
                self.assertEqual(audio["duration_ts"] * Fraction(audio["time_base"]), 11)
                self.assertEqual(video["time_base"], "1/60000")
                frames = [f for f in actual["frames"] if f["stream_index"] == 1]
                self.assertEqual([f["pts"] for f in frames], [9000, 30000, 608399])
                self.assertEqual(frames[-1]["duration"], tail)
                timelines = []
                original = reader._timeline

                def record(*args):
                    timelines.append(original(*args))
                    return timelines[-1]

                with patch.object(reader, "_timeline", record):
                    self.assertEqual(self.describe(tail), _expected(stream=1, frames=3, millis=millis))
                timeline, = timelines
                self.assertEqual(timeline.duration, Fraction(599399 + tail, 60000))
                self.assertEqual(timeline.seek(timeline.duration)[1].pts, 608399)

    def test_d03_invalid_frame_tables(self):
        samples = _probe(self.clips["no-tail"])["frames"]
        tail = [f for f in samples if f["stream_index"] == 1][-1]
        self.assertEqual(tail["pts"], 608399)
        self.assertNotIn("duration", tail)
        for key in ("duplicate", "reverse", "missing"):
            probe = _probe(self.clips[key])
            pts = [f["pts"] for f in probe["frames"] if f["stream_index"] == len(probe["streams"])-1]
            if key == "duplicate":
                self.assertEqual(pts[:2], [9000, 9000])
            elif key == "reverse":
                self.assertTrue(any(i > j for i, j in zip(pts, pts[1:])))
            else:
                self.assertLess(len(pts), int(probe["streams"][0]["nb_frames"]))
        for key in ("no-tail", "duplicate", "reverse", "missing", "broken", "empty"):
            with self.subTest(key=key):
                self.rejected(key)

    def test_d03_no_unique_video(self):
        for key, flags in (("cover-only", [1]), ("two", [0, 0])):
            with self.subTest(key=key):
                streams = _probe(self.clips[key])["streams"]
                self.assertEqual([s["disposition"]["attached_pic"] for s in streams], flags)
                self.rejected(key)

    def test_d05_corner_order_after_display_rotation(self):
        for key, angle, order in (("h264", "0", "RGBW"), ("rot90", "90", "GBWR"),
                                  ("180", "180", "BWRG"), ("270", "270", "WRGB")):
            with self.subTest(key=key):
                result = self.describe(key)
                self.assertEqual(result, _expected(rotation=angle))
                size = (180, 320) if angle in ("90", "270") else (320, 180)
                self.assertEqual(_corners(self.clips[key], *size), order)

    def test_d05_unsupported_and_conflicting_frame_orientation(self):
        first = _probe(self.clips["conflict"])["frames"][0]
        self.assertEqual({d.get("rotation") for d in first["side_data_list"] if "rotation" in d},
                         {90, -180})
        for key in ("mirror", "45", "conflict"):
            with self.subTest(key=key):
                self.assertEqual(self.describe(key), _expected(rotation="unknown"))

    def test_d06_cancel_hash_probe_and_child(self):
        for phase in ("hash", "probe"):
            steps = []
            self.rejected("h264", "cancelled", cancelled=lambda: any(s[0] == phase for s in steps),
                          progress=lambda *s: steps.append(s))
            size = self.clips["h264"].stat().st_size
            self.assertEqual(steps[-1], ("hash", size, size) if phase == "hash" else ("probe", 0, 0))
        children = []
        spawn = subprocess.Popen

        def launched(*args, **kwargs):
            children.append(spawn(*args, **kwargs))
            return children[-1]

        with patch.object(subprocess, "Popen", launched):
            self.rejected("rot90", "cancelled", cancelled=lambda: len(children) == 2)
        self.assertEqual(len(children), 2)
        self.assertTrue(all(p.returncode is not None for p in children))
        with patch.object(media, "_TIMEOUT", 0):
            self.rejected("h264", "timeout")
        self.assertEqual(self.describe("h264"), _expected())

    def test_handle_and_hash(self):
        path = self.clips["h264"]
        with files._file(path) as src, files._file(self.clips["hevc"], writable=True) as writable:
            for source, digest, hint in ((src, "0"*64, "changed"), (src, False, "denied"),
                                         (writable, _digest(path), "denied"), (path, _digest(path), "denied")):
                with self.assertRaises(media.IngestError) as caught:
                    inspection.describe(source, digest, lambda: False, lambda *_: None)
                self.assertEqual(caught.exception.hint, hint)
        with self.assertRaises(media.IngestError):
            inspection.describe(src, _digest(path), lambda: False, lambda *_: None)

    def test_hash_includes_last_byte_and_precedes_probe(self):
        length = ingest._BLOCK
        data = self.clips["h264"].read_bytes() + length.to_bytes(4, "big") + b"free" + bytes(length - 8)
        self.put("padded", data)
        incorrect = hashlib.sha256(data[:-1] + b"x").hexdigest()
        progress = []
        with files._file(self.clips["padded"]) as src, patch.object(media, "_run") as run:
            with self.assertRaises(media.IngestError) as caught:
                inspection.describe(src, incorrect, lambda: False, lambda *s: progress.append(s))
            self.assertEqual(caught.exception.hint, "changed")
            self.assertEqual(progress, [("hash", length, len(data)), ("hash", len(data), len(data))])
            run.assert_not_called()

    def test_probe_worker_and_late_change(self):
        with patch("threading.Thread.start", side_effect=RuntimeError):
            self.rejected("h264", "tool")
        stamp = ingest._snapshot(self.clips["h264"])
        with patch.object(reader, "_identity", side_effect=[stamp, stamp, ()]):
            self.rejected("h264", "changed")

    def test_probe_bounds_and_safe_integer(self):
        # Controlled tool responses for ranges impractical to encode as a movie.
        meta = dict(index=0, codec_name="h264", width=320, height=180, nb_frames="1",
                    time_base="1/1000", start_pts=0, duration_ts=1)

        def response(_exe, args, _source, parse, _cancelled):
            if "-show_frames" not in args:
                return parse(io.BytesIO(raw))
            line = f"frame|stream_index=0|key_frame=1|pts=0|duration={tail}|width=320|height=180\n"
            return parse(io.BytesIO(line.encode()))

        with patch.object(media, "_run", response):
            tail = 2**53-1
            raw = json.dumps(dict(streams=[meta])).encode()
            self.assertEqual(self.describe("h264"), _expected(frames=1, millis=tail))
            tail += 1
            self.rejected("h264")
            tail = 1
            meta["time_base"] = "1/60000"
            raw = json.dumps(dict(streams=[meta])).encode()
            self.assertEqual(self.describe("h264"), _expected(frames=1, millis=0))
            for raw in (b"", b" " * 65536 + raw, b'{"streams":[]}'):
                self.rejected("h264")


if __name__ == "__main__":
    BASE.mkdir(parents=True, exist_ok=True)
    REPORT = Path(tempfile.mkdtemp(dir=BASE))
    print(REPORT.name, flush=True)
    run = unittest.main(verbosity=2, exit=False).result
    evidence = dict(tests=run.testsRun, errors=len(run.errors), failures=len(run.failures),
                    skips=len(run.skipped), synthetic=True,
                    inputs={Path(p).name: _digest(Path(p)) for p in
                            (__file__, Path(__file__).with_name("media_cases.py"), inspection.__file__,
                             reader.__file__, index.__file__, media.__file__, ingest.__file__,
                             files.__file__)})
    (REPORT / "result.json").write_text(json.dumps(evidence, indent=2), encoding="utf8")
    sys.exit(0 if run.wasSuccessful() and run.testsRun and not run.skipped else 1)
