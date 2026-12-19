"""TEST-017C c01 and c02. Use a new directory, including for every fault."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check
import long_fixture as fixture
import rl_files as files
import rl_media as media


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bundle = check.checked_bundle(check.current())
        media._BIN = bundle / "core/media"
        with fixture._storage():
            cls.folder = Path(tempfile.mkdtemp(dir=fixture.BASE, prefix="fixture-tests-"))
        print(bundle.name, cls.folder.name, flush=True)

    def setUp(self):
        self.base = self.folder / self._testMethodName
        self.enterContext(patch.object(fixture, "BASE", self.base))

    def test_generate_and_reuse(self):
        path = fixture.ensure()
        self.assertEqual(path.parent, self.base)
        print("generated", path.name, flush=True)
        video = path / "synthetic-101.mp4"
        report = path / "verified.json"
        self.assertEqual(check.digest(report),
                         "692c8b598376ac034ab27454927c734973a3c690076e95f0d975f2c837c85237")
        self.assertEqual(check.digest(video),
                         "a658155bb8667ee4f4ffec20e0d86c882e692adfea4cf4613751e80bf44f9496")
        self.assertEqual(video.stat().st_size, 40891049)
        marks = json.loads(report.read_bytes())["around"]
        self.assertEqual(len(marks), 5)
        for point, pair in marks.items():
            tick = (int(point) * 60000 // 1001) * 1001
            self.assertEqual(pair, [tick, tick + 1001])
        before = [p.stat().st_mtime_ns for p in (report, video)]
        with patch.object(fixture, "_generate", side_effect=AssertionError("unexpected encode")):
            self.assertEqual(fixture.ensure(), path)
        self.assertEqual(before, [p.stat().st_mtime_ns for p in (report, video)])

    def test_wrong_manifest_never_drives_read(self):
        bad = self.base / "TEST-900-zzzzzzzz"
        bad.mkdir(parents=True)
        report = bad / "verified.json"
        data = b'{"file":"../untrusted.mp4"}'
        report.write_bytes(data)
        with patch.object(fixture, "_verify_video") as verify, self.assertRaises(ValueError):
            fixture.ensure()
        verify.assert_not_called()
        self.assertEqual(report.read_bytes(), data)
        self.assertEqual(list(bad.iterdir()), [report])

    def test_damaged_file_and_untrusted_link(self):
        bad = self.base / "TEST-900-zzzzzzzz"
        bad.mkdir(parents=True)
        report = bad / "verified.json"
        report.write_bytes(fixture._manifest(valid_probe()))
        video = bad / "synthetic-101.mp4"
        with video.open("xb") as f:
            f.seek(40891048)
            f.write(b"x")
        before = check.digest(video)
        with self.assertRaises(ValueError):
            fixture.ensure()
        self.assertEqual(check.digest(video), before)
        with patch.object(files, "_file", side_effect=files.UnsafePath), self.assertRaises(files.UnsafePath):
            fixture.ensure()
        self.assertEqual(check.digest(video), before)

    def test_tool_mismatch(self):
        with patch.dict(media._SHA, {"ffmpeg.exe": "0" * 64}):
            with self.assertRaises(media.IngestError) as caught:
                fixture.ensure()
        self.assertEqual(caught.exception.hint, "tool")
        self.assertEqual(list(self.base.rglob("verified.json")), [])

    def test_frame_report_faults(self):
        probe = valid_probe()
        digest = hashlib.sha256(fixture._manifest(probe)).hexdigest()
        self.assertEqual(digest, fixture.MANIFEST_SHA)
        frames = probe["frames"]
        for points in (frames[:-1], frames + [frames[-1]], None):
            with self.assertRaises(ValueError):
                fixture._manifest(dict(probe, frames=points))
        for pts in (0, -1, 1001.0, "1001", None, 3003):
            with self.subTest(pts=pts), patch.dict(frames[1], pts=pts), self.assertRaises(ValueError):
                fixture._manifest(probe)
        stream = probe["streams"][0]
        for key, value in (("time_base", "1/30000"), ("width", 191), ("height", 107),
                           ("start_pts", False), ("duration_ts", 48648601), ("nb_read_frames", "48599")):
            with self.subTest(key=key), patch.dict(stream, {key: value}), self.assertRaises(ValueError):
                fixture._manifest(probe)
        with self.assertRaises(ValueError):
            fixture._manifest(dict(probe, streams=[stream, stream]))


def valid_probe():
    return dict(program_version={"version": "2026-04-30-git-cc3ca17127-full_build-www.gyan.dev"},
                streams=[dict(codec_name="h264", width=192, height=108, time_base="1/60000",
                              start_pts=0, duration_ts=48648600, nb_read_frames="48600")],
                frames=[{"pts": i * 1001} for i in range(48600)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
