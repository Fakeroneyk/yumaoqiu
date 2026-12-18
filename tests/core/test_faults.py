"""Source fault injection for TEST-201c,d. No test switches in the product."""
from contextlib import chdir, closing
import ctypes
import errno
import importlib.util
import io
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_core import BASE, PROJECT, REQUEST, encode

CORE = PROJECT / "src/core"
sys.path.insert(0, str(CORE))
try:
    spec = importlib.util.spec_from_file_location("core_entry", CORE / "main.py")
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    import rl_archive
    import rl_files
    import rl_wire
finally:
    sys.path.pop(0)


CRASH = """
import os, sys
sys.path.insert(0, sys.argv[1])
import rl_archive
trigger = int(sys.argv[2])
sync = os.fsync
counter = 0
def interrupt(fd):
    global counter
    sync(fd)
    counter += 1
    if counter == trigger:
        os._exit(49)
os.fsync = interrupt
rl_archive.Archive().status()
os._exit(50)
"""


class Faults(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(parents=True, exist_ok=True)
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(dir=BASE)))
        self.enterContext(chdir(self.work))

    def test_kill_during_every_flush_or_immediately_after_publication(self):
        for trigger in range(1, 6):
            with self.subTest(trigger=trigger):
                work = self.work / f"run-{trigger}"
                work.mkdir()
                proc = subprocess.run([sys.executable, "-B", "-I", "-c", CRASH, str(CORE),
                                       str(trigger)], cwd=work, capture_output=True,
                                      timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(proc.returncode, 49 if trigger < 5 else 50)
                self.assertFalse(proc.stdout or proc.stderr)
                self.assertEqual((work / "archive").exists(), trigger == 5)
                with chdir(work), closing(rl_archive.Archive()) as archive:
                    rev, result = archive.status()
                    self.assertEqual(rev, 0)
                    self.assertFalse(result["readOnly"])
                with chdir(work), closing(rl_archive.Archive()) as reopened:
                    self.assertEqual(reopened.status(), (rev, result))

    def test_disk_full_before_publication(self):
        with closing(rl_archive.Archive()) as archive:
            with patch("rl_archive.os.fsync", side_effect=OSError(errno.ENOSPC, "synthetic")):
                reply = core.dispatch(archive, encode(REQUEST))
                self.assertEqual(reply, dict(id="startup-1", ok=False, error="NO_SPACE",
                                             retry=True, hint="space"))
                self.assertFalse((self.work / "archive").exists())
            self.assertTrue(core.dispatch(archive, encode(REQUEST))["ok"])

    def test_handle_metadata_rejects_reparse_or_multiple_links(self):
        path = self.work / "example"
        path.write_bytes(b"fixture")
        original = rl_files._info

        def changed(handle, pointer):
            self.assertTrue(original(handle, pointer))
            details = ctypes.cast(pointer, ctypes.POINTER(rl_files._Info)).contents
            if change == "reparse":
                details.flags |= stat.FILE_ATTRIBUTE_REPARSE_POINT
            else:
                details.links += 1
            return True

        with patch("rl_files._info", side_effect=changed):
            for change in ("reparse", "alias"):
                with self.subTest(change=change), self.assertRaises(rl_files.UnsafePath):
                    rl_files.read(path, 64)
        self.assertEqual(rl_files.read(path, 64), b"fixture")

    def test_no_writes_to_remote_or_incompatible_volume(self):
        with patch("rl_files._type", return_value=4):
            with closing(rl_archive.Archive()) as archive:
                reply = core.dispatch(archive, encode(REQUEST))
                self.assertEqual(reply["error"], "DENIED")
                self.assertFalse((self.work / "archive").exists())

    def test_channel_partial_writes_and_response_limit(self):
        class Chunks(io.BytesIO):
            def write(self, data):
                return super().write(data[:4])

        stream = Chunks()
        rl_wire.send(stream, dict(ok=True))
        self.assertEqual(stream.getvalue(), b'{"ok":true}\n')
        buffer = io.BytesIO()
        prefix_length = len(encode({"x": ""}))
        rl_wire.send(buffer, {"x": "z" * (1048576 - prefix_length)})
        self.assertEqual(buffer.tell(), 1048577)
        with self.assertRaises(ValueError):
            rl_wire.send(buffer, {"x": "z" * (1048577 - prefix_length)})
        self.assertEqual(buffer.tell(), 1048577)

    def test_decoder_ignores_quoted_brackets_without_relaxing_limit(self):
        self.assertEqual(rl_wire.decode(encode({"label": '[\\"' * 30})), {"label": '[\\"' * 30})
        rl_wire.decode(b'{"x":' + b"[" * 15 + b"]" * 15 + b"}")
        with self.assertRaises(ValueError):
            rl_wire.decode(b'{"x":' + b"[" * 16 + b"]" * 16 + b"}")
