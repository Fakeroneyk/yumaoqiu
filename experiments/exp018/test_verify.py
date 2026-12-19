"""TEST-017L l04. Inject faults using private data files, never executable files."""
from contextlib import contextmanager
import ctypes
from dataclasses import replace
import hashlib
from io import BytesIO, StringIO
from pathlib import Path
import signal
import sys
import threading
from time import monotonic, sleep
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/session"))
import measure
from experiments.exp018 import run, verify_tools as pair
from rl_session import tools
import rl_files as files
import rl_media as media


NAMES = ("one.bin", "two.bin")
BLOCK = bytes(range(256)) * 4096
DATA = (BLOCK, BLOCK[::-1] + b"end")
PINS = tuple(hashlib.sha256(b).hexdigest() for b in DATA)
TIMEOUT = 5


def never():
    return False


def wait_stop(check):
    deadline = monotonic() + TIMEOUT
    while not check():
        if monotonic() >= deadline:
            raise AssertionError("worker did not receive stop")
        sleep(0.001)


def exclusive(path):
    # Request write and delete access but do not write or delete anything.
    access = files._GENERIC_READ | files._GENERIC_WRITE | 0x10000
    handle = files._open(str(files.native(path)), access, 0, None, files._OPEN_EXISTING,
                         files._OPEN_REPARSE_POINT, None)
    if handle == files._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    files._close(handle)


def directory_delete_access(path):
    # A live pin denies DELETE on the directory itself. Request that access
    # without renaming its entire subtree after every injected failure.
    flags = files._BACKUP_SEMANTICS | files._OPEN_REPARSE_POINT
    share = files._SHARE_READ | files._SHARE_WRITE | 4  # FILE_SHARE_DELETE
    handle = files._open(str(files.native(path)), 0x10000, share, None, files._OPEN_EXISTING, flags, None)
    if handle == files._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    files._close(handle)


@contextmanager
def fixture(folder):
    base = folder / "pair"
    base.mkdir()
    directory = base / "data"
    directory.mkdir()
    run.require(directory.resolve(strict=True) == directory, "test area")
    paths = tuple(directory / name for name in NAMES)
    for path, raw in zip(paths, DATA, strict=True):
        with path.open("xb") as out:
            run.require(out.write(raw) == len(raw), "fixture write")
    # Only this process sees the test configuration. No real package is opened.
    with (patch.object(media, "_BIN", directory),
          patch.object(media, "_SHA", dict(zip(NAMES, PINS, strict=True))),
          patch.object(tools, "_NAMES", NAMES), patch.object(tools, "_PINS", PINS),
          patch.object(pair, "NAMES", NAMES), patch.object(pair, "PINS", PINS)):
        yield paths
    for path, fingerprint in zip(paths, PINS, strict=True):
        run.require(path.resolve(strict=True) == path and run.suite.digest(path) == fingerprint,
                    "fixture identity")
        path.unlink()
    directory.rmdir()
    base.rmdir()


class Verify(unittest.TestCase):
    def setUp(self):
        self.owner = threading.current_thread()
        self.directory = self.paths[0].parent
        self.all_paths = (*self.paths, self.directory, self.directory.parent)

    def settled(self):
        self.assertEqual(threading.enumerate(), [self.owner])
        for path in self.paths:
            exclusive(path)
        for path in (self.directory, self.directory.parent):
            directory_delete_access(path)

    def protected(self):
        for path in self.paths:
            with self.assertRaises(PermissionError), path.open("r+b"):
                self.fail("unprotected write")
            with self.assertRaises(PermissionError):
                exclusive(path)
        for path in (self.directory, self.directory.parent):
            with self.assertRaises(PermissionError):
                directory_delete_access(path)
        for path in self.all_paths:
            self.assertTrue(path.is_relative_to(self.folder))
            self.assertEqual(path.resolve(strict=True), path)
            with self.assertRaises(PermissionError):
                path.rename(path.with_name(path.name + ".moved")).rename(path)

    def verify(self, rows):
        self.assertIs(type(rows), tuple)
        self.assertEqual(len(rows), 2)
        for i, row in enumerate(rows):
            self.assertIs(type(row), pair.Reading)
            self.assertEqual((row.size, row.sha256), (len(DATA[i]), PINS[i]))
            self.assertLess(row.start, row.end)
            self.assertGreaterEqual(row.cpu_ns, 0)
            with self.assertRaises(AttributeError):
                row.size = 0

    def retry(self):
        self.settled()
        with pair.prepared(never) as rows:
            self.verify(rows)
        self.settled()

    def tearDown(self):
        self.settled()
        for path in self.all_paths:
            self.assertTrue(path.is_relative_to(self.folder))
            self.assertEqual(path.resolve(strict=True), path)
            target = path.with_name(path.name + ".moved")
            path.rename(target).rename(path)

    @contextmanager
    def refused(self, code="UNAVAILABLE", hint="tool"):
        with self.assertRaises(media.IngestError) as caught:
            yield
        self.assertEqual((caught.exception.code, caught.exception.hint), (code, hint))

    def test_both_locked_before_read_during_workers_and_at_delivery(self):
        self.assertEqual(pair.BLOCK, len(BLOCK))
        ready = [threading.Event(), threading.Event()]
        release = threading.Event()
        digest = pair._digest
        ids = [None, None]
        checked = []

        def gated(stream, size, key, check):
            slot = PINS.index(key)
            ids[slot] = threading.get_ident()
            self.assertFalse(stream.writable())
            self.assertFalse(threading.current_thread().daemon)
            ready[slot].set()
            self.assertTrue(release.wait(TIMEOUT))
            return digest(stream, size, key, check)

        def poll():
            self.assertIs(threading.current_thread(), self.owner)
            if all(r.is_set() for r in ready) and not release.is_set():
                try:
                    self.protected()
                    checked.append("running")
                finally:
                    release.set()
            return False

        with patch.object(pair, "_digest", gated), pair.prepared(poll) as rows:
            self.assertEqual(checked, ["running"])
            self.assertEqual(len(set([*ids, self.owner.ident])), 3)
            self.assertEqual(threading.enumerate(), [self.owner])
            self.verify(rows)
            self.protected()
        self.settled()
        with pair.prepared(never, parallel=False) as rows:
            self.verify(rows)
            self.assertLessEqual(rows[0].end, rows[1].start)
            self.protected()

    def test_corrupt_empty_and_inaccessible_files(self):
        for path, raw in zip(self.paths, DATA, strict=True):
            for damaged in (b"", raw[:-1] + bytes([raw[-1] ^ 1])):
                try:
                    path.write_bytes(damaged)
                    for parallel in (True, False):
                        with self.refused(), pair.prepared(never, parallel=parallel):
                            self.fail("damaged file")
                        self.settled()
                finally:
                    path.write_bytes(raw)
                self.retry()
            with files._file(path, writable=True), self.refused(), pair.prepared(never):
                self.fail("writer")
            self.retry()

    def test_short_reads_eof_invalid_count_and_read_error(self):
        class Short(BytesIO):
            def readinto(self, view):
                return super().readinto(view[:1031])

        for raw, key in zip(DATA, PINS, strict=True):
            item = pair._digest(Short(raw), len(raw), key, never)
            self.assertEqual((item.size, item.sha256), (len(raw), key))
            for data in (b"", raw[:-1], raw + b"!"):
                with self.refused():
                    pair._digest(BytesIO(data), len(raw), key, never)
        for n in (True, -1, None, len(BLOCK) + 1, 1.5):
            stream = BytesIO()
            with patch.object(stream, "readinto", return_value=n), self.refused():
                pair._digest(stream, len(DATA[1]), PINS[1], never)
        failure = OSError("after first block")

        class Interrupted(BytesIO):
            def readinto(self, view):
                if self.tell() == pair.BLOCK:
                    raise failure
                return super().readinto(view)

        stream = Interrupted(DATA[1])
        with self.assertRaises(OSError) as caught:
            pair._digest(stream, len(DATA[1]), PINS[1], never)
        self.assertIs(caught.exception, failure)

    def test_cancellation_before_lock_after_lock_and_after_join(self):
        for phase in ("before", "locked", "joined"):
            calls = []
            completed = []
            read = pair._Pair.read

            def after_join(instance, *args):
                rows = read(instance, *args)
                completed.append(True)
                return rows

            def cancel():
                self.assertIs(threading.current_thread(), self.owner)
                calls.append(None)
                if phase == "before":
                    self.settled()
                    return True
                if (phase == "locked" and len(calls) == 2) or completed:
                    self.assertEqual(threading.enumerate(), [self.owner])
                    self.protected()
                    return True
                return False

            with (patch.object(pair._Pair, "read", after_join),
                  self.refused("DENIED", "cancelled"), pair.prepared(cancel)):
                self.fail("cancelled")
            self.assertEqual(bool(completed), phase == "joined")
            if phase != "joined":
                self.assertEqual(len(calls), 1 if phase == "before" else 2)
            self.retry()

    def test_worker_cancellation_and_owner_faults(self):
        for target in PINS:
            for action in ("cancel", "exception", "directory", "table", "value"):
                active = threading.Event()
                stopped = []
                failure = LookupError("caller")
                digest = pair._digest

                def wait(stream, size, key, check):
                    if key == target:
                        active.set()
                        wait_stop(check)
                        self.protected()
                        stopped.append(key)
                        raise OSError("late")
                    return digest(stream, size, key, check)

                def poll():
                    self.assertIs(threading.current_thread(), self.owner)
                    if not active.is_set():
                        return False
                    if action == "exception":
                        raise failure
                    if action == "directory":
                        media._BIN = self.folder
                    if action == "table":
                        media._SHA = media._SHA.copy()
                    if action == "value":
                        media._SHA[NAMES[0]] = PINS[1]
                    return action == "cancel"

                error = self.assertRaises(LookupError) if action == "exception" else (
                    self.refused("DENIED", "cancelled") if action == "cancel" else self.refused())
                with (patch.object(media, "_BIN", self.directory),
                      patch.object(media, "_SHA", media._SHA.copy()),
                      patch.object(pair, "_digest", wait), error, pair.prepared(poll)):
                    self.fail("interrupted during read")
                if action == "exception":
                    self.assertIs(error.exception, failure)
                self.assertEqual(stopped, [target])
                self.retry()

    def test_start_fails_before_or_after_launch(self):
        start = threading.Thread.start
        for position in (1, 2):
            for launched in (True, False):
                attempts, finished = [], []
                failure = RuntimeError("start failure")

                def begin(thread):
                    attempts.append(thread)
                    if len(attempts) != position or launched:
                        start(thread)
                    if len(attempts) == position:
                        raise failure

                def worker(stream, size, key, check):
                    wait_stop(check)
                    self.assertFalse(stream.closed)
                    finished.append(key)
                    raise OSError("late")

                with (patch.object(threading.Thread, "start", begin), patch.object(pair, "_digest", worker),
                      self.assertRaises(RuntimeError) as caught, pair.prepared(never)):
                    self.fail("incomplete startup")
                self.assertIs(caught.exception, failure)
                self.assertEqual(len(attempts), position)
                self.assertCountEqual(finished, PINS[:position - 1 + int(launched)])
                self.assertFalse(any(t.is_alive() for t in attempts))
                self.retry()

    def test_first_worker_error_wins_and_pins_outlive_both(self):
        for target in PINS:
            both = threading.Barrier(2, timeout=TIMEOUT)
            failure = OSError("first")
            late = []

            def worker(stream, size, key, check):
                both.wait()
                if key == target:
                    raise failure
                wait_stop(check)
                self.protected()
                late.append(key)
                raise RuntimeError("late")

            with (patch.object(pair, "_digest", worker), self.assertRaises(OSError) as caught,
                  pair.prepared(never)):
                self.fail("worker error")
            self.assertIs(caught.exception, failure)
            self.assertEqual(late, [key for key in PINS if key != target])
            self.retry()

    def test_interrupted_join_preserves_first_error_and_both_locks(self):
        join, digest = threading.Thread.join, pair._digest
        for error_type in (RuntimeError, KeyboardInterrupt):
            for target in (*PINS, None):
                first = LookupError("first worker")
                interrupt = error_type("join interrupted")
                both = threading.Barrier(2, timeout=TIMEOUT)
                stopped, returned = threading.Event(), threading.Event()
                workers, attempts, guarded = [], [], []

                def worker(stream, size, key, check):
                    workers.append(threading.current_thread())
                    both.wait()
                    if target is None:
                        return digest(stream, size, key, check)
                    if key == target:
                        raise first
                    wait_stop(check)
                    stopped.set()
                    # Give a broken reaper time to release its files prematurely.
                    returned.wait(0.1)
                    self.assertFalse(stream.closed)
                    self.protected()
                    guarded.append(key)
                    raise OSError("late worker")

                def interrupted(thread, *args, **kwargs):
                    if not attempts:
                        if target is not None:
                            self.assertTrue(stopped.wait(TIMEOUT))
                        attempts.append(thread)
                        raise interrupt
                    return join(thread, *args, **kwargs)

                with patch.object(pair, "_digest", worker), patch.object(threading.Thread, "join", interrupted):
                    try:
                        with self.assertRaises(BaseException) as caught, pair.prepared(never):
                            self.fail("interrupted join")
                        self.assertIs(caught.exception, interrupt if target is None else first)
                        self.assertEqual(len(attempts), 1)
                        self.assertIn(attempts[0], workers)
                        self.assertEqual(guarded, [] if target is None else [k for k in PINS if k != target])
                        self.assertEqual(threading.enumerate(), [self.owner])
                    finally:
                        returned.set()
                        for thread in workers:
                            join(thread, TIMEOUT)
                self.retry()

    def test_interrupted_start_before_ident(self):
        start = threading.Thread.start
        for position in (1, 2):
            interrupt = KeyboardInterrupt("start interrupted")
            entered, returned = threading.Event(), threading.Event()
            attempts, pending, guarded = [], [], []

            def begin(thread):
                attempts.append(thread)
                if len(attempts) != position:
                    return start(thread)
                # CPython 3.12 submits _bootstrap, then waits for _started.
                # Gate only this worker before it sets its ident.
                bootstrap = thread._bootstrap

                def paused():
                    entered.set()
                    returned.wait(0.15)
                    bootstrap()

                def interrupted(*args, **kwargs):
                    self.assertTrue(entered.wait(TIMEOUT))
                    pending.append((thread.ident, thread in threading.enumerate()))
                    raise interrupt

                with (patch.object(thread, "_bootstrap", paused),
                      patch.object(thread._started, "wait", interrupted)):
                    return start(thread)

            def worker(stream, size, key, check):
                wait_stop(check)
                self.assertFalse(stream.closed)
                if key == PINS[position - 1]:
                    self.protected()
                guarded.append(key)
                raise OSError("late worker")

            with patch.object(threading.Thread, "start", begin), patch.object(pair, "_digest", worker):
                try:
                    with self.assertRaises(BaseException) as caught, pair.prepared(never):
                        self.fail("pending worker")
                    self.assertIs(caught.exception, interrupt)
                    self.assertEqual(pending, [(None, True)])
                    self.assertEqual(len(attempts), position)
                    self.assertCountEqual(guarded, PINS[:position])
                    self.assertEqual(threading.enumerate(), [self.owner])
                finally:
                    returned.set()
                    for thread in attempts:
                        if thread._started.wait(TIMEOUT):
                            thread.join(TIMEOUT)
            self.retry()

    def test_cli_defers_interrupt_across_submission(self):
        original = threading._start_new_thread
        calls = []

        def submit(*args):
            handler = signal.getsignal(signal.SIGINT)
            self.assertIsNot(handler, signal.default_int_handler)
            handler(signal.SIGINT, None)
            calls.append(threading.current_thread())
            return original(*args)

        with self.assertRaises(KeyboardInterrupt), run._defer_interrupt():
            with patch.object(threading, "_start_new_thread", submit), pair.prepared(never) as rows:
                self.verify(rows)
                self.protected()
            self.settled()
        self.assertEqual(calls, [self.owner, self.owner])
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        with self.assertRaises(LookupError), run._defer_interrupt():
            signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
            raise LookupError
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        self.retry()

    def test_only_owner_can_enter_or_exit(self):
        def denied(operation):
            outcomes = []

            def attempt():
                try:
                    operation()
                except BaseException as error:
                    outcomes.append(error)

            thread = threading.Thread(target=attempt)
            thread.start()
            thread.join(TIMEOUT)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(outcomes), 1)
            error, = outcomes
            self.assertIsInstance(error, media.IngestError)
            self.assertEqual((error.code, error.hint), ("BUSY", "busy"))

        for parallel in (True, False):
            manager = pair.prepared(never, parallel=parallel)
            denied(manager.__enter__)
            with manager as rows:
                denied(lambda: manager.__exit__(None, None, None))
                self.protected()
                self.verify(rows)
            self.retry()

    def test_reentrant_entry_and_caller_exception(self):
        rejected = []

        def poll():
            self.assertIs(threading.current_thread(), self.owner)
            with self.refused("BUSY", "busy"), pair.prepared(never):
                self.fail("recursive entry")
            rejected.append(True)
            return False

        failure = RuntimeError("caller")
        with self.assertRaises(RuntimeError) as caught, pair.prepared(poll):
            with self.refused("BUSY", "busy"), pair.prepared(never):
                self.fail("nested entry")
            raise failure
        self.assertIs(caught.exception, failure)
        self.assertTrue(rejected)
        self.retry()

    def test_reentrant_exit_from_callback(self):
        active = threading.Event()
        stopped = []
        attempted = []

        def worker(stream, size, key, check):
            active.set()
            wait_stop(check)
            self.assertFalse(stream.closed)
            stopped.append(key)
            raise OSError("late")

        def poll():
            if active.is_set():
                attempted.append(threading.current_thread())
                # A context cannot exit before __enter__ returns. The original
                # generator error must win over the subsequently stopped reader.
                manager.__exit__(None, None, None)
            return False

        manager = pair.prepared(poll)
        with (patch.object(pair, "_digest", worker), self.assertRaisesRegex(ValueError, "already executing"),
              manager):
            self.fail("reentrant exit was ignored")
        self.assertEqual(attempted, [self.owner])
        self.assertIn(PINS[0], stopped)
        self.retry()

    def test_reverse_release_and_late_cleanup_error(self):
        original = files._file
        released = []
        first = LookupError("consumer")

        @contextmanager
        def tracked(path):
            stream = None
            try:
                with original(path) as stream:
                    yield stream
            finally:
                if stream is not None:
                    released.append((path.name, stream.closed, threading.active_count()))
            if path.name == NAMES[1]:
                raise OSError("cleanup")

        with (patch.object(files, "_file", tracked), self.assertRaises(LookupError) as caught,
              pair.prepared(never)):
            raise first
        self.assertIs(caught.exception, first)
        self.assertEqual(released, [(name, True, 1) for name in reversed(NAMES)])
        self.retry()

    def test_malformed_worker_results(self):
        digest = pair._digest
        for target in PINS:
            for changes in (None, {"size": True}, {"size": 1}, {"sha256": "0" * 64}):
                def damaged(stream, size, key, check):
                    row = digest(stream, size, key, check)
                    if key != target:
                        return row
                    return None if changes is None else replace(row, **changes)

                with patch.object(pair, "_digest", damaged), self.refused(), pair.prepared(never):
                    self.fail("malformed result")
                self.retry()


def inputs():
    paths = [Path(m.__file__).resolve() for m in (measure, run, pair, tools, files, media, run.suite)]
    paths.append(Path(__file__).resolve())
    return {p.relative_to(ROOT).as_posix(): run.suite.digest(p) for p in paths}


def main():
    run.require(__debug__ and len(sys.argv) == 1 and sys.flags.isolated and sys.flags.utf8_mode
                and sys.dont_write_bytecode and ROOT == Path.cwd(), "runtime")
    with run.workspace() as folder:
        Verify.folder = folder
        report = dict(task="017L-l04", synthetic=True, passed=False, inputs=inputs(),
                      sha256=list(PINS), sizes=list(map(len, DATA)), python=sys.version.split()[0])
        log = StringIO()
        try:
            with fixture(folder) as Verify.paths:
                tests = unittest.defaultTestLoader.loadTestsFromTestCase(Verify)
                names = [test.id() for test in tests]
                result = unittest.TextTestRunner(stream=log, verbosity=2).run(tests)
                report.update(tests=names, run=result.testsRun, errors=len(result.errors),
                              failures=len(result.failures), skipped=len(result.skipped))
            report.update(threads=threading.active_count(), residue=len(list(folder.iterdir())))
            run.require(report["threads"] == 1 and not report["residue"] and report["inputs"] == inputs(),
                        "environment")
            run.require(result.wasSuccessful() and result.testsRun == len(set(names)) == 15
                        and not result.skipped and not result.expectedFailures, "tests")
            report["passed"] = True
        finally:
            sys.stderr.write(log.getvalue())
            with (folder / "tests.txt").open("xb") as out:
                out.write(log.getvalue().encode())
            report["log"] = run.suite.digest(folder / "tests.txt")
            print("result", run.suite.publish(folder / "result.json", report), flush=True)


if __name__ == "__main__":
    main()
