"""Keep the desktop, sample stack and protocol tests in the same build snapshot."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / s) for s in ("build-support", "tools")]
import assemble
import test_m0
from production_inputs import required_sample

MEDIA = ["rl_capture.py", "rl_sample.py"]
for name in ("rl_timeline", "rl_session", "rl_audio", "rl_clip", "rl_preview"):
    MEDIA.extend(f"{name}/{p.name}" for p in sorted((ROOT / "components" / name).glob("*.py")))


# Independent expectations. A missing component must fail even when the
# build and test inventories are generated from the same reduced source tree.
for package, modules in (
    ("rl_camera", ("__init__", "calibration", "intervals", "plane", "detector", "photometry", "similarity")),
    ("rl_camera_history", ("__init__", "changes", "codec", "impact", "journal", "legacy", "review")),
    ("rl_camera_store", ("__init__", "axis", "detached")),
):
    MEDIA.extend(f"{package}/{name}.py" for name in modules)


REQUIRED = ["components/" + f for f in MEDIA] + [
    "src/desktop/CameraPage.cs", "src/desktop/CameraProtocol.cs", "src/desktop/CameraClient.cs",
    "src/desktop/CameraController.cs", "src/desktop/CameraNotice.cs", "src/desktop/CameraFrameImage.cs",
    "src/core/rl_camera_commands.py", "src/core/rl_camera_jobs.py",
    "src/core/rl_camera_impact_page.py", "src/core/rl_camera_frame.py",
    "src/core/rl_camera_archive.py", "src/core/rl_camera_page.py", "src/core/rl_camera_session.py",
    "src/core/rl_camera_observation.py",
    "src/core/rl_sample_job.py", "src/core/rl_quality.py", "src/desktop/SampleProtocol.cs",
    "src/desktop/SampleRange.cs", "src/desktop/SampleClient.cs",
    "src/desktop/HistoryProtocol.cs", "src/desktop/HistoryController.cs",
    "src/desktop/QualityProtocol.cs", "src/desktop/QualityPending.cs", "src/desktop/QualitySession.cs",
    "src/desktop/QualityReview.cs", "src/desktop/QualityDialog.cs", "src/desktop/QualityStudio.cs",
    "src/desktop/SamplePlayback.cs", "src/desktop/SampleResource.cs", "src/desktop/SampleWeb.cs",
]


class BundleInputs(unittest.TestCase):
    def test_samples_in_build_and_test_inventory(self):
        self.assertIn("rl_timeline/sequential.py", MEDIA)
        actual = assemble.source_snapshot()
        self.assertEqual(actual, test_m0.sources())
        self.assertCountEqual(REQUIRED, [p.relative_to(ROOT).as_posix() for p in required_sample(ROOT)])
        self.assertGreaterEqual(len(MEDIA), 29)
        for rel in REQUIRED:
            with self.subTest(source=rel):
                self.assertIn(rel, actual)
                self.assertEqual(actual[rel], test_m0.sha(ROOT / rel))

    def test_reject_every_altered_component(self):
        area = ROOT / ".local/121"
        area.mkdir(parents=True, exist_ok=True)
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=area)))
        self.enterContext(patch.object(assemble, "ROOT", root))
        self.enterContext(patch.object(assemble, "SRC", root / "src"))
        self.enterContext(patch.object(test_m0, "ROOT", root))
        for file in REQUIRED:
            path = root / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"one")
        before = assemble.source_snapshot()
        self.assertEqual(before, test_m0.sources())
        self.assertEqual(set(before), set(REQUIRED))
        for file in REQUIRED:
            with self.subTest(name=file):
                path = root / file
                path.write_bytes(b"two")
                self.assertNotEqual(before, test_m0.sources())
                self.assertEqual(assemble.source_snapshot(), test_m0.sources())
                other = path.rename(root / "outside")
                try:
                    for inventory in (assemble.source_snapshot, test_m0.sources):
                        with self.subTest(module=inventory.__module__), self.assertRaises(ValueError):
                            inventory()
                finally:
                    other.rename(path).write_bytes(b"one")
                self.assertEqual(before, test_m0.sources())

    def test_reply_shape_is_unambiguous(self):
        from io import BytesIO
        from types import SimpleNamespace
        sys.path.insert(0, str(ROOT / "tests/imports"))
        try:
            from roundtrip import Pipe
        finally:
            sys.path.pop(0)

        def call(data):
            line = data if data.endswith(b"\n") else data + b"\n"
            source = SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(line))
            client = SimpleNamespace(proc=source, archive="a"*32, rev=1)
            return Pipe.call(client, "quality.lookup", {}, tag="b"*32)

        plain = b'{"id":"' + b"b"*32 + b'","ok":true,"rev":2,"result":{"version":2}}'
        self.assertEqual(call(plain)["rev"], 2)
        for data in (plain.replace(b'"ok":', b'"ok":false,"ok":'),
                     plain.replace(b'"version":', b'"version":5,"version":'),
                     plain.replace(b'"rev":2', b'"rev":2.0'),
                     plain.replace(b'"rev":2', b'"rev":NaN'),
                     (plain.decode()+"\n").encode("utf-16be"),
                     (plain.decode()+"\n").encode("utf-32be"), b"\xef\xbb\xbf" + plain):
            with self.subTest(raw=data), self.assertRaises(ValueError):
                call(data)

    def test_test_dependencies(self):
        scripts = test_m0.scripts()
        paths = [ROOT / "tests/sample/fixtures.py", ROOT / "tests/inspection/media_cases.py",
                 ROOT / "tests/imports/roundtrip.py"]
        paths.extend(f for f in (ROOT / "tests/catalog").rglob("*") if f.suffix in (".py", ".cs", ".cjs"))
        paths.extend(p for p in Path(__file__).parent.glob("*") if p.suffix in (".py", ".cs"))
        paths.extend(f for f in (ROOT / "tests/sample_window").rglob("*") if f.suffix in (".py", ".cs", ".cjs"))
        for path in paths:
            rel = path.relative_to(ROOT).as_posix()
            with self.subTest(test=rel):
                self.assertEqual(scripts.get(rel), test_m0.sha(path))


if __name__ == "__main__":
    unittest.main(verbosity=2)
