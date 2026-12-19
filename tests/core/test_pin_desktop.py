"""BUG-098. Cross-process sharing tests on disposable NTFS entries, no UI."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import _winapi


ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / '.local/098-desktop'
CSC = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
SOURCES = [ROOT / 'src/desktop' / name for name in
           ('PickerFiles.cs', 'PrivacyStateLog.cs', 'DesktopProtocol.cs', 'ImportProtocol.cs')]
DELETE = 0x10000
MODES = ('privacy', 'ancestor', 'folder', 'file')


@contextmanager
def opened(path, access):
    # Allow all sharing from this side, including deletion.
    handle = _winapi.CreateFile(str(path), access, 7, 0, 3, 0x02200000, 0)
    try:
        yield
    finally:
        _winapi.CloseHandle(handle)


class DesktopPins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        BASE.mkdir(parents=True, exist_ok=True)
        cls.run_dir = Path(cls.enterClassContext(tempfile.TemporaryDirectory(dir=BASE)))
        cls.exe = cls.run_dir / 'PinDesktop.exe'
        subprocess.run([CSC, '/nologo', '/warnaserror', '/utf8output', '/codepage:65001',
                        '/langversion:5', '/platform:x64', '/out:PinDesktop.exe',
                        Path(__file__).with_name('PinDesktop.cs'), *SOURCES],
                       check=True, cwd=cls.run_dir, timeout=30)

    def entry(self, mode):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=self.run_dir)))
        if mode == 'file':
            path = root / '合成.mp4'
            path.write_bytes(b'synthetic')
            return path
        path = root / '空目录'
        path.mkdir()
        return path

    @contextmanager
    def desktop(self, mode, path, *, blocked=False):
        with subprocess.Popen([self.exe, mode, path], cwd=self.run_dir, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              creationflags=subprocess.CREATE_NO_WINDOW) as child:
            timer = threading.Timer(15, child.kill)
            timer.start()
            try:
                self.assertEqual(child.stdout.readline().strip(), 'blocked' if blocked else 'held')
                yield
                if not blocked:
                    child.stdin.write('\n')
                    child.stdin.flush()
                    self.assertEqual(child.stdout.readline().strip(), 'released')
                    self.move(path, locked=False)
            finally:
                child.communicate()
                timer.cancel()
            self.assertEqual(child.returncode, 0)

    def move(self, path, *, locked):
        before = path.stat()
        target = path.with_name('改名')
        self.assertFalse(target.exists())
        error = 0
        try:
            path.rename(target)
        except OSError as exc:
            error = exc.winerror
        else:
            self.assertTrue(os.path.samestat(before, target.stat()))
            target.rename(path)
        self.assertTrue(os.path.samestat(before, path.stat()))
        if path.is_file():
            self.assertEqual(path.read_bytes(), b'synthetic')
        self.assertEqual(error, 32 if locked else 0)

    def test_held_and_released(self):
        for mode in MODES:
            path = self.entry(mode)
            with self.desktop(mode, path):
                with self.subTest(mode=mode, operation='delete access'):
                    with self.assertRaises(OSError) as denied:
                        with opened(path, DELETE):
                            pass
                    self.assertEqual(denied.exception.winerror, 32)
                with self.subTest(mode=mode, operation='rename'):
                    self.move(path, locked=True)
                with opened(path, 1):
                    if mode == 'file':
                        self.assertEqual(path.read_bytes(), b'synthetic')
                    else:
                        self.assertEqual(list(path.iterdir()), [])
                        (path / 'new').write_bytes(b'child')
                        self.assertEqual((path / 'new').read_bytes(), b'child')

    def test_delete_access_first(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                path = self.entry(mode)
                with opened(path, DELETE), self.desktop(mode, path, blocked=True):
                    # Failure must unwind earlier components before process exit.
                    with opened(path.parent, DELETE):
                        pass
                with self.desktop(mode, path):
                    pass

    def test_conflicting_ancestor(self):
        for mode in ('privacy', 'file'):
            with self.subTest(mode=mode):
                path = self.entry(mode)
                with opened(path.parent, DELETE), self.desktop(mode, path, blocked=True):
                    pass
                with self.desktop(mode, path):
                    with self.assertRaises(OSError) as denied:
                        with opened(path.parent, DELETE):
                            pass
                    self.assertEqual(denied.exception.winerror, 32)
