"""109B3b d08.6. Real transfers and verified sample reads from a second archive handle."""
from contextlib import chdir, closing
from fractions import Fraction as F
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("src/core", "components", "tests/inspection", "tests/sample")]
from fixtures import probe
from media_cases import make_clips, make_vfr, _encode
from rl_archive import Archive
from rl_capture import BLOCK, open_sample
import rl_ingest as ingest
from rl_library import digest, LibraryError
import rl_media as media


def never():
    return False


def snapshot(work):
    return {p.relative_to(work): digest(p.read_bytes()) for p in work.rglob("*")
            if p.is_file() and p != work / "archive/writer.lock"}


class ArchiveSample(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(media, "_BIN", Path(shutil.which("ffmpeg.exe")).resolve().parent))
        self.ff = self.enterContext(media._tool("ffmpeg.exe", never))
        self.probe = self.enterContext(media._tool("ffprobe.exe", never))
        area = ROOT / ".local/109b3b-live"
        area.mkdir(parents=True, exist_ok=True)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=area)))
        self.work, self.files = tmp / "档案", tmp / "合成输入"
        self.work.mkdir()
        self.files.mkdir()
        self.enterContext(chdir(self.work))
        self.db = self.enterContext(closing(Archive()))
        self.archive = self.db.status()[1]["archive"]

    def transfer(self, path, mode):
        fp, op = digest(path.read_bytes()), uuid4().hex

        def publish(item):
            self.assertEqual(item["fingerprint"], fp)
            self.assertEqual(item["mode"], mode)
            return self.db.library_commit(self.archive, 0, op, digest(op.encode()), item, never)

        ingest.ingest(ingest.prepare(str(path)), mode, never, lambda *_: None, publish)
        self.assertEqual(self.db.status()[0], 1)
        self.fp = fp
        self.reader = self.enterContext(closing(Archive()))
        rev, info = self.reader.status()
        self.assertEqual(rev, 1)
        self.assertTrue(info["readOnly"])
        self.before = snapshot(self.work)

    def sample(self, pos=F(), rev=1, cancel=never):
        return open_sample(self.reader, self.archive, rev, self.fp, pos, cancel)

    def verify(self, clip, start, duration, pts, stream=0, audio=False):
        info = clip.info
        self.assertEqual((info.start, info.duration, info.stop, info.frames),
                         (start, duration, start + duration, len(pts)))
        blocks = [clip.read(offset, min(BLOCK, info.size - offset)) for offset in range(0, info.size, BLOCK)]
        data = b"".join(blocks)
        self.assertEqual(len(data), info.size)
        self.assertEqual(clip.read(info.size - 11, 11), data[-11:])
        self.assertEqual(clip.read(0, 16), data[:16])
        if len(blocks) > 1:
            self.assertEqual(clip.read(BLOCK - 1, 2), data[BLOCK - 1:BLOCK + 1])
        with tempfile.TemporaryFile(dir=self.files) as out:
            out.write(data)
            out.flush()
            raw = probe(self.probe, out)
        movie, *tracks = raw["streams"]
        self.assertEqual((movie["time_base"], movie["codec_name"], movie["start_pts"], movie["duration_ts"],
                          movie["disposition"]["attached_pic"], movie["pix_fmt"], movie["index"]),
                         ("1/120000", "h264", 0, duration * 120000, 0, "yuv420p", 0))
        self.assertEqual(len(tracks), int(audio))
        if audio:
            self.assertEqual((tracks[0]["codec_name"], tracks[0]["duration_ts"], tracks[0]["time_base"]),
                             ("aac", 480000, "1/48000"))
        frames = [row for row in raw["frames"] if row["stream_index"] == 0]
        times = [(p - pts[0]) * 2 for p in pts] + [duration * 120000]
        self.assertEqual([(f["pts"], f["duration"]) for f in frames],
                         [(a, b - a) for a, b in zip(times, times[1:])])
        for i in (0, len(pts) // 2, len(pts) - 1, -1):
            key = clip.frame_at(F(times[i], 120000))
            self.assertEqual((key.fingerprint, key.stream, key.time_base, key.pts),
                             (self.fp, stream, F(1, 60000), pts[i]))
        print(json.dumps(dict(source=self.fp, output=digest(data), size=info.size, blocks=len(blocks),
                              start=str(start), seconds=str(duration), frames=len(pts), audio=audio)))
        return digest(data)

    def test_replacement_then_writer_revision(self):
        path = make_vfr(self.ff, self.files, 602)
        self.transfer(path, "reference")
        raw = path.read_bytes()
        path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        with self.assertRaises(media.IngestError) as caught, self.sample():
            self.fail("same length replacement")
        self.assertEqual((caught.exception.code, caught.exception.hint), ("CONFLICT", "changed"))
        path.write_bytes(raw)
        self.assertEqual(snapshot(self.work), self.before)
        with self.sample() as old:
            first = self.verify(old, F(), F(10), [9000, 30000, 608399], stream=1, audio=True)
            with self.assertRaises(OSError):
                path.rename(self.files / "other.mp4")
            self.db.library_annotate(self.archive, 1, uuid4().hex, dict(
                fingerprint=self.fp, version=0, labels=dict(session="周末", opponent="对手", goal="步法练习")))
            with self.assertRaises(LibraryError) as stale:
                old.read(0, 1)
            self.assertEqual(stale.exception.code, "STALE")
            self.assertFalse(list(self.work.glob("clip-*.mp4")))
        expected = snapshot(self.work)
        with self.sample(rev=2) as new:
            self.assertEqual(first, self.verify(new, F(), F(10), [9000, 30000, 608399], 1, True))
        self.reader.close()
        self.db.close()
        with closing(Archive()) as reopened:
            self.assertEqual(reopened.status()[0], 2)
            self.assertEqual(reopened._current(self.archive)[1].labels.current(self.fp)[:2],
                             (2, dict(session="周末", opponent="对手", goal="步法练习")))
        self.assertEqual(snapshot(self.work), expected)
        self.assertEqual(path.read_bytes(), raw)

    def test_managed_cover_cancel_and_retry(self):
        path = make_clips(self.ff, self.files)["hevc"]
        self.transfer(path, "managed")
        moved = path.rename(self.files / "other.mp4")
        abort = False
        with self.sample(cancel=lambda: abort) as old:
            self.assertEqual(old.info.frames, 12)
            abort = True
            with self.assertRaises(LibraryError) as stopped:
                old.read(0, 1)
            self.assertEqual(stopped.exception.hint, "cancelled")
            abort = False
            with self.assertRaises(LibraryError):
                old.read(0, 1)
        self.assertEqual(snapshot(self.work), self.before)
        with self.sample() as clip:
            self.verify(clip, F(), F(6, 5), list(range(0, 72000, 6000)))
        self.assertEqual(digest(moved.read_bytes()), self.fp)
        self.assertEqual(snapshot(self.work), self.before)

    def test_moving_video_random_access(self):
        path = self.files / "动态画面.mp4"
        _encode(self.ff, self.files, "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=12",
                "-c:v", "libx264", "-threads", "2", "-bf", "0", "-video_track_timescale", "60000", path)
        self.transfer(path, "reference")
        with self.sample(F(101, 100)) as current:
            self.assertGreater(current.info.size, BLOCK)
            self.verify(current, F(1), F(10), list(range(60000, 660000, 2000)))
        with self.assertRaises(LibraryError):
            current.read(0, 1)
        moved = path.rename(self.files / "moved.mp4")
        self.assertEqual(digest(moved.read_bytes()), self.fp)
        self.assertEqual(snapshot(self.work), self.before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
