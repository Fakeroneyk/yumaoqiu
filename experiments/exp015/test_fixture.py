"""Self-test EXP-015 in two new local runs. No input path is accepted."""
from contextlib import ExitStack, contextmanager
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp015 import fixture as f
from rl_clip.preview import open_preview


h = f.h
AREA = ROOT / ".local/exp015"
MANIFEST = "247cd7de11a5004fb7043009f14df342c8d1515cbf9704e36ed3d50595d4fde7"


def config():
    bundle = h.fixture.checked_bundle(h.fixture.current())
    if (bundle.name != "3899847a1add" or h.fixture.digest(bundle / "bundle.json") != MANIFEST
            or h.media._SHA != h.fixture.PINS):
        raise ValueError("test package")
    h.media._BIN = bundle / "core/media"
    return dict(build=bundle.name, manifest=MANIFEST, tools=h.media._SHA.copy(),
                inputs={p.name: h.fixture.digest(p) for p in (Path(f.__file__), Path(__file__))})


def save(path, data):
    with path.open("x", encoding="ascii", newline="\n") as report:
        report.write(json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print(path.parent.name, path.name, h.fixture.digest(path), flush=True)


@contextmanager
def folder():
    h.files.require_local(AREA)
    with ExitStack() as work:
        for p in (*reversed(AREA.parents), AREA):
            if p != Path(AREA.anchor):
                if p == AREA:
                    p.mkdir(exist_ok=True)
                work.enter_context(h.files.pin(p))
        home = Path(tempfile.mkdtemp(dir=AREA))
        work.enter_context(h.files.pin(home))
        save(home / "start.json", config())
        yield home


class FixtureTest(unittest.TestCase):
    def test_bad_folder(self):
        for path in (None, str(AREA), AREA, AREA / "tmp1", AREA / ".." / "tmp12345678",
                     Path(".local/exp015/tmp12345678")):
            with self.subTest(path=type(path).__name__), self.assertRaises(ValueError):
                f.create(path)

    def test_pixels(self):
        sample = bytes(range(251)) * 1060
        result = f._hash_frames(io.BytesIO(sample * 2), [1, 4], len(sample))
        self.assertEqual(result, {i: hashlib.sha256(sample).hexdigest() for i in (1, 4)})
        for broken in (b"", sample, sample * 2 + b"x", sample * 2 + sample[:-1]):
            with self.assertRaises(ValueError):
                f._hash_frames(io.BytesIO(broken), [0, 3], len(sample))

    def test_timing(self):
        for bad in (None, True, 1.0, "1", 2):
            with self.assertRaises(ValueError):
                f._expect({"index": bad}, index=1)

    def test_selection(self):
        with folder() as home, h.files._file(home / "start.json") as nonvideo:
            for bad in (None, [], (1,), [1, 0], [1, 1], [-1], [1, 120], [False], [0.0], ["1,2"]):
                with self.subTest(selection=bad), self.assertRaises(ValueError):
                    f.reference(nonvideo, bad, 1280, 720)
            for dims in ((1280, 720.0), (1280, 2160), (-1280, -720)):
                with self.assertRaises(ValueError):
                    f.reference(nonvideo, [0], *dims)
            for wrong in (home, str(home), io.BytesIO()):
                with self.assertRaises(ValueError):
                    f.reference(wrong, [0], 1280, 720)
            with self.assertRaises(h.media.IngestError):
                f.reference(nonvideo, [0], 1280, 720)
            self.assertFalse(nonvideo.closed)
        with self.assertRaises(ValueError):
            f.reference(nonvideo, [1], 1280, 720)

    def check_frames(self, stream, sha, positions, width, height):
        expected = f.reference(stream, positions, width, height)
        self.assertEqual(list(expected), positions)
        self.assertEqual(len(set(expected.values())), len(positions))
        with h.reader.open_video(stream, sha, h.never) as video:
            for n in reversed(positions):
                picture = video.read(video.index.key_at(n))
                self.assertEqual((picture.width, picture.height), (width, height))
                self.assertEqual(hashlib.sha256(picture.rgb24).hexdigest(), expected[n])
                del picture
            index = video.index
        self.assertEqual(h.digest(stream), sha)
        return index, expected

    def test_4k(self):
        before = config()
        with folder() as home, folder() as other:
            source = f.create(home)
            save(home / "generation.json", source)
            with self.assertRaises(ValueError):
                f.create(home)
            second = f.create(other)
            save(other / "generation.json", second)
            for key in source:
                if key not in ("encode_ns", "probe_ns"):
                    self.assertEqual(source[key], second[key], key)
            self.assertEqual(source["keyframes"], list(range(0, 240, 30)))
            self.assertEqual(source["audio"]["duration_ts"], 192192)
            self.assertEqual(source["video"]["duration_ts"], 240240)
            self.assertTrue(0 < source["bytes"] <= 128 * 1024 * 1024)
            sha = source["sha256"]
            with h.files._file(home / "input.mp4") as stream:
                self.assertFalse(stream.writable())
                index, source_rgb = self.check_frames(stream, sha, [0, 29, 30, 179, 239], 3840, 2160)
                first, last = index.key_at(60), index.key_at(179)
                with open_preview(stream, sha, first, last, home, h.never) as clip:
                    self.assertEqual((clip.audio.skip, clip.audio.count), (48048, 96096))
                    self.assertEqual(len(clip.mapping), 120)
                    _, preview_rgb = self.check_frames(clip.stream, clip.fingerprint, [0, 29, 30, 119],
                                                       1280, 720)
                self.assertTrue(clip.stream.closed)
                self.assertEqual(h.digest(stream), sha)
            self.assertEqual({p.name for p in home.iterdir()}, {"generation.json", "input.mp4", "start.json"})
            self.assertEqual(config(), before)
            save(home / "fixture.json", dict(sha256=sha, second=other.name, source_rgb=source_rgb,
                                             preview_sha=clip.fingerprint, preview_rgb=preview_rgb))


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 1:
        raise ValueError("run the complete test")
    config()
    unittest.main(verbosity=2)
