"""BUG-095: opening a private fixture must not strand an NTFS sharing lock."""
from contextlib import ExitStack
import ctypes
import msvcrt
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_core import BASE, PROJECT

sys.path.insert(0, str(PROJECT / "src/core"))
try:
    import rl_files as files
    import rl_ingest as ingest
    import rl_library as library
finally:
    sys.path.pop(0)


MODES = {
    "read": lambda p: files._file(p),
    "write": lambda p: files._file(p, writable=True),
    "stage-read": lambda p: ingest._private(p, False, read_only=True),
    "stage-write": lambda p: ingest._private(p, False),
    "stage-new": lambda p: ingest._private(p, True),
    "publish": library._movable,
}


class Handles(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=BASE)))

    def fixture(self, mode):
        path = self.root / mode
        if mode == "stage-new":
            return path, None
        path.write_bytes(b"abc")
        return path, path.stat()

    def probe(self, path, access, share=7):
        # Share all existing rights unless explicitly asking for exclusive access.
        handle = files._open(str(files.native(path)), access, share, None,
                             files._OPEN_EXISTING, files._OPEN_REPARSE_POINT, None)
        if handle == files._INVALID:
            return ctypes.get_last_error()
        self.assertTrue(files._close(handle))
        return 0

    def released(self, path, before):
        self.assertEqual(self.probe(path, files._GENERIC_READ, 0), 0)
        if before is not None:
            self.assertTrue(os.path.samestat(before, path.stat()))
        self.assertEqual(path.read_bytes(), b"abc" if before else b"")

    def test_failure_before_crt_transfer(self):
        failure = OSError("transfer")
        for mode, enter in MODES.items():
            with self.subTest(mode=mode):
                path, before = self.fixture(mode)
                with (patch.object(msvcrt, "open_osfhandle", side_effect=failure) as transfer,
                      patch.object(files, "_close", wraps=files._close) as close_handle,
                      patch.object(os, "close", wraps=os.close) as close_fd,
                      self.assertRaises(OSError) as caught):
                    with enter(path):
                        self.fail("unexpected transfer")
                self.assertIs(caught.exception, failure)
                transfer.assert_called_once()
                close_handle.assert_called_once_with(transfer.call_args.args[0])
                close_fd.assert_not_called()
                self.released(path, before)

    def test_wrapper_failure_all_modes(self):
        # Reject fdopen locally. No persistent process-wide audit hook.
        failure = PermissionError("wrapper")
        for mode, enter in MODES.items():
            with self.subTest(mode=mode):
                path, before = self.fixture(mode)
                with (patch.object(os, "fdopen", side_effect=failure) as wrap,
                      patch.object(os, "close", wraps=os.close) as close_fd,
                      patch.object(files, "_close", wraps=files._close) as close_handle,
                      self.assertRaises(PermissionError) as caught):
                    with enter(path):
                        self.fail("unexpected wrapper")
                self.assertIs(caught.exception, failure)
                wrap.assert_called_once()
                fd = wrap.call_args.args[0]
                if not close_fd.called:
                    # On a failing build release only this fixture's leaked descriptor.
                    try:
                        os.fstat(fd)
                    except OSError:
                        pass
                    else:
                        os.close(fd)
                        self.fail("descriptor remained open")
                close_fd.assert_called_once_with(fd)
                close_handle.assert_not_called()
                self.released(path, before)

    def test_original_exception_survives_cleanup_failure(self):
        real_close = os.close
        cleanup = OSError("cleanup")
        body = ValueError("body")

        def close(fd):
            real_close(fd)
            raise cleanup

        for mode, enter in MODES.items():
            with self.subTest(mode=mode):
                path, before = self.fixture(mode)
                with patch.object(os, "close", side_effect=close) as closed:
                    with self.assertRaises(ValueError) as caught:
                        with enter(path) as file:
                            fd = file.fileno()
                            raise body
                self.assertIs(caught.exception, body)
                closed.assert_called_once_with(fd)
                self.assertTrue(file.closed)
                self.released(path, before)

    def test_normal_exit_reports_cleanup_failure(self):
        real_close = os.close
        failure = OSError("close")

        def close(fd):
            real_close(fd)
            raise failure

        path, before = self.fixture("read")
        with patch.object(os, "close", side_effect=close) as closed:
            with self.assertRaises(OSError) as caught:
                with files._file(path) as file:
                    fd = file.fileno()
        self.assertIs(caught.exception, failure)
        closed.assert_called_once_with(fd)
        self.released(path, before)

    def test_wrapper_close_failure(self):
        real_close = os.close
        for mode, enter in MODES.items():
            for nested in (False, True):
                for fail_fd in (False, True):
                    with self.subTest(mode=mode, nested=nested, fail_fd=fail_fd):
                        path = self.root / f"{mode}-{nested}-{fail_fd}"
                        before = None
                        if mode != "stage-new":
                            path.write_bytes(b"abc")
                            before = path.stat()
                        primary = ValueError("body")
                        wrapper = OSError("flush")
                        flushed = []

                        def flush():
                            flushed.append(True)
                            raise wrapper

                        def close(fd):
                            real_close(fd)
                            if fail_fd:
                                raise OSError("descriptor")

                        with (patch.object(os, "close", side_effect=close) as closed,
                              self.assertRaises((OSError, ValueError)) as caught):
                            with enter(path) as file:
                                fd = file.fileno()
                                file.flush = flush
                                if nested:
                                    raise primary
                        self.assertEqual(flushed, [True])
                        self.assertTrue(file.closed)
                        closed.assert_called_once_with(fd)
                        self.released(path, before)
                        self.assertIs(caught.exception, primary if nested else wrapper)

    def test_modes_and_sharing(self):
        for mode, enter in MODES.items():
            with self.subTest(mode=mode):
                path, before = self.fixture(mode)
                with enter(path) as file:
                    self.assertTrue(file.readable())
                    self.assertEqual(file.writable(), mode in ("write", "stage-write", "stage-new"))
                    self.assertFalse(os.get_inheritable(file.fileno()))
                    self.assertEqual(self.probe(path, files._GENERIC_READ),
                                     32 if mode.startswith("stage-") else 0)
                    self.assertEqual(self.probe(path, files._GENERIC_WRITE), 0 if mode == "write" else 32)
                self.assertTrue(file.closed)
                self.released(path, before)

    def test_publication_retains_original_until_stack_exit(self):
        source, before = self.fixture("pending")
        target = self.root / "published"
        with ExitStack() as retained:
            with library.publishing(source, target, b"abc", retain=retained):
                self.assertEqual(self.probe(source, files._GENERIC_WRITE), 32)
            self.assertFalse(source.exists())
            self.assertEqual(self.probe(target, files._GENERIC_WRITE), 32)
        self.released(target, before)
