"""Run as an isolated process. Audit-hook tests use private scratch files only."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


class Handles(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(run.workspace())

    def empty(self):
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_open_rejected(self):
        events = []
        enabled = False
        problem = PermissionError("private fixture denied")

        def audit(kind, args):
            if enabled and kind == "open" and type(args[0]) is int:
                events.append(args[0])
                raise problem

        sys.addaudithook(audit)
        for mode in ("create", "copy"):
            with self.subTest(mode=mode), ExitStack() as cleanup:
                events.clear()
                with ExitStack() as owners:
                    original = owners.enter_context(run.temporary(self.folder)) if mode == "copy" else None
                    enabled = True
                    try:
                        with self.assertRaises(PermissionError) as caught:
                            with run.readonly(original) if original else run.temporary(self.folder):
                                self.fail("wrapper accepted")
                    finally:
                        enabled = False
                self.assertIs(caught.exception, problem)
                self.assertEqual(len(events), 1)
                try:
                    os.fstat(events[0])
                except OSError:
                    pass
                else:
                    cleanup.callback(os.close, events[0])
                    self.fail("scratch descriptor still open")
                self.empty()

    def test_transfer_failure(self):
        with patch.object(run.msvcrt, "open_osfhandle", side_effect=OSError("transfer")):
            with self.assertRaisesRegex(OSError, "transfer"):
                with run.temporary(self.folder):
                    self.fail("unexpected transfer")
        self.empty()

    def test_wrapper_error_survives_second_error_on_close(self):
        real_close = os.close
        denied = PermissionError("wrapper")

        def close(fd):
            real_close(fd)
            raise OSError("cleanup")

        with (patch.object(run.os, "fdopen", side_effect=denied),
              patch.object(run.os, "close", side_effect=close) as closed):
            with self.assertRaises(PermissionError) as caught:
                with run.temporary(self.folder):
                    self.fail("wrapper accepted")
            self.assertIs(caught.exception, denied)
            self.assertEqual(closed.call_count, 1)
        self.empty()

    def test_no_success_without_confirmed_end_of_log(self):
        run.media._BIN = run.fixture.checked_bundle(run.fixture.current()) / "core/media"
        popen = run.subprocess.Popen

        class Truncated:
            def __init__(self, channel):
                self.channel = channel

            def readline(self, size):
                data = self.channel.readline(size)
                if not data:
                    faults.append(True)
                    raise OSError("injected EOF fault")
                return data

            def close(self):
                self.channel.close()

        def open_process(args, **kwargs):
            proc = popen(args, **kwargs)
            if "-stats_enc_pre:v" in args:
                proc.stderr = Truncated(proc.stderr)
            return proc

        base, rows = run.fixtures(self.enterContext(ExitStack()))
        row = rows["a"]
        with run.locked(base / row["path"]) as src:
            self.assertEqual(run.digest(src), row["sha256"])
            for mode in ("fd", "pipe", "interrupt"):
                faults = []
                with self.subTest(mode=mode), patch.object(run.subprocess, "Popen", open_process):
                    with self.assertRaisesRegex(OSError, "injected EOF fault"):
                        run.attempt(src, self.folder, row["pts"][17:137], 137137, mode)
                    self.assertEqual(faults, [True])
                    self.empty()
            self.assertEqual(run.digest(src), row["sha256"])

    def test_normal_and_exceptional_exit(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                with self.assertRaisesRegex(ValueError, "stop") if fail else ExitStack():
                    with ExitStack() as stack:
                        with run.temporary(self.folder) as out:
                            out.write(b"check")
                            other = stack.enter_context(run.readonly(out))
                        self.assertTrue(out.closed)
                        self.assertFalse(other.writable())
                        other.seek(0)
                        self.assertEqual(other.read(), b"check")
                        if fail:
                            raise ValueError("stop")
                self.assertTrue(other.closed)
                self.empty()


if __name__ == "__main__":
    unittest.main(verbosity=2)
