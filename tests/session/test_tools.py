"""TEST-017K k01/k02. Only verified disposable copies and small test videos."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/timeline"))
import check as fixture
import rl_files as files
import rl_ingest as ingest
import rl_media as media
from rl_timeline import reader
from rl_session import tools


AREA = ROOT / ".local/017k"
PROBE, MOVIE = "ffprobe.exe", "ffmpeg.exe"
CASES = {}


def never():
    return False


def miniature(path, *, rows=False):
    command = ["-v", "error", "-xerror", "-nostdin", "-f", "lavfi", "-i",
               "testsrc2=s=64x48:r=10:d=0.2", "-c:v", "libx264", "-threads:v", "1",
               "-g", "1", "-bf", "0", "-video_track_timescale", "60000", "-f", "mp4", "-fd", "1", "fd:"]
    if rows:
        command = ["-v", "error", "-xerror", "-nostdin", "-nostats", "-f", "lavfi", "-i",
                   "testsrc2=size=96x64:rate=5:duration=10", "-map", "0:v", "-map_metadata", "-1",
                   "-c:v", "libx264", "-bf", "0", "-threads:v", "1", "-movie_timescale", "240000",
                   "-video_track_timescale", "60000", "-f", "mp4", "-fd", "1", "fd:"]
    with media._tool(MOVIE, never) as exe, path.open("xb") as out:
        proc = subprocess.run([exe, *command], stdout=out, stdin=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, cwd=media._BIN, timeout=15, close_fds=True,
                              env={"SystemRoot": os.environ["SystemRoot"]},
                              creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode or proc.stderr or not 0 < path.stat().st_size < 65536:
        raise ValueError("fixture")
    return dict(args=command, source=fixture.digest(path))


@contextmanager
def workspace():
    files.require_local(AREA)
    with ExitStack() as stack:
        for entry in (*reversed(AREA.parents), AREA):
            if entry == Path(AREA.anchor):
                continue
            if entry == AREA:
                entry.mkdir(exist_ok=True)
            stack.enter_context(files.pin(entry))
        folder = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(files.pin(folder))
        print(folder.name, flush=True)
        yield folder


class ToolChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = cls.folder / "isolated" / "media"
        directory.mkdir(parents=True)
        if directory.resolve() != directory or directory.parent.parent != cls.folder:
            raise ValueError("workspace")
        for name in (PROBE, MOVIE):
            dest = directory / name
            with media._tool(name, never) as exe, exe.open("rb") as original, dest.open("xb") as copy:
                shutil.copyfileobj(original, copy, 1024 * 1024)
            if fixture.digest(dest) != fixture.PINS[name] or dest.samefile(exe):
                raise ValueError("copy")
        cls.directory = directory
        cls.enterClassContext(patch.object(media, "_BIN", directory))
        cls.sample = cls.folder / "mini.mp4"
        cls.rows = cls.folder / "rows.mp4"
        cls.bad = cls.folder / "bad.bin"
        CASES["video"] = miniature(cls.sample)
        CASES["video"]["rows"] = miniature(cls.rows, rows=True)
        with cls.bad.open("xb") as stream:
            stream.write(b"not a video")

    @classmethod
    def tearDownClass(cls):
        for name in (PROBE, MOVIE):
            copy = cls.directory / name
            if copy.resolve() != cls.folder / "isolated/media" / name or fixture.digest(copy) != fixture.PINS[name]:
                raise ValueError("altered tool")
            copy.unlink()
        cls.directory.rmdir()
        cls.directory.parent.rmdir()
        if fixture.digest(cls.sample) != CASES["video"]["source"]:
            raise ValueError("source changed")
        if fixture.digest(cls.rows) != CASES["video"]["rows"]["source"]:
            raise ValueError("scan source changed")
        cls.rows.unlink()
        cls.sample.unlink()
        cls.bad.unlink()

    def setUp(self):
        self.child = []
        self.source = self.enterContext(files._file(self.sample))
        launch = subprocess.Popen

        def record(*args, **kw):
            proc = launch(*args, **kw)
            self.child.append(proc)
            self.assertEqual(kw["cwd"], self.directory)
            self.assertEqual(kw["env"], {"SystemRoot": os.environ["SystemRoot"]})
            self.assertIs(kw["close_fds"], True)
            self.assertEqual(kw["creationflags"], subprocess.CREATE_NO_WINDOW)
            self.assertIn(proc.args[0], [self.directory / name for name in (PROBE, MOVIE)])
            return proc

        self.enterContext(patch.object(subprocess, "Popen", record))

    def settled(self):
        self.assertFalse(any(t.name == "rl-session-read" for t in threading.enumerate()))
        for proc in self.child:
            self.assertIsNotNone(proc.returncode)
            self.assertTrue(proc.stdout.closed and proc.stderr.closed)

    def tearDown(self):
        self.settled()
        CASES[self._testMethodName] = [p.returncode for p in self.child]

    @contextmanager
    def error(self, code="UNAVAILABLE", hint="tool"):
        with self.assertRaises(media.IngestError) as caught:
            yield
        self.assertEqual(caught.exception.args, (code, hint))
        self.settled()

    def exclusive(self):
        for name in (PROBE, MOVIE):
            handle = files._open(str(self.directory / name), files._GENERIC_READ, 0, None,
                                 files._OPEN_EXISTING, files._OPEN_REPARSE_POINT, None)
            if handle == files._INVALID:
                raise ctypes.WinError(ctypes.get_last_error())
            files._close(handle)

    def probe(self, job, cancel=never):
        return job.run(PROBE, reader._PROBE, self.source, media._probe, cancel)

    def test_locks_and_release(self):
        with tools.locked(never) as job:
            for name in (PROBE, MOVIE):
                path = self.directory / name
                with self.assertRaises(PermissionError), path.open("r+b"):
                    self.fail("write acquired")
                with self.assertRaises(PermissionError):
                    path.rename(path.with_suffix(".new"))
                with self.assertRaises(PermissionError):
                    path.unlink()
            for directory in (self.directory, self.directory.parent):
                with self.assertRaises(PermissionError):
                    directory.rename(directory.with_name("moved"))
            self.assertEqual(self.probe(job)["nb_frames"], "2")
        self.exclusive()
        for path in (self.directory / PROBE, self.directory / MOVIE, self.directory, self.directory.parent):
            path.rename(path.with_name("moved")).rename(path)
        with self.error(), job.tool(MOVIE, never):
            self.fail("expired")
        with self.error():
            self.probe(job)

    def test_partial_setup(self):
        for name in (MOVIE, PROBE):
            copy = self.directory / name
            with copy.open("r+b") as stream:
                first = stream.read(1)
                stream.seek(0)
                stream.write(b"!")  # corrupt only the private copy
            try:
                with self.error(), tools.locked(never):
                    self.fail("corrupt tool")
                self.exclusive()
            finally:
                with copy.open("r+b") as stream:
                    stream.write(first)
        with patch.dict(media._SHA, {PROBE: "0" * 64}), self.error(), tools.locked(never):
            self.fail("unexpected hash")
        checks = []

        def cancel():
            checks.append(None)
            return len(checks) == 5

        with self.error("DENIED", "cancelled"), tools.locked(cancel):
            self.fail("cancelled preparation")
        self.assertEqual(len(checks), 5)
        self.exclusive()

    def test_owner_and_configuration(self):
        with tools.locked(never) as job:
            with patch.object(media, "_BIN", self.folder), self.error():
                self.probe(job)
            with patch.dict(media._SHA, {MOVIE: "0" * 64}), self.error():
                self.probe(job)
            for name in ("ffmpeg", "../ffprobe.exe", MOVIE.upper(), None, 0):
                with self.error(), job.tool(name, never):
                    self.fail("tool name")
            with job.tool(MOVIE, never), self.error("BUSY", "busy"):
                self.probe(job)
            with ThreadPoolExecutor(1) as executor, self.error("BUSY", "busy"):
                executor.submit(self.probe, job).result()
            self.assertFalse(self.child)
            self.assertEqual(self.probe(job)["width"], 64)

    def test_verified_once(self):
        with patch.object(media, "_tool", wraps=media._tool) as calls, tools.locked(never) as job:
            meta = self.probe(job)
            self.assertEqual(meta, self.probe(job))
            timeline = job.run(PROBE, ["-threads", "8", *reader._SCAN], self.source,
                               lambda out: reader._timeline(out, meta, CASES["video"]["source"]), never)
            self.assertEqual(len(timeline), 2)
            for i in range(2):
                frame = timeline.key_at(i)
                data = job.run(MOVIE, reader._command(frame, timeline.key_at(0), frame),
                               self.source, lambda out: reader._picture(out, 64 * 48 * 3), never)
                self.assertEqual(len(data), 64 * 48 * 3)
            self.assertEqual([call.args[0] for call in calls.call_args_list], [PROBE, MOVIE])

    def test_worker_start_and_retry(self):
        start = threading.Thread.start
        with tools.locked(never) as job:
            for n in (1, 2):
                launched = []

                def fail(worker):
                    launched.append(worker)
                    if len(launched) == n:
                        raise RuntimeError("start")
                    return start(worker)

                with patch.object(threading.Thread, "start", fail), self.error():
                    self.probe(job)
                self.assertEqual(len(launched), n)
                self.assertEqual(self.probe(job)["height"], 48)
            with patch.object(subprocess, "Popen", side_effect=OSError("spawn")), self.error():
                self.probe(job)

    def check_late_success(self, stage):
        # Delay a real successful result. A timeout while waiting for a still
        # active process is covered separately by test_failure_timeout_retry.
        launch = subprocess.Popen
        delayed = threading.Event()

        def delay():
            time.sleep(0.65)
            delayed.set()

        def start(*args, **kwargs):
            child = launch(*args, **kwargs)
            wait = child.wait

            def slow_wait(timeout=None):
                code = wait(timeout=timeout)
                if stage == "wait" and timeout is not None and code == 0:
                    delay()
                return code

            child.wait = slow_wait
            return child

        def parse(output):
            result = media._probe(output)
            if stage == "parse":
                delay()
            return result

        with tools.locked(never) as job:
            with (patch.object(subprocess, "Popen", start), patch.object(media, "_TIMEOUT", 0.4),
                  self.error("UNAVAILABLE", "timeout")):
                job.run(PROBE, reader._PROBE, self.source, parse, never)
            self.assertTrue(delayed.is_set())
            self.assertEqual([p.returncode for p in self.child], [0])
            self.assertEqual(self.probe(job)["nb_frames"], "2")

    def test_late_wait(self):
        self.check_late_success("wait")

    def test_late_parse(self):
        self.check_late_success("parse")

    def check_late_scan(self, position, *, limit=0.4, split=False):
        original = media._Output.readline
        observed = []
        key = CASES["video"]["rows"]["source"]

        def read(out, n):
            if len(observed) == position:
                time.sleep(0.325 if split else 0.65)
            line = original(out, n)
            observed.append(len(line))
            return line

        with files._file(self.rows) as source, tools.locked(never) as job:
            meta = job.run(PROBE, reader._PROBE, source, media._probe, never)
            self.assertEqual(meta["nb_frames"], "50")

            def scan(delay_return=False):
                def parse(out):
                    result = reader._timeline(out, meta, key)
                    if delay_return:
                        time.sleep(0.325)
                    return result

                return job.run(PROBE, reader._SCAN, source, parse, never)

            with patch.object(media._Output, "readline", read), patch.object(media, "_TIMEOUT", limit):
                if limit > 0.65:
                    self.assertEqual(len(scan()), 50)
                else:
                    with self.error("UNAVAILABLE", "timeout"):
                        scan(split)
            self.assertEqual(observed[position] == 0, position == 50)
            self.assertEqual(self.child[-1].returncode, 0)
            self.assertEqual(len(scan()), 50)

    def test_late_final_row(self):
        self.check_late_scan(49)

    def test_late_eof(self):
        self.check_late_scan(50)

    def test_first_and_middle_gap_cannot_be_cleared(self):
        for position in (0, 24):
            with self.subTest(position=position):
                self.check_late_scan(position)

    def test_eof_does_not_reset_progress(self):
        # Both halves fit separately, but the gap since the final frame does not.
        self.check_late_scan(50, limit=0.5, split=True)
        self.check_late_scan(50, limit=1.4)

    def test_final_callback_deadlines_and_first_error(self):
        # Advance the runner's clock only when leaving tool(), after the
        # post-join source check. Isolate the hard deadline with a longer
        # inactivity allowance. No six-hour wait or fake tool is needed.
        with tools.locked(never) as job:
            for idle, jump, cancel in ((120, 120, False), (30000, 21600, False), (120, 21600, True)):
                count = len(self.child)
                callbacks = []
                offset = 0
                clock = SimpleNamespace(monotonic=lambda: time.monotonic() + offset)

                def final_check():
                    nonlocal offset
                    if len(self.child) > count and self.child[-1].stdout.closed and self.child[-1].stderr.closed:
                        callbacks.append(None)
                        if len(callbacks) == 2:
                            offset = jump
                            return cancel
                    return False

                expected = ("DENIED", "cancelled") if cancel else ("UNAVAILABLE", "timeout")
                with (self.subTest(idle=idle, jump=jump, cancel=cancel),
                      patch.object(tools, "time", clock), patch.object(media, "_TIMEOUT", idle),
                      self.error(*expected)):
                    self.probe(job, final_check)
                self.assertEqual(offset, jump)
                self.assertEqual(self.child[-1].returncode, 0)
                self.assertEqual(self.probe(job)["nb_frames"], "2")

    def test_failure_timeout_retry(self):
        with tools.locked(never) as job:
            with files._file(self.bad) as bad, self.error("INVALID", "format"):
                job.run(PROBE, reader._PROBE, bad, media._probe, never)
            self.assertNotEqual(self.child[0].returncode, 0)
            with patch.object(media, "_TIMEOUT", 0), self.error("UNAVAILABLE", "timeout"):
                self.probe(job)
            with self.error("INVALID", "format"):
                job.run(PROBE, reader._PROBE, self.source, lambda out: None, never)
            with self.error("INVALID", "format"):
                job.run(PROBE, reader._PROBE + media._INPUT, self.source, media._probe, never)
            self.assertEqual(self.probe(job)["width"], 64)
            with files._file(self.bad) as closed:
                pass
            with self.error("DENIED", "denied"):
                job.run(PROBE, reader._PROBE, closed, media._probe, never)
            with self.bad.open("r+b") as output, self.error("DENIED", "denied"):
                job.run(PROBE, reader._PROBE, output, media._probe, never)

    def test_cancel_and_changed_after_launch(self):
        flag = threading.Event()
        with tools.locked(flag.is_set) as job:
            flag.set()
            with self.error("DENIED", "cancelled"):
                self.probe(job)
            self.assertFalse(self.child)
            flag.clear()
            with self.error("DENIED", "cancelled"):
                self.probe(job, lambda: bool(self.child))
            with self.error("CONFLICT", "changed"):
                identity = ingest._identity
                with patch.object(ingest, "_identity",
                                  lambda fd: () if len(self.child) == 2 else identity(fd)):
                    self.probe(job)
            self.assertEqual(len(self.child), 2)
            self.assertEqual(self.probe(job)["width"], 64)
        with tools.locked(lambda: len(self.child) == 4) as job, self.error("DENIED", "cancelled"):
            self.probe(job)

    def test_caller_error(self):
        for exc in (OSError("body"), RuntimeError("body")):
            with self.assertRaises(type(exc)) as raised:
                with tools.locked(never) as job, job.tool(MOVIE, never):
                    raise exc
            self.assertIs(raised.exception, exc)
            self.exclusive()


def inputs():
    paths = (Path(__file__).resolve(), Path(tools.__file__), Path(reader.__file__),
             Path(fixture.__file__), Path(media.__file__), Path(files.__file__), Path(ingest.__file__),
             ROOT / "src/core/rl_wire.py", ROOT / "components/rl_timeline/index.py",
             ROOT / "components/rl_session/__init__.py", ROOT / "tools/bundle_check.py")
    return {p.relative_to(ROOT).as_posix(): fixture.digest(p) for p in paths}


def main():
    if not __debug__ or len(sys.argv) != 1 or media._SHA != fixture.PINS:
        raise ValueError("test configuration")
    pkg = fixture.checked_bundle(fixture.current())
    manifest = fixture.digest(pkg / "bundle.json")
    if pkg.name != "3899847a1add" or manifest != "247cd7de11a5004fb7043009f14df342c8d1515cbf9704e36ed3d50595d4fde7":
        raise ValueError("package")
    media._BIN = pkg / "core/media"
    with workspace() as folder:
        ToolChecks.folder = folder
        before = inputs()
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(ToolChecks)
        names = [test._testMethodName for test in suite]
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        end = fixture.checked_bundle(fixture.current())
        stable = before == inputs() and pkg == end and manifest == fixture.digest(end / "bundle.json")
        residue = len(list(folder.iterdir()))
        passed = result.wasSuccessful() and not result.skipped and result.testsRun == len(names) and stable and not residue
        report = dict(build=pkg.name, manifest=manifest, inputs=before, stable=stable,
                      tests=result.testsRun, skipped=len(result.skipped), failed=[case.id() for case, _ in
                      result.failures + result.errors], cases=CASES, passed=passed, tools=fixture.PINS, residue=residue)
        with (folder / "result.json").open("x", encoding="ascii", newline="\n") as out:
            out.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print("result", fixture.digest(folder / "result.json"), flush=True)
        return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
