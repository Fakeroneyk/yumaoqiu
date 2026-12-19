"""TEST-017L l05. Exercise the combined lease using two private .bin files."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import signal
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp020 import gate
from experiments.exp020.run import h, require
from experiments.exp018 import test_verify as small, verify_tools as pair
from rl_session import tools


AREA = ROOT / ".local/020-gate"
EXIT = (None, None, None)
BUSY = ("BUSY", "busy")
CANCELLED = ("DENIED", "cancelled")


class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        h.files.require_local(AREA)
        for path in (*reversed(AREA.parents), AREA):
            if path == Path(AREA.anchor):
                continue
            if path in (AREA.parent, AREA):
                path.mkdir(exist_ok=True)
            cls.enterClassContext(h.files.pin(path))
        folder = Path(tempfile.mkdtemp(dir=AREA))
        cls.addClassCleanup(folder.rmdir)
        cls.enterClassContext(h.files.pin(folder))
        cls.paths = cls.enterClassContext(small.fixture(folder))
        cls.directory = cls.paths[0].parent
        require(cls.directory.resolve() == folder / "pair/data", "fixture path")
        for key, value in (("_DIRECTORY", cls.directory), ("_NAMES", small.NAMES),
                           ("_PINS", small.PINS), ("_SIZES", tuple(map(len, small.DATA)))):
            cls.enterClassContext(patch.object(gate, key, value))

    def tearDown(self):
        for path in self.paths:
            small.exclusive(path)
        small.directory_delete_access(self.directory)
        self.assertFalse(getattr(pair._LOCAL, "active", False))
        self.assertEqual(threading.enumerate(), [threading.main_thread()])

    def held(self):
        for path in self.paths:
            with self.assertRaises(PermissionError):
                small.exclusive(path)
        with self.assertRaises(PermissionError):
            small.directory_delete_access(self.directory)

    @contextmanager
    def refused(self, code="UNAVAILABLE", hint="tool"):
        with self.assertRaises(h.media.IngestError) as caught:
            yield
        self.assertEqual((caught.exception.code, caught.exception.hint), (code, hint))

    def test_publish_only_between_read_and_reverse_release(self):
        opened, closed, checks = [], [], []
        file, digest = h.files._file, pair._digest
        lease = gate.locked(small.never)

        @contextmanager
        def trace(path):
            with file(path) as stream:
                opened.append(path)
                try:
                    yield stream
                finally:
                    self.assertEqual(lease._guard._executables, {})
            closed.append(path)

        def read(*args):
            self.assertEqual(opened, list(self.paths))
            self.assertEqual(lease._guard._executables, {})
            self.held()
            result = digest(*args)
            checks.append(result.sha256)
            return result

        with patch.object(h.files, "_file", trace), patch.object(pair, "_digest", read), lease as runner:
            self.assertCountEqual(checks, small.PINS)
            self.assertFalse(closed)
            self.held()
            for name, path in zip(small.NAMES, self.paths, strict=True):
                with runner.tool(name, small.never) as verified:
                    self.assertEqual(verified, path)
                    self.held()
                    with self.refused(*BUSY), runner.tool(name, small.never):
                        self.fail("nested call")
            with self.refused(), runner.tool("unregistered", small.never):
                self.fail("unknown tool")
        self.assertEqual(closed, list(reversed(self.paths)))
        with self.refused(), runner.tool(small.NAMES[0], small.never):
            self.fail("retained capability")

    def test_fresh_locks_and_full_read_after_damage(self):
        with gate.locked(small.never) as previous:
            self.held()
        for path, data in zip(self.paths, small.DATA, strict=True):
            try:
                with path.open("r+b") as stream:
                    stream.seek(-1, 2)
                    stream.write(bytes([data[-1] ^ 1]))
                with self.refused(), gate.locked(small.never):
                    self.fail("unchecked tool")
            finally:
                with path.open("r+b") as stream:
                    stream.seek(-1, 2)
                    stream.write(data[-1:])
            with gate.locked(small.never) as new:
                self.assertIsNot(previous, new)
                self.assertFalse(previous._executables)
                self.held()

    def test_reject_missing_malformed_or_replayed_readings(self):
        with pair.prepared(small.never) as stale:
            pass
        prepare = pair.prepared

        @contextmanager
        def fake(check):
            with prepare(check) as rows:
                yield change(rows)

        variants = [lambda r: None, list, lambda r: r[:1], lambda r: r[::-1],
                    lambda r: r + r, lambda r: stale, lambda r: (r[0], r[0]),
                    lambda r: (object.__new__(pair.Reading), r[1])]
        for field, value in (("size", True), ("size", 1), ("sha256", "0" * 64),
                             ("start", 0), ("end", 2 ** 63), ("cpu_ns", False), ("cpu_ns", -1)):
            variants.append(lambda r, k=field, v=value: (r[0], replace(r[1], **{k: v})))
        for i, change in enumerate(variants):
            with (self.subTest(i=i), patch.object(pair, "prepared", fake), self.refused(),
                  gate.locked(small.never)):
                self.fail("invalid tool validation")

    def test_configuration_snapshot_and_fixed_directory(self):
        for module, name, value in ((pair, "NAMES", small.NAMES[::-1]),
                                    (tools, "_NAMES", small.NAMES[::-1]),
                                    (pair, "PINS", small.PINS[::-1]),
                                    (tools, "_PINS", small.PINS[::-1]),
                                    (h.media, "_BIN", self.directory.parent)):
            with (patch.object(module, name, value), patch.object(pair, "prepared") as prepare,
                  self.refused(), gate.locked(small.never)):
                self.fail("unexpected configuration")
            prepare.assert_not_called()
        for name, value in (("_SHA", h.media._SHA.copy()), ("_BIN", Path(str(self.directory)))):
            def changed():
                setattr(h.media, name, value)
                return False

            with patch.object(h.media, name, getattr(h.media, name)):
                with self.refused(), gate.locked(changed):
                    self.fail("owner configuration changed on entry")
            with (gate.locked(small.never) as active,
                  patch.object(h.media, name, getattr(h.media, name)),
                  self.refused(), active.tool(small.NAMES[0], changed)):
                self.fail("owner configuration changed during tool use")

    def test_cancel_before_pin_before_publish_and_during_use(self):
        with patch.object(pair, "_hold") as hold, self.refused(*CANCELLED), gate.locked(lambda: True):
            self.fail("cancelled before first pin")
        hold.assert_not_called()
        published = []
        prepare = pair.prepared

        @contextmanager
        def ready(check):
            with prepare(check) as rows:
                published.append(True)
                yield rows

        with (patch.object(pair, "prepared", ready), self.refused(*CANCELLED),
              gate.locked(lambda: bool(published))):
            self.fail("cancelled after pin")
        self.assertEqual(published, [True])
        with gate.locked(small.never) as active:
            cancel = []
            with self.refused(*CANCELLED), active.tool(small.NAMES[1], lambda: bool(cancel)):
                self.held()
                cancel.append(True)
            self.held()

    def test_first_failure_and_deferred_interrupt(self):
        prepare = pair.prepared

        @contextmanager
        def late(check):
            try:
                with prepare(check) as rows:
                    yield rows
            finally:
                raise OSError("late cleanup")

        with patch.object(pair, "prepared", late):
            first = LookupError("caller")
            with self.assertRaises(LookupError) as seen, gate.locked(small.never) as runner:
                raise first
            self.assertIs(seen.exception, first)
            self.assertFalse(runner._executables)
            with self.refused("UNAVAILABLE", "archive"), gate.locked(small.never):
                pass

        @contextmanager
        def interrupt(check):
            with prepare(check) as rows:
                self.held()
                handler = signal.getsignal(signal.SIGINT)
                self.assertIsNot(handler, signal.default_int_handler)
                handler(signal.SIGINT, None)
                yield rows

        with (patch.object(pair, "prepared", interrupt), self.assertRaises(KeyboardInterrupt),
              gate.locked(small.never)):
            self.fail("late interrupt")
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def other(self, action):
        result = []

        def attempt():
            try:
                action()
            except h.media.IngestError as error:
                result.append((error.code, error.hint))

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [BUSY])

    def test_inner_tool_refuses_foreign_exit_before_unwinding(self):
        for name in small.NAMES:
            for args in (EXIT, (ValueError, ValueError("caller"), None)):
                with self.subTest(name=name, exception=args[0]):
                    lease = gate.locked(small.never)
                    with lease as active:
                        self.other(lambda: active.tool(name, small.never))
                        inner = active.tool(name, small.never)
                        self.other(inner.__enter__)
                        with inner:
                            self.other(lambda: inner.__exit__(*args))
                            self.assertTrue(active._busy)
                            with self.refused(*BUSY), active.tool(name, small.never):
                                self.fail("nested tool")
                            with self.refused(*BUSY):
                                lease.__exit__(*EXIT)
                            self.held()
                        with active.tool(name, small.never):
                            self.held()
                    self.assertFalse(active._executables)

    def test_owner_only_and_no_early_or_repeated_exit(self):
        other = self.other
        def cancel():
            with self.refused(*BUSY):
                lease.__exit__(*EXIT)
            return False

        lease = gate.locked(cancel)
        with self.refused(*BUSY):
            lease.__exit__(*EXIT)
        other(lease.__enter__)
        with lease as active:
            other(lambda: lease.__exit__(*EXIT))
            other(lambda: active.tool(small.NAMES[0], small.never).__enter__())
            with self.refused(*BUSY), gate.locked(small.never):
                self.fail("reentrant lease")
            with active.tool(small.NAMES[1], small.never):
                with self.refused(*BUSY):
                    lease.__exit__(*EXIT)
                self.held()
            self.held()
        with self.refused(*BUSY):
            lease.__exit__(*EXIT)
        with self.refused(*BUSY):
            lease.__enter__()


if __name__ == "__main__":
    unittest.main(verbosity=2)
