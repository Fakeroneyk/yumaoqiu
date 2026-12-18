"""TEST-109A source and decoder tests. Work only on new synthetic copies."""
import contextlib
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/core"))
import rl_files as files
import rl_ingest as imp
import rl_media as media

FIXTURE_SHA = "614cf24f83f9a0384efb3bbe0f9663f3b82b054ae9ee11987050581ed1e8eaec"
PINS = {
    "ffmpeg.exe": "0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c",
    "ffprobe.exe": "758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb",
}
LINKS = "--links" in sys.argv
if LINKS:
    sys.argv.remove("--links")
BASE = ROOT / ".local/109a-ingest"
BASE.mkdir(parents=True, exist_ok=True)
RUN = Path(tempfile.mkdtemp(dir=BASE))
print(RUN.relative_to(ROOT), flush=True)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fixtures():
    for report in sorted((ROOT / ".local/media-tests").glob("EXP-011-*/verified.json")):
        if sha(report) == FIXTURE_SHA:
            rows = json.loads(report.read_bytes())["cases"]
            base = report.parent
            paths = {key: base / info["path"] for key, info in rows.items()}
            assert all(sha(file) == rows[key]["sha256"] for key, file in paths.items())
            paths["late"] = base / "by_handle/end.mp4"
            return paths
    raise RuntimeError("Reproduce EXP-011 before testing")


def never():
    return False


def quiet(*args):
    pass


class Transfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = fixtures()
        cls.tools = Path(shutil.which("ffprobe.exe")).parent
        assert all(sha(cls.tools / n) == h for n, h in PINS.items())

    def setUp(self):
        base = RUN / self._testMethodName
        self.work = base / "work"
        self.work.mkdir(parents=True)
        self.origin = base / "来源"
        self.origin.mkdir()
        self.source = self.copy("a", "本机 录像.mp4")
        self.changes = contextlib.ExitStack()
        self.addCleanup(self.changes.close)
        self.changes.enter_context(contextlib.chdir(self.work))
        self.changes.enter_context(patch.object(media, "_BIN", self.tools))

    def copy(self, tag, name):
        p = self.origin / name
        shutil.copyfile(self.files[tag], p)
        return p

    def fast(self):
        self.waits = []
        self.changes.enter_context(patch.object(imp, "_wait", lambda s, c: self.waits.append(s)))
        self.changes.enter_context(patch.object(media, "check", return_value=None))

    def transfer(self, mode="managed", publish=lambda item: item, **kwargs):
        selected = kwargs.pop("selected", None) or imp.prepare(str(self.source))
        return imp.ingest(selected, mode, kwargs.pop("cancelled", never),
                          kwargs.pop("progress", quiet), publish)

    @contextlib.contextmanager
    def rejected(self, hint):
        with self.assertRaises(imp.IngestError) as raised:
            yield
        exc = raised.exception
        self.assertEqual(exc.hint, hint)
        self.assertNotIn(str(RUN), str(exc))
        self.assertNotIn(self.source.name, str(exc))

    def test_managed_real_wait_and_lock(self):
        initial = sha(self.source)
        info = imp.prepare(str(self.source))
        self.assertEqual((info.name, info.size), (self.source.name, self.source.stat().st_size))
        self.assertGreater(info.free, info.size)
        visits = []
        calls = []

        def publish(item):
            calls.append(item)
            self.assertEqual(set(item), {"name", "size", "mode", "fingerprint", "source", "staged"})
            self.assertEqual(item["fingerprint"], initial)
            dest = Path(item["staged"])
            self.assertTrue(dest.is_relative_to(self.work / "staging"))
            self.assertEqual(sha(dest), initial)
            with self.assertRaises(PermissionError):
                with self.source.open("rb+"):
                    self.fail("source unlocked before publication")
            with self.assertRaises(PermissionError):
                self.source.rename(self.origin / "changed.mp4")
            dest.rename(self.work / "adopted.mp4")
            return "published"

        before = time.monotonic()
        value = self.transfer(selected=info, publish=publish, progress=lambda *args: visits.append(args))
        self.assertGreaterEqual(time.monotonic() - before, 6)
        self.assertEqual(value, "published")
        self.assertEqual(len(calls), 1)
        self.assertEqual(sha(self.source), initial)
        self.assertEqual(sha(self.work / "adopted.mp4"), initial)
        self.assertIn(("probe", 0, 0), visits)
        self.assertIn(("copy", info.size, info.size), visits)
        self.assertIn(("verify", info.size, info.size), visits)
        for phase, done, total in visits:
            self.assertIn(phase, {"waiting", "copy", "probe", "verify", "hash", "commit"})
            self.assertTrue(0 <= done <= total <= 2**53 - 1)

    def test_not_a_native_file(self):
        internal = self.work / "archive" / "video.mp4"
        internal.parent.mkdir()
        internal.write_bytes(b"unchanged")
        bad = [r"\\invalid\share\demo.mp4", r"\\?\C:\demo.mp4", r"\rooted.mp4",
               "relative.mp4", "C:relative.mp4", "https://invalid/a.mp4",
               str(self.source) + ":other.mp4", str(self.source) + "\0.mp4",
               str(self.origin / "NUL.mp4"), str(self.origin / "COM¹.mp4"),
               str(self.origin / "\x7f.mp4"), str(self.origin / "a\u202e.mp4"),
               str(self.origin / "a\u061c.mp4"), str(self.origin / "a\u200e.mp4"),
               str(self.origin / "a\u200f.mp4"),
               str(self.origin / "a\u2066.mp4"),
               str(self.origin / "folder. " / "x.mp4"), str(internal),
               str(self.origin / ".." / "work" / "archive" / "video.mp4")]
        for path in bad:
            with self.subTest(path=bad.index(path)), self.rejected("denied"):
                imp.prepare(path)
        self.assertEqual(internal.read_bytes(), b"unchanged")
        with self.rejected("missing"):
            imp.prepare(str(self.origin / "missing.mov"))
        with self.rejected("format"):
            imp.prepare(str(self.copy("a", "not-video.tmp")))

    def test_attributes_and_changes(self):
        self.fast()
        self.source.chmod(stat.S_IREAD)
        try:
            self.assertIsNone(self.transfer("reference")["staged"])
        finally:
            self.source.chmod(stat.S_IWRITE)
        self.assertFalse((self.work / "staging").exists())
        chosen = imp.prepare(str(self.source))
        old = self.source.stat()
        self.source.write_bytes(self.files["b"].read_bytes())
        os.utime(self.source, ns=(old.st_atime_ns, old.st_mtime_ns))
        with self.rejected("changed"):
            self.transfer(selected=chosen)
        selected = imp.prepare(str(self.source))
        self.source.rename(self.origin / "saved.mp4")
        shutil.copyfile(self.files["a"], self.source)
        os.utime(self.source, ns=(old.st_atime_ns, old.st_mtime_ns))
        with self.rejected("changed"):
            self.transfer(selected=selected)
        self.assertTrue(ctypes.windll.kernel32.SetFileAttributesW(str(self.source), 2))
        with self.rejected("denied"):
            imp.prepare(str(self.source))

    def test_change_during_stability(self):
        self.fast()
        with patch.object(imp, "_wait", lambda seconds, stop: self.source.write_bytes(b"new")):
            with self.rejected("changed"):
                self.transfer()
        self.assertFalse((self.work / "staging").exists())

    def test_writer_over_six_seconds(self):
        cancel = threading.Event()
        delayed = []

        def note(phase, done, total):
            if phase == "retry":
                delayed.append(True)
                cancel.set()

        start = time.monotonic()
        with self.source.open("ab"), self.rejected("cancelled"):
            self.transfer(cancelled=cancel.is_set, progress=note)
        self.assertEqual(delayed, [True])
        self.assertGreaterEqual(time.monotonic() - start, 6)
        self.assertFalse((self.work / "staging").exists())

    def test_writer_busy_then_retry(self):
        self.fast()
        with self.source.open("ab"):
            with self.rejected("busy"):
                self.transfer()
        self.assertEqual(self.waits, [3, 3, 3, 6, 12])
        self.assertEqual(self.transfer("reference")["fingerprint"], sha(self.source))

    def test_limits_and_faults(self):
        self.fast()
        with patch.object(imp, "_available", return_value=0):
            with self.rejected("space"):
                self.transfer()
        calls = []
        for mode, phase in [("managed", p) for p in ("waiting", "probe", "copy", "verify", "commit")] + [
                ("reference", "hash")]:
            seen = []
            with self.subTest(phase=phase), self.rejected("cancelled"):
                self.transfer(mode, publish=calls.append, progress=lambda p, *_: seen.append(p),
                              cancelled=lambda: phase in seen)
        self.assertEqual(calls, [])
        with self.assertRaisesRegex(OSError, "publication failed"):
            self.transfer(publish=lambda item: (_ for _ in ()).throw(OSError("publication failed")))

    def test_interrupted_and_resumed(self):
        self.fast()
        self.changes.enter_context(patch.object(imp, "_BLOCK", 16384))
        marker = []

        def mark(phase, done, total):
            if phase == "copy" and done:
                marker.append(done)

        with self.rejected("cancelled"):
            self.transfer(progress=mark, cancelled=lambda: bool(marker))
        partial, = (self.work / "staging").rglob("*.part")
        before = partial.stat()
        self.assertTrue(0 < before.st_size < self.source.stat().st_size)
        report = []

        def accept(item):
            self.assertEqual(Path(item["staged"]).stat().st_ino, before.st_ino)
            self.assertEqual(sha(partial), sha(self.source))
            report.append(item["fingerprint"])

        self.transfer(publish=accept)
        self.assertEqual(report, [sha(self.source)])
        self.assertFalse(partial.exists())

    def test_corrupted_prefix_isolated(self):
        self.fast()
        self.changes.enter_context(patch.object(imp, "_BLOCK", 16384))
        marker = []
        with self.rejected("cancelled"):
            self.transfer(progress=lambda p, n, _: marker.append(p) if n else None,
                          cancelled=lambda: "copy" in marker)
        partial, = (self.work / "staging").rglob("*.part")
        with partial.open("r+b") as f:
            f.write(b"corrupt")
        old = sha(partial)
        with self.rejected("partial"):
            self.transfer()
        self.assertEqual(sha(partial), old)
        self.assertEqual(self.transfer()["fingerprint"], sha(self.source))
        self.assertEqual(sha(partial), old)

    def test_killed_copy(self):
        run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", Path(__file__).with_name("interrupt.py")],
                             cwd=self.work, capture_output=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual((run.returncode, run.stderr), (73, b""))
        self.fast()
        self.changes.enter_context(patch.object(imp, "_BLOCK", 16384))
        part, = (self.work / "staging").rglob("*.part")
        self.assertEqual(part.stat().st_size, 16384)
        self.assertEqual(self.transfer()["staged"], str(part))

    def test_short_write_recovery_and_disk_full(self):
        self.fast()
        self.changes.enter_context(patch.object(imp, "_BLOCK", 16384))
        original = imp._write

        def short_write(stream, data):
            if len(data) > 2000:
                original(stream, data[:1027])
                raise OSError(28, "full")
            original(stream, data)

        with patch.object(imp, "_write", short_write), self.rejected("space"):
            self.transfer()
        part, = (self.work / "staging").rglob("*.part")
        self.assertEqual(part.stat().st_size, 1027)
        self.assertEqual(self.transfer()["fingerprint"], sha(self.source))
        self.assertFalse(part.exists())

    def test_late_tamper(self):
        self.fast()
        reached = []

        def damage(phase, *_):
            if phase == "commit":
                part, = (self.work / "staging").rglob("*.part")
                stamp = part.stat()
                with part.open("r+b") as stream:
                    stream.write(b"modified")
                os.utime(part, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

        with self.rejected("partial"):
            self.transfer(progress=damage, publish=reached.append)
        self.assertEqual(reached, [])

    def test_preserve_replaced_proof(self):
        self.fast()

        def publish(item):
            marker = Path(item["staged"]).with_suffix(".blocks")
            marker.write_bytes(b"not our proof")
            return marker

        proof = self.transfer(publish=publish)
        self.assertEqual(proof.read_bytes(), b"not our proof")

    def test_media_retry(self):
        self.fast()
        media.check.side_effect = [imp.IngestError("INVALID", "format")] * 3 + [None]
        self.assertEqual(self.transfer("reference")["fingerprint"], sha(self.source))
        self.assertEqual(self.waits, [3, 3, 3, 6, 12])

    def test_recheck_space_on_each_block(self):
        self.fast()
        self.changes.enter_context(patch.object(imp, "_BLOCK", 16384))
        selected = imp.prepare(str(self.source))
        with patch.object(imp, "_available", side_effect=[10**9, 10**9, 0]), self.rejected("space"):
            self.transfer(selected=selected)
        partial, = (self.work / "staging").rglob("*.part")
        self.assertEqual(partial.stat().st_size, 16384)
        self.assertEqual(self.transfer()["fingerprint"], sha(self.source))

    def test_source_change_or_bad_proof(self):
        self.fast()
        self.changes.enter_context(patch.object(imp, "_BLOCK", 16384))
        for mutation in ("source", "proof"):
            marks = []
            with self.rejected("cancelled"):
                self.transfer(progress=lambda p, n, _: marks.append(p) if n else None,
                              cancelled=lambda: "copy" in marks)
            active, = [p for p in (self.work / "staging").rglob("*.part")
                       if not p.with_suffix(".part.invalid").exists()]
            if mutation == "source":
                self.source.write_bytes(self.files["b"].read_bytes())
            else:
                proof = active.with_suffix(".blocks")
                proof.write_bytes(proof.read_bytes()[:-1] + b"xx")
            snapshot = sha(active)
            with self.rejected("partial"):
                self.transfer()
            self.assertEqual(sha(active), snapshot)

    def test_invalid_decoder_output(self):
        from io import BytesIO
        meta = dict(time_base="1/60000", start_pts=0, nb_frames="2", codec_name="h264", index=0)
        for raw in (b"", b"1/60000 0 1\n", b"1/60000 0 2\n1/60000 0 3\n",
                    b"1/60000 3 1\n1/60000 4 2\n", b"1/60000 0 1\n1/30000 1 2\n",
                    b"1/60000 0 1\n1/60000 2 0\n", b"0" * 200):
            with self.subTest(row=len(raw)), self.rejected("format"):
                media._frames(BytesIO(raw), meta)

    def test_real_media(self):
        for tag in ("a", "hevc", "vfr", "late"):
            path = self.copy(tag, tag + ".mp4")
            with self.subTest(tag=tag), files._file(path) as source:
                summary = media.check(source, never)
                self.assertEqual(summary["frames"], 105 if tag == "vfr" else 180)
                self.assertEqual(summary["first"], 120120 if tag == "vfr" else 0)
                self.assertEqual(summary["codec"], "hevc" if tag == "hevc" else "h264")
        for tag, data in (("broken", self.files["tail"].read_bytes()), ("empty", b""), ("bad", b"fake")):
            path = self.origin / (tag + ".mp4")
            path.write_bytes(data)
            with self.subTest(tag=tag), files._file(path) as source, self.rejected("format"):
                media.check(source, never)

    def test_real_negative_streams(self):
        audio = ["-f", "lavfi", "-i", "anullsrc=duration=0.4"]
        cover = [*audio, "-f", "lavfi", "-i", "color=s=96x96:r=1:d=1", "-c:a", "aac",
                 "-c:v", "mjpeg", "-disposition:v", "attached_pic"]
        for name, opts in [("audio", [*audio, "-c:a", "aac"]), ("cover", cover),
                           ("multiple", ["-i", self.source.name, "-map", "0:V", "-map", "0:V", "-c", "copy"])]:
            path = self.origin / (name + ".mp4")
            result = subprocess.run([self.tools / "ffmpeg.exe", "-nostdin", "-n", "-v", "error", *opts, path.name],
                                    cwd=self.origin, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0)
            with self.subTest(name=name), files._file(path) as source, self.rejected("format"):
                media.check(source, never)

    def test_actual_process_cancel_timeout(self):
        spawned = []
        popen = subprocess.Popen

        def retain(args, **opts):
            self.assertNotIn(str(self.source), str(args))
            proc = popen(args, **opts)
            spawned.append(proc)
            return proc

        with patch.object(subprocess, "Popen", retain):
            with files._file(self.source) as f, self.rejected("cancelled"):
                media.check(f, lambda: bool(spawned))
            self.assertIsNotNone(spawned[0].poll())
            with patch.object(media, "_TIMEOUT", 0):
                with files._file(self.source) as f, self.rejected("timeout"):
                    media.check(f, never)
            self.assertEqual(len(spawned), 2)
            self.assertIsNotNone(spawned[-1].poll())
        with patch.object(media, "_BIN", self.work):
            (self.work / "ffprobe.exe").write_bytes(b"not a pinned tool")
            with files._file(self.source) as f, self.rejected("tool"):
                media.check(f, never)

    @unittest.skipUnless(LINKS, "requires local link creation permission")
    def test_links(self):
        other = self.origin / "alias.mp4"
        os.link(self.source, other)
        for path in (other, self.source):
            with self.rejected("denied"):
                imp.prepare(str(path))
        sub = self.work.parent / "external"
        sub.mkdir()
        file = sub / "ok.mp4"
        shutil.copyfile(self.files["a"], file)
        junction = self.origin / "link"
        run = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                              "New-Item -ItemType Junction -Path link -Target ../external -ErrorAction Stop"],
                             cwd=self.origin, capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(run.returncode, 0)
        with self.rejected("denied"):
            imp.prepare(str(junction / "ok.mp4"))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    sources = [Path(__file__), Path(__file__).with_name("interrupt.py"), Path(imp.__file__),
               Path(media.__file__), Path(files.__file__), ROOT / "src/core/rl_wire.py"]
    inputs = {p.name: sha(p) for p in sources}
    suite = unittest.main(verbosity=2, exit=False).result
    unchanged = inputs == {p.name: sha(p) for p in sources}
    result = {"sources": inputs, "fixture_sha256": FIXTURE_SHA, "tools": PINS,
              "tests": suite.testsRun, "skips": len(suite.skipped), "links": LINKS,
              "failed": [case.id() for case, _ in suite.failures + suite.errors],
              "passed": suite.wasSuccessful() and unchanged}
    record = RUN / "result.json"
    record.write_text(json.dumps(result, indent=2) + "\n", encoding="ascii", newline="\n")
    print(sha(record))
    raise SystemExit(0 if result["passed"] else 1)
