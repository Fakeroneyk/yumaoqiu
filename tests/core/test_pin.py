"""BUG-098. Exercise real NTFS sharing while no child file can mask a lost pin."""
from contextlib import contextmanager, ExitStack
import ctypes
import os
from pathlib import Path
import sys
import tempfile
import unittest

from test_core import BASE, PROJECT

sys.path.insert(0, str(PROJECT / "src/core"))
try:
    import rl_files as files
    import rl_ingest as ingest
finally:
    sys.path.pop(0)


@contextmanager
def opened(directory, access):
    # Share every right. A conflict must come from the pin held by the other party.
    handle = files._open(str(files.native(directory)), access, 7, None, files._OPEN_EXISTING,
                         files._BACKUP_SEMANTICS | files._OPEN_REPARSE_POINT, None)
    if handle == files._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        if not files._close(handle):
            raise ctypes.WinError(ctypes.get_last_error())


class DirectoryPins(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=BASE)))
        files.require_local(self.root)

    def conflict(self, directory):
        with self.assertRaises(OSError) as denied:
            with opened(directory, ingest._DELETE):
                pass
        self.assertEqual(denied.exception.winerror, 32)

    def move(self, directory, *, locked):
        # Both paths are immediate children of this test's fresh root.
        self.assertEqual(directory.parent, self.root)
        target = self.root / (directory.name + "-new")
        self.assertFalse(target.exists())
        before = directory.stat()
        if locked:
            with self.assertRaises(OSError) as denied:
                directory.rename(target)
            self.assertEqual(denied.exception.winerror, 32)
            self.assertFalse(target.exists())
        else:
            directory.rename(target)
            self.assertTrue(os.path.samestat(target.stat(), before))
            target.rename(directory)
        self.assertTrue(os.path.samestat(directory.stat(), before))

    def test_lock_both_orders_and_immediate_release(self):
        directory = self.root / "独立空目录"
        directory.mkdir()
        with opened(directory, ingest._DELETE):
            with self.assertRaises(OSError) as denied:
                with files.pin(directory):
                    pass
            self.assertEqual(denied.exception.winerror, 32)
        with files.pin(directory):
            self.conflict(directory)
            self.move(directory, locked=True)
        self.move(directory, locked=False)

    def test_rename_while_empty_or_after_closing_file(self):
        for children in (False, True):
            with self.subTest(children=children):
                directory = self.root / str(children)
                directory.mkdir()
                source = directory / "tiny.txt"
                with files.pin(directory):
                    if children:
                        with source.open("xb") as stream:
                            stream.write(b"pin")
                        with files._file(source) as stream:
                            self.assertEqual(stream.read(), b"pin")
                        self.assertTrue(stream.closed)
                    # A live child handle alone can prevent rename on NTFS.
                    self.move(directory, locked=True)
                self.move(directory, locked=False)
                if children:
                    self.assertEqual(source.read_bytes(), b"pin")

    def test_nested_readers_and_failure_unwind(self):
        parent = self.root / "two"
        child = parent / "inner"
        child.mkdir(parents=True)
        with opened(parent, 1), files.pin(parent):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                with files.pin(parent), files.pin(child):
                    self.assertEqual(list(parent.iterdir()), [child])
                    self.conflict(parent)
                    self.conflict(child)
                    raise ValueError("interrupted")
            with opened(child, ingest._DELETE):
                pass
            self.conflict(parent)
        self.move(parent, locked=False)

    def test_ingest_parent_stack(self):
        parent = self.root / "ingest"
        child = parent / "video"
        child.mkdir(parents=True)
        before = child.stat()
        with ExitStack() as held:
            for folder in (parent, child):
                info = ingest._pin(folder, held)
                self.assertGreater(info.links, 0)
                self.conflict(folder)
        self.move(parent, locked=False)
        self.assertTrue(os.path.samestat(child.stat(), before))

    def test_old_access_is_not_a_lock(self):
        for access in (0, 0x80):
            with self.subTest(access=access):
                p = self.root / str(access)
                p.mkdir()
                old = files._open(str(p), access, 3, None, files._OPEN_EXISTING,
                                  files._BACKUP_SEMANTICS | files._OPEN_REPARSE_POINT, None)
                if old == files._INVALID:
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    with opened(p, ingest._DELETE):
                        pass
                    self.move(p, locked=False)
                finally:
                    self.assertTrue(files._close(old))
