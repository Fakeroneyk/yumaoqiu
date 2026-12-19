"""TEST-017H h05/h06. Run in a dedicated process against EXP-011 synthetic data."""
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes as w
import hashlib
from io import BytesIO
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/timeline"), str(ROOT / "tests/clip")]
import check as fixture
from experiments.exp012 import run as handles
import rl_files as files
import rl_ingest as ingest
import rl_media as media
from rl_clip import writer


_AREA = ROOT / ".local/017h-writer"
_WRITE = files._bind("WriteFile", w.BOOL, w.HANDLE, w.LPCVOID, w.DWORD, w.LPDWORD, w.LPVOID)
_EVIDENCE = {}


def _args(mode="fd"):
    args = handles.arguments(17017, 137137, mode)
    args[-5:-5] = ["-fs", "67108864"]
    return args


class TestWriter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = cls.enterClassContext(ExitStack())
        base, rows = handles.fixtures(stack)
        data = rows["a"]
        cls.source = stack.enter_context(handles.locked(base / data["path"]))
        cls.before = handles.digest(cls.source)
        if cls.before != data["sha256"]:
            raise ValueError("synthetic source changed")
        cls.expected = handles.expected_log(data["pts"][17:137])
        _EVIDENCE.update(source=cls.before, manifest=handles.MANIFEST, frames=120,
                         args=_args(), interrupt_args=_args("interrupt"))

    @classmethod
    def tearDownClass(cls):
        _EVIDENCE["after"] = handles.digest(cls.source)
        if _EVIDENCE["after"] != cls.before:
            raise ValueError("source changed")

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir=self.output))
        self.addCleanup(self.folder.rmdir)
        self.children = []
        launch = subprocess.Popen

        def start(*args, **options):
            child = launch(*args, **options)
            self.children.append((child, options))
            return child

        self.enterContext(patch.object(subprocess, "Popen", start))

    def settled(self):
        for child, options in self.children:
            self.assertIsNotNone(child.returncode)
            self.assertTrue(child.stderr.closed)
            self.assertTrue(options["stdout"].closed)
        self.assertFalse(any(t.name.startswith("rl-clip-stats") for t in threading.enumerate()))
        self.assertFalse(self.source.closed)
        self.assertEqual(list(self.folder.iterdir()), [])

    def tearDown(self):
        self.settled()

    def encode(self, *, args=None, frames=120, cancelled=handles.never, scratch=None):
        return writer.encode(self.source, self.folder if scratch is None else scratch,
                             _args() if args is None else args, frames, cancelled)

    def rejected(self, code="INVALID", hint="format", **params):
        with self.assertRaises(media.IngestError) as caught:
            with self.encode(**params):
                self.fail("partial file exposed")
        self.assertEqual(caught.exception.args, (code, hint))

    def inaccessible(self, path, access, directory=False):
        flags = files._OPEN_REPARSE_POINT | (files._BACKUP_SEMANTICS if directory else 0)
        handle = files._open(str(files.native(path)), access, 7, None, files._OPEN_EXISTING, flags, None)
        if handle != files._INVALID:
            files._close(handle)
            self.fail("unexpected external access")
        self.assertIn(ctypes.get_last_error(), (5, 32))

    def test_h05_real_readonly_handoff_and_revocation(self):
        with self.encode() as (stream, stats):
            self.assertEqual(stats, self.expected)
            self.assertEqual(stream.tell(), 0)
            self.assertTrue(stream.readable() and stream.seekable())
            self.assertFalse(stream.writable() or os.get_inheritable(stream.fileno()))
            child, options = self.children[0]
            self.assertTrue(options["stdout"].closed)
            self.assertIs(options["stdin"], self.source)
            self.assertEqual(options["cwd"], media._BIN)
            self.assertEqual(options["env"], {"SystemRoot": os.environ["SystemRoot"]})
            self.assertTrue(options["close_fds"])
            self.assertEqual(options["creationflags"], subprocess.CREATE_NO_WINDOW)
            self.assertEqual(child.args, [media._BIN / "ffmpeg.exe", *_args()])
            self.assertEqual(child.returncode, 0)
            self.assertTrue(child.stderr.closed)
            path, = self.folder.iterdir()
            for access in (files._GENERIC_READ, files._GENERIC_WRITE, ingest._DELETE):
                self.inaccessible(path, access)
            count = w.DWORD()
            self.assertFalse(_WRITE(ingest._handle(stream), b"x", 1, ctypes.byref(count), None))
            self.assertEqual((ctypes.get_last_error(), count.value), (5, 0))
            sha = handles.digest(stream)
            _EVIDENCE.update(preview=sha, stats=hashlib.sha256(stats).hexdigest(),
                             size=os.fstat(stream.fileno()).st_size)
            with self.encode() as (other, log):
                self.assertEqual(len(list(self.folder.iterdir())), 2)
                self.assertEqual(log, stats)
                self.assertEqual(handles.digest(other), sha)
            self.assertTrue(other.closed)
            self.assertEqual(list(self.folder.iterdir()), [path])
            self.assertEqual(handles.digest(stream), sha)
        self.assertTrue(stream.closed)
        with self.assertRaises(ValueError):
            stream.read(1)

    def test_h05_scratch_directory_blocks_delete_access(self):
        # BUG-098. A directory pin must also participate in NTFS sharing.
        with self.encode():
            self.inaccessible(self.folder, ingest._DELETE, directory=True)

    def test_h05_collision_preserves_existing_file(self):
        token = "ab" * 16
        existing = self.folder / ("clip-" + token + ".mp4")
        with existing.open("xb") as out:
            out.write(b"sentinel")
        original = existing.stat()
        try:
            with patch.object(writer.secrets, "token_hex", return_value=token):
                self.rejected("UNAVAILABLE", "archive")
            self.assertFalse(self.children)
            self.assertEqual(existing.read_bytes(), b"sentinel")
            self.assertTrue(os.path.samestat(original, existing.stat()))
        finally:
            existing.unlink()

    def test_h05_cleanup_preserves_caller_error_and_reports_normal_failure(self):
        for primary in (PermissionError("caller"), ValueError("caller"), None):
            with self.subTest(primary=primary), self.assertRaises(
                    type(primary) if primary else media.IngestError) as caught:
                with self.encode() as (stream, _):
                    def fail():
                        raise OSError("cleanup")

                    stream.flush = fail
                    if primary:
                        raise primary
            if primary:
                self.assertIs(caught.exception, primary)
            else:
                self.assertEqual(caught.exception.args, ("UNAVAILABLE", "archive"))
            self.assertTrue(stream.closed)
            self.settled()

    def test_h05_scratch_lexical_guard_before_io(self):
        with patch.object(files, "require_local", side_effect=AssertionError("unexpected volume check")):
            for bad in ("text", Path("relative"), Path(r"C:\x\..\y"), Path(r"C:\NUL.txt"),
                        Path(r"C:\x:y"), Path(r"\\invalid\share\folder"), Path(r"\\?\C:\folder")):
                with self.subTest(bad=bad):
                    self.rejected("DENIED", "denied", scratch=bad)
        self.assertFalse(self.children)

    def test_h06_bound_arguments_and_preflight_cancel(self):
        args = _args()
        for frames in (True, 0, -1, 1025, 2.0):
            self.rejected(frames=frames)
        for option in ("error", "-i", "-protocol_whitelist", "pipe:2", "67108864", "mp4", "fd:"):
            bad = args.copy()
            bad[bad.index(option)] = "unexpected"
            self.rejected(args=bad)
        self.rejected(args=[*args[:-7], "-i", "fd:", *args[-7:]])
        self.rejected("DENIED", "cancelled", cancelled=lambda: True)
        self.assertFalse(self.children)

    def test_h06_interrupt_timeout_change_and_retry(self):
        def active():
            return bool(self.children and self.children[-1][0].poll() is None)

        def now():
            return 121 if active() else 0

        identity = ingest._identity

        def changed(handle):
            return () if active() else identity(handle)

        args = _args("interrupt")
        self.rejected("DENIED", "cancelled", args=args, cancelled=active)
        self.settled()
        with self.encode() as (_, stats):
            self.assertEqual(stats, self.expected)
        with patch.object(writer, "time", SimpleNamespace(monotonic=now)):
            self.rejected("UNAVAILABLE", "timeout", args=args)
        self.settled()
        with patch.object(ingest, "_identity", changed):
            self.rejected("CONFLICT", "changed", args=args)
        self.assertEqual([child.returncode == 0 for child, _ in self.children],
                         [False, True, False, False])

    def test_h06_incomplete_excess_and_oversize_records(self):
        for frames in (119, 121):
            self.rejected(frames=frames)
            self.settled()
        row = self.expected.splitlines(keepends=True)[0]
        for invalid in (b"", row[:-1], row + b"x", b"1" * 128 + b"\n", b"error\n"):
            with self.assertRaises(media.IngestError) as caught:
                writer._collect(BytesIO(invalid), 1)
            self.assertEqual(caught.exception.args, ("INVALID", "format"))

    def test_h06_read_error_after_all_actual_records(self):
        launch = subprocess.Popen
        faults = []

        def start(*args, **options):
            child = launch(*args, **options)
            read = child.stderr.read

            def broken(size):
                faults.append(read(size))
                raise OSError("late error")

            child.stderr.read = broken
            return child

        with patch.object(subprocess, "Popen", start):
            self.rejected("UNAVAILABLE", "tool")
        self.assertEqual(faults, [b""])
        self.assertEqual(self.children[0][0].returncode, 0)

    def test_h06_zero_and_excess_actual_file_size(self):
        run = writer._run
        observed = []

        def mutate(exe, args, frames, source, output, check):
            stats = run(exe, args, frames, source, output, check)
            self.assertEqual(stats, self.expected)
            output.truncate(size)
            observed.append(os.fstat(output.fileno()).st_size)
            return stats

        for size in (0, 67108865):
            with patch.object(writer, "_run", mutate):
                self.rejected()
            self.settled()
        self.assertEqual(observed, [0, 67108865])
        _EVIDENCE.update(rejected_sizes=observed)

    def test_h06_crt_wrap_and_duplicate_failures(self):
        for owner, call in ((msvcrt, "open_osfhandle"), (os, "fdopen")):
            with patch.object(owner, call, side_effect=PermissionError("transfer")):
                self.rejected("DENIED", "denied")
            self.settled()
        with patch.object(writer, "_duplicate", side_effect=PermissionError("copy")):
            self.rejected("DENIED", "denied")
        self.settled()
        wrap = os.fdopen
        failed = []

        def open_file(fd, *args, **kw):
            if self.children[-1][0].returncode == 0 and len(self.children) == 2:
                failed.append(fd)
                raise PermissionError("reader")
            return wrap(fd, *args, **kw)

        with patch.object(os, "fdopen", open_file):
            self.rejected("DENIED", "denied")
        self.assertEqual(len(failed), 1)
        with self.assertRaises(OSError):
            os.fstat(failed[0])

    def test_h06_tool_failure_and_worker_start(self):
        with patch.dict(media._SHA, {"ffmpeg.exe": "0" * 64}):
            self.rejected("UNAVAILABLE", "tool")
        self.assertFalse(self.children)
        with patch.object(subprocess, "Popen", side_effect=OSError("launch")):
            self.rejected("UNAVAILABLE", "tool")
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("worker")):
            self.rejected("UNAVAILABLE", "tool", args=_args("interrupt"))
        self.assertEqual(len(self.children), 1)
        self.assertNotEqual(self.children[0][0].returncode, 0)


@contextmanager
def workspace():
    files.require_local(_AREA)
    with ExitStack() as stack:
        for folder in (*reversed(_AREA.parents), _AREA):
            if folder == Path(_AREA.anchor):
                continue
            if folder == _AREA:
                folder.mkdir(exist_ok=True)
            stack.enter_context(files.pin(folder))
        path = Path(tempfile.mkdtemp(dir=_AREA))
        stack.enter_context(files.pin(path))
        print(path.name, flush=True)
        yield path


def inputs():
    paths = (Path(__file__).resolve(), Path(writer.__file__), Path(handles.__file__),
             ROOT / "components/rl_clip/__init__.py", ROOT / "components/rl_preview/mapping.py",
             ROOT / "tools/bundle_check.py")
    return {**fixture.inputs(), **{p.relative_to(ROOT).as_posix(): fixture.digest(p) for p in paths}}


def main():
    if not __debug__ or media._SHA != fixture.PINS:
        raise RuntimeError("test configuration")
    package = fixture.checked_bundle(fixture.current())
    manifest = fixture.digest(package / "bundle.json")
    media._BIN = package / "core/media"
    with workspace() as path:
        TestWriter.output = path
        before = inputs()
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestWriter)
        tests = [test.id().split(".")[-1] for test in suite]
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        after = inputs()
        end = fixture.checked_bundle(fixture.current())
        final = fixture.digest(end / "bundle.json")
        stable = before == after and end == package and manifest == final
        passed = result.wasSuccessful() and not result.skipped and stable and result.testsRun == len(tests)
        report = dict(passed=passed, tests=result.testsRun, skipped=len(result.skipped), cases=tests,
                      failed=[case.id() for case, _ in result.errors + result.failures],
                      inputs=before, inputs_after=after, stable=stable, build=package.name,
                      manifest=manifest, build_after=end.name, manifest_after=final,
                      tools=fixture.PINS, synthetic=_EVIDENCE)
        with (path / "result.json").open("x", encoding="ascii", newline="\n") as out:
            out.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
        print("result", fixture.digest(path / "result.json"), flush=True)
        return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
