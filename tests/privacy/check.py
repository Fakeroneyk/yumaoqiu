"""TEST-106A. Compile production policy + console-only fixture on Windows, offline."""
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from uuid import uuid4
import _winapi

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / 'tests/privacy'
CSC = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
ARCHIVE = 'ab' * 16
SOURCES = sorted((ROOT / 'src/desktop').glob('Privacy*.cs')) + [HERE / 'PolicyFixture.cs']
FIELDS = {'type', 'enabled', 'generation', 'canRelax', 'saved', 'pending', 'notice'}
LINKS = '--links' in sys.argv


def history(*choices, archive=ARCHIVE):
    """Independent reference encoding for exact disk checks and valid counterexamples."""
    previous = bytes(32)
    result = bytearray()
    for choice in choices:
        record = b'RLP1' + archive.encode('ascii') + bytes([choice]) + previous
        previous = hashlib.sha256(record).digest()
        result.extend(record + previous)
    return bytes(result)


@contextmanager
def deny_writes(path):
    pin = _winapi.CreateFile(str(path), 0x80000000, 1, 0, 3, 0, 0)
    try:
        yield
    finally:
        _winapi.CloseHandle(pin)


class Overlapped(ctypes.Structure):
    _fields_ = [('internal', ctypes.c_size_t), ('high', ctypes.c_size_t),
                ('offset', wintypes.DWORD), ('offset_high', wintypes.DWORD),
                ('event', wintypes.HANDLE)]


@contextmanager
def hold_next_open(path):
    """Use an NTFS level-1 oplock to pause a real open *inside* Save."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    control = kernel.DeviceIoControl
    control.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                        wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
    pending = Overlapped()
    kernel.CreateEventW.restype = wintypes.HANDLE
    pending.event = kernel.CreateEventW(None, True, False, None)
    assert pending.event, ctypes.get_last_error()
    try:
        handle = _winapi.CreateFile(str(path), 0x80000000, 3, 0, 3, 0x40000000, 0)
        issued = False
        try:
            result = control(handle, 0x90000, None, 0, None, 0, None, ctypes.byref(pending))
            issued = not result and ctypes.get_last_error() == 997  # ERROR_IO_PENDING
            assert issued, ctypes.get_last_error()
            yield lambda: _winapi.WaitForSingleObject(pending.event, 3000) == 0
        finally:
            _winapi.CloseHandle(handle)
            if issued:
                # Do not free the OVERLAPPED while the driver still owns it.
                assert _winapi.WaitForSingleObject(pending.event, 3000) == 0
    finally:
        _winapi.CloseHandle(pending.event)


class Worker:
    def __init__(self, path, role, archive):
        self.mail = queue.Queue()
        self.child = subprocess.Popen(
            [RUN / 'Policy.exe', path, archive, role], cwd=RUN, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        self.last = -1
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        for data in self.child.stdout:
            self.mail.put(data.decode('ascii').strip())
        self.mail.put(None)

    def line(self, command=None):
        if command is not None:
            self.child.stdin.write(command.encode('ascii') + b'\n')
            self.child.stdin.flush()
        raw = self.mail.get(timeout=8)
        assert raw is not None, 'worker stopped unexpectedly'
        return raw

    def state(self, command='status', **expect):
        raw = self.line(command)
        data = json.loads(raw)
        assert set(data) == FIELDS and data['type'] == 'privacy', data
        assert raw == json.dumps(data, separators=(',', ':')), data
        assert data['notice'] in ('ready', 'failed', 'changed', 'cancelled', 'denied'), data
        gen = data['generation']
        assert type(gen) is int and self.last <= gen < 2**53, data
        self.last = gen
        assert all(type(data[k]) is bool for k in ('enabled', 'saved', 'pending', 'canRelax')), data
        if data['canRelax']:
            assert data['enabled'] and not data['pending'] and data['saved'], data
        if not data['saved'] or data['pending'] or data['notice'] == 'failed':
            assert data['enabled'] and not data['canRelax'], data
        for key, value in expect.items():
            assert data[key] == value, (key, value, data)
        return data

    def confirm(self, allow='yes'):
        assert self.line('off') == 'confirm'
        assert self.line(allow) == 'returned'

    def reject(self):
        assert self.line('off') == 'returned', 'unauthorized confirmation'
        self.state('wait', canRelax=False)

    def close(self, crash=False):
        if self.child.stdin.closed:
            return
        if crash:
            self.child.kill()
        with self.child:
            self.child.stdin.close()
            try:
                self.child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.child.kill()
                raise
            self.reader.join(timeout=5)
            assert not self.reader.is_alive()
            assert crash or self.child.returncode == 0
            assert not self.child.stderr.read()


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.work = RUN / ('离线 ' + self._testMethodName)
        self.work.mkdir()
        self.log = self.work / 'privacy' / (ARCHIVE + '.rlp')
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)

    def start(self, role='writer', path=None, archive=ARCHIVE, **expect):
        client = Worker(path or self.work, role, archive)
        self.stack.callback(client.close)
        if role == 'block':
            self.assertEqual(client.line(), 'blocked')
        else:
            client.state(None, **expect)
        return client

    def test_confirm_cancel_restart(self):
        w = self.start(enabled=True, canRelax=True, pending=False, saved=True)
        initial = self.log.read_bytes()
        w.confirm('no')
        w.state('wait', enabled=True, canRelax=True, notice='cancelled')
        self.assertEqual(self.log.read_bytes(), initial)
        w.confirm()
        w.state('wait', enabled=False, saved=True, notice='changed')
        self.assertNotEqual(self.log.read_bytes(), initial)
        w.reject()
        w.close()
        self.start(enabled=True, canRelax=True, saved=True)
        self.assertEqual([p.name for p in self.work.iterdir()], ['privacy'])

    def test_reader_only_then_writer_crash(self):
        r = self.start('reader', enabled=True, saved=False, notice='failed')
        r.reject()
        r.state('on', enabled=True, saved=False)
        self.assertFalse(self.log.exists())
        w = self.start(enabled=True, canRelax=True)
        w.confirm()
        w.state('wait', enabled=False)
        r.state(enabled=False, canRelax=False)
        w.close(crash=True)
        r.state(enabled=True, saved=False, notice='failed')
        self.start(enabled=True, canRelax=True)
        r.state(enabled=True, saved=True, canRelax=False)

    def test_independent_archive_and_workspace(self):
        w = self.start(canRelax=True)
        w.confirm()
        w.state('wait', enabled=False)
        self.start(archive=uuid4().hex, enabled=True, canRelax=True)
        other = RUN / 'other'
        other.mkdir()
        self.start(path=other, enabled=True, canRelax=True)
        w.state(enabled=False)

    def test_tighten_during_native_confirm(self):
        w = self.start(canRelax=True)
        r = self.start('reader', enabled=True, canRelax=False, saved=True)
        r.reject()
        self.assertEqual(w.line('off'), 'confirm')
        before = r.state(pending=True, enabled=True)['generation']
        r.state('on', enabled=True, pending=False, saved=True)
        self.assertGreater(r.last, before)
        self.assertEqual(w.line('yes'), 'returned')
        w.state('wait', enabled=True, pending=False)
        self.assertEqual(r.last, w.last)

    def test_duplicate_prompts(self):
        w = self.start(canRelax=True)
        self.assertEqual(w.line('compete'), '1')
        w.state(enabled=True, pending=False, canRelax=True)

    def test_tighten_during_storage(self):
        w = self.start(canRelax=True)
        r = self.start('reader', saved=True)
        barrier = self.start('block')
        w.confirm()
        w.state(enabled=True, pending=True)
        self.assertEqual(r.line('start'), 'returned')
        w.state(enabled=True, pending=True)
        barrier.close()
        w.state('wait', enabled=True)
        r.state('wait', enabled=True, saved=True, pending=False)
        w.state(enabled=True, canRelax=True)

    def test_tighten_during_real_file_open(self):
        w = self.start(canRelax=True)
        r = self.start('reader', saved=True)
        initial = self.log.stat().st_size
        self.assertEqual(w.line('off'), 'confirm')
        with hold_next_open(self.log) as waiting:
            self.assertEqual(w.line('yes'), 'returned')
            self.assertTrue(waiting())
            r.state(enabled=True, pending=True)
            self.assertEqual(r.line('start'), 'returned')
            w.state(enabled=True, pending=True)
        w.state('wait', enabled=True, notice='denied')
        r.state('wait', enabled=True, pending=False, saved=True)
        w.state(enabled=True, canRelax=True)
        # The first append really did complete. Its obsolete ticket could
        # update the observed hash but could never publish the relaxation.
        history = self.log.read_bytes()
        self.assertEqual(len(history), initial * 3)
        self.assertEqual([history[n * initial + 36] for n in range(3)], [1, 0, 1])

    def test_immediate_tighten_and_reader_death(self):
        w = self.start(canRelax=True)
        r = self.start('reader', saved=True)
        w.confirm()
        w.state('wait', enabled=False)
        barrier = self.start('block')
        self.assertEqual(r.line('start'), 'returned')
        w.state(enabled=True, pending=True)
        r.close(crash=True)
        w.state(enabled=True, saved=False, pending=False)
        barrier.close()
        w.state('on', enabled=True, saved=True, pending=False)

    def disposed_reader(self, damage_marker=False):
        w = self.start(canRelax=True)
        r = self.start('reader', saved=True)
        w.confirm()
        w.state('wait', enabled=False, saved=True)
        r.state(enabled=False, canRelax=False)
        with hold_next_open(self.log) as waiting:
            self.assertEqual(r.line('start'), 'returned')
            self.assertTrue(waiting())
            w.state(enabled=True, pending=True, canRelax=False)
            r.state('dispose', enabled=True, saved=False)
            w.state(enabled=True, pending=False, canRelax=False, saved=False)
            if damage_marker:
                self.log.with_suffix('.rlp.initialized').write_bytes(b'x')
        r.state('wait', enabled=True, canRelax=False, saved=False)
        r.state('on', enabled=True, pending=False, saved=False)
        r.reject()
        w.state(enabled=True, saved=False, canRelax=False)
        self.assertEqual(self.log.read_bytes(), history(1, 0) if damage_marker else history(1, 0, 1))
        return w

    def test_reader_disposed_during_real_append(self):
        # BUG-048: the reader completed a genuine append after its window
        # closed. A retry in the SAME main session must be able to sync.
        w = self.disposed_reader()
        retry = [w.state('on', enabled=True, pending=False) for _ in range(2)]
        self.assertTrue(all(state['saved'] and state['canRelax'] for state in retry), retry)
        self.assertEqual(self.log.read_bytes(), history(1, 0, 1, 1, 1))

    def test_reader_disposed_reject_unknown_bytes(self):
        w = self.disposed_reader()
        expected = history(1, 0, 1)
        for bad in (expected[:-1], history(1), history(1, 0, 0), history(1, 0, 1, 1),
                    history(1, 0, 1, archive='ff'*16), history(1, 0)):
            with self.subTest(digest=hashlib.sha256(bad).hexdigest()[:8]):
                self.log.write_bytes(bad)
                w.state('on', enabled=True, canRelax=False, saved=False)
                self.assertEqual(self.log.read_bytes(), bad)
        self.log.write_bytes(expected)
        w.state('on', enabled=True, saved=True, canRelax=True)

    def test_reader_disposed_failed_append(self):
        w = self.disposed_reader(damage_marker=True)
        self.log.with_suffix('.rlp.initialized').write_bytes(b'')
        # There was no successful read-back. Even a correctly hashed chain
        # with the predicted last choice is not this process's receipt.
        forged = history(1, 0, 1)
        self.log.write_bytes(forged)
        w.state('on', enabled=True, saved=False, canRelax=False)
        self.assertEqual(self.log.read_bytes(), forged)
        self.log.write_bytes(history(1, 0))
        w.state('on', enabled=True, saved=True, canRelax=True)
        self.assertEqual(self.log.read_bytes(), history(1, 0, 1))

    def test_reader_disposed_superseded_and_stale_prompt(self):
        w = self.start(canRelax=True)
        a = self.start('reader', saved=True)
        b = self.start('reader', saved=True)
        self.assertEqual(w.line('off'), 'confirm')
        with hold_next_open(self.log) as waiting:
            self.assertEqual(a.line('start'), 'returned')
            self.assertTrue(waiting())
            a.state('dispose', enabled=True, saved=False)
            self.assertEqual(b.line('start'), 'returned')
            b.state(enabled=True, pending=True)
        a.state('wait', enabled=True, saved=False)
        b.state('wait', enabled=True, saved=True, pending=False)
        self.assertEqual(w.line('yes'), 'returned')
        w.state('wait', enabled=True, saved=True, canRelax=True, notice='denied')
        self.assertEqual(self.log.read_bytes(), history(1, 1, 1))

    def test_kill_reader_during_real_open(self):
        w = self.start(canRelax=True)
        r = self.start('reader', saved=True)
        w.confirm()
        w.state('wait', enabled=False)
        with hold_next_open(self.log) as waiting:
            self.assertEqual(r.line('start'), 'returned')
            self.assertTrue(waiting())
            w.state(enabled=True, pending=True)
            r.close(crash=True)
            w.state(enabled=True, saved=False, canRelax=False)
        self.assertEqual(self.log.read_bytes(), history(1, 0))
        w.state('on', enabled=True, saved=True, canRelax=True)

    def test_disposed_owner_receipt_after_handover(self):
        w = self.start(canRelax=True)
        r = self.start('reader', saved=True)
        self.assertEqual(w.line('off'), 'confirm')
        with hold_next_open(self.log) as waiting:
            self.assertEqual(w.line('yes'), 'returned')
            self.assertTrue(waiting())
            w.state('dispose', enabled=True, saved=False)
            r.state(enabled=True, saved=False)
            successor = Worker(self.work, 'writer', ARCHIVE)
            self.stack.callback(successor.close)
            deadline = time.monotonic() + 3
            while not r.state(enabled=True)['pending']:
                self.assertLess(time.monotonic(), deadline, 'new writer could not take ownership')
                time.sleep(.01)
            w.state('on', enabled=True, saved=False)
        w.state('wait', enabled=True, saved=False)
        successor.state(None, enabled=True, canRelax=True, saved=True)
        r.state(enabled=True, saved=True, pending=False)
        self.assertEqual(self.log.read_bytes(), history(1, 0, 1))

    def test_aborted_confirmation_and_disposal(self):
        w = self.start(canRelax=True)
        w.confirm('throw')
        w.state('wait', enabled=True, pending=False)
        w.state('on', canRelax=True)
        w.confirm('dispose')
        w.state('wait', enabled=True, saved=False, canRelax=False)
        w.state('dispose', enabled=True, saved=False)
        w.reject()
        self.start(enabled=True, saved=True)

    def test_write_denied_and_retry(self):
        w = self.start(canRelax=True)
        r = self.start('reader', saved=True)
        with deny_writes(self.log):
            initial = self.log.read_bytes()
            w.confirm()
            w.state('wait', enabled=True, saved=False, notice='failed')
            self.assertEqual(initial, self.log.read_bytes())
        w.reject()
        r.state('on', enabled=True, saved=True)
        w.confirm()
        w.state('wait', enabled=False)
        with deny_writes(self.log):
            r.state('on', enabled=True, saved=False, notice='failed')
            w.state(enabled=True, saved=False, canRelax=False)
        r.state('on', enabled=True, saved=True)
        w.state(canRelax=True)

    def test_failed_tighten_then_kill(self):
        w = self.start(canRelax=True)
        w.confirm()
        w.state('wait', enabled=False)
        with deny_writes(self.log):
            w.state('on', enabled=True, saved=False, notice='failed')
            w.close(crash=True)
        self.start(enabled=True, canRelax=True, saved=True)

    def test_dispose_during_storage(self):
        w = self.start(canRelax=True)
        r = self.start('reader', saved=True)
        barrier = self.start('block')
        w.confirm()
        r.state(enabled=True, pending=True)
        w.state('dispose', enabled=True, saved=False)
        barrier.close()
        successor = self.start(enabled=True, canRelax=True, saved=True)
        w.state('wait', enabled=True, saved=False)
        successor.state(enabled=True, canRelax=True)
        r.state(enabled=True, saved=True, canRelax=False)

    def test_corrupt_foreign_unknown_and_missing(self):
        w = self.start(canRelax=True)
        initial = self.log.read_bytes()
        w.confirm()
        w.state('wait', enabled=False)
        valid = self.log.read_bytes()
        self.log.write_bytes(initial)
        w.state(enabled=True, saved=False)
        w.close()
        foreign = uuid4().hex
        self.start(archive=foreign, canRelax=True).close()
        wrong = self.log.with_name(foreign + '.rlp').read_bytes()
        future = b'RLP2' + initial[4:-32]
        future += hashlib.sha256(future).digest()
        for data in (b'', valid[:-1], future, wrong, initial*2, b'x' * (4 * 1024 * 1024 + 1)):
            with self.subTest(size=len(data)):
                self.log.write_bytes(data)
                w = self.start(enabled=True, saved=False, canRelax=False)
                w.reject()
                w.state('on', enabled=True, saved=False)
                self.assertEqual(self.log.read_bytes(), data)
                w.close()
        self.log.write_bytes(valid)
        w = self.start(enabled=True, saved=True)
        self.log.rename(self.work / 'held')
        w.state(enabled=True, saved=False)
        w.state('on', enabled=True, saved=False)
        self.assertFalse(self.log.exists())

    def test_missing_after_restart(self):
        self.start(canRelax=True).close()
        self.log.rename(self.work / 'held')
        w = self.start(enabled=True, canRelax=False, saved=False)
        w.reject()
        w.state('on', enabled=True, saved=False)
        self.assertFalse(self.log.exists())

    def test_missing_or_corrupt_marker(self):
        self.start(canRelax=True).close()
        before = self.log.read_bytes()
        marker = self.log.with_suffix('.rlp.initialized')
        marker.write_bytes(b'unexpected')
        self.start(enabled=True, saved=False).close()
        self.assertEqual(marker.read_bytes(), b'unexpected')
        marker.rename(self.work / 'held')
        self.start(enabled=True, saved=False).reject()
        self.assertFalse(marker.exists())
        self.assertEqual(self.log.read_bytes(), before)

    def test_invalid_paths(self):
        for invalid in (r'\\invalid.invalid\no-network', 'x:relative', r'\\?\C:\device'):
            self.start(path=invalid, enabled=True, saved=False, canRelax=False).reject()
        for invalid in ('', 'a'*31, 'A'*32, '../x', ARCHIVE + '\n'):
            self.start(archive=invalid, enabled=True, saved=False).reject()

    @unittest.skipUnless(LINKS, 'run --links in an environment permitting link creation')
    def test_junction(self):
        destination = RUN / 'junction-target'
        destination.mkdir()
        _winapi.CreateJunction(str(destination), str(self.work / 'privacy'))
        self.start(enabled=True, saved=False).reject()
        self.assertEqual(list(destination.iterdir()), [])

    @unittest.skipUnless(LINKS, 'run --links in an environment permitting link creation')
    def test_hard_link(self):
        self.start(canRelax=True).close()
        before = self.log.read_bytes()
        alias = self.work / 'hardlink'
        os.link(self.log, alias)
        w = self.start(enabled=True, saved=False)
        w.state('on', enabled=True, saved=False)
        self.assertEqual(alias.read_bytes(), before)

    def test_competing_tightens(self):
        w = self.start(canRelax=True)
        a, b = self.start('reader'), self.start('reader')
        for _ in range(5):
            w.confirm()
            w.state('wait', enabled=False)
            self.assertEqual(a.line('start'), 'returned')
            self.assertEqual(b.line('start'), 'returned')
            a.state('wait', enabled=True)
            b.state('wait', enabled=True)
            w.state(enabled=True, pending=False, saved=True, canRelax=True)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    sandbox = ROOT / '.local/privacy_state'
    if LINKS:
        sys.argv.remove('--links')
    sandbox.mkdir(parents=True, exist_ok=True)
    RUN = Path(tempfile.mkdtemp(dir=sandbox))
    print(RUN.relative_to(ROOT), flush=True)
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in [*SOURCES, Path(__file__)]}
    report = {'sources': hashes, 'compiled': False}
    try:
        subprocess.run([CSC, '/nologo', '/warnaserror', '/utf8output', '/codepage:65001',
                        '/langversion:5', '/platform:x64', '/out:Policy.exe', *SOURCES],
                       check=True, cwd=RUN, timeout=30)
        report['compiled'] = True
        result = unittest.main(verbosity=2, exit=False).result
        report.update(total=result.testsRun, executed=result.testsRun - len(result.skipped),
                      skipped=[str(case) for case, _ in result.skipped],
                      passed=result.wasSuccessful(),
                      failed=[str(case) for case, _ in result.failures + result.errors])
        raise SystemExit(int(not result.wasSuccessful()))
    finally:
        (RUN / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf8')
