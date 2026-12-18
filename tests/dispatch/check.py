"""Compile production dispatch controls and memory-only isolated transport tests."""
import hashlib
import json
import mmap
import os
from pathlib import Path
import queue
import struct
import subprocess
import tempfile
import threading
import time
import _winapi

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / 'tests/dispatch'
CSC = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
DESKTOP = ROOT / 'src/desktop'
PRIVACY = sorted(DESKTOP.glob('Privacy*.cs'))
PRODUCTION = PRIVACY + sorted(DESKTOP.glob('Send*.cs'))
READER = ROOT / 'tests/privacy/PolicyFixture.cs'
TESTS = [*sorted(HERE.glob('*.cs')), Path(__file__), READER]
CASES = [('invalid',), ('success',), ('before',), ('late',)]
CASES.extend([('short',), ('startup', 'Resolve', '0'), ('stalled', 'Handshake', '0'), ('corrupt', 'Connect', '0'),
              ('corrupt', 'Writable', '0'), ('corrupt', 'Writable', '17')])
for stage in ('Resolve', 'Connect', 'Handshake', 'Writable', 'Reply'):
    for action in ('reader', 'cancel', 'switch'):
        CASES.append((action, stage, '0'))
for action in ('owner', 'reader', 'cancel', 'reopen', 'expire', 'off', 'dispose',
               'disconnect', 'switch', 'kill-child', 'kill-parent'):
    CASES.append((action, 'Writable', '17'))
for action in ('owner', 'reopen', 'expire', 'off', 'dispose', 'kill-parent'):
    CASES.append((action, 'Writable', '0'))
for first in ('policy', 'outcome', 'cancel', 'accept', 'worker'):
    CASES.append(('abandon', first, '0'))
CASES.extend([('abandon', 'worker', '17'), ('binding-corrupt', 'Writable', '0'),
              ('binding-corrupt', 'Writable', '17'), ('kill-parent-stalled', 'Handshake', '0'),
              ('kill-parent-startup', 'Resolve', '0')])


def parent_loss(cmd, work, result):
    with subprocess.Popen(cmd, cwd=work, creationflags=subprocess.CREATE_NO_WINDOW,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as host:
        try:
            line = queue.Queue()
            threading.Thread(target=lambda: line.put(host.stdout.readline()), daemon=True).start()
            name, source = line.get(timeout=5).decode('ascii').strip().split()
            assert name.startswith('Local\\RallyLens.Test.')
            with mmap.mmap(-1, 65536 + 256, tagname=name, access=mmap.ACCESS_READ) as target:
                # Hold only SYNCHRONIZE rights to the exact child of this
                # temporary host. A killed process need not run its epilogue.
                child = _winapi.DuplicateHandle(int(host._handle), int(source),
                                                _winapi.GetCurrentProcess(), 0x100000, False, 0)
                try:
                    assert _winapi.WaitForSingleObject(child, 0) == 258
                    start = time.perf_counter_ns()
                    host.kill()
                    host.wait(timeout=5)
                    exited = _winapi.WaitForSingleObject(child, 2000) == 0
                    if not exited:
                        # Observe delayed shutdown too, without changing the verdict.
                        _winapi.WaitForSingleObject(child, 5000)
                    result['elapsed_ms'] = round((time.perf_counter_ns() - start) / 1_000_000, 3)
                    result['residual'] = int(_winapi.WaitForSingleObject(child, 0) != 0)
                    result['bytes'] = struct.unpack_from('<i', target, 12)[0]
                    assert result['bytes'] == int(cmd[-1]) and not result['residual']
                    return exited
                finally:
                    _winapi.CloseHandle(child)
        finally:
            if host.poll() is None:
                host.kill()
            assert not host.stderr.read()


def run():
    if not __debug__:
        raise RuntimeError('assertions required')
    base = ROOT / '.local/dispatch'
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base))
    print(folder.relative_to(ROOT), flush=True)
    report = {'sources': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in [*TESTS, *PRODUCTION]}, 'results': [], 'ok': False}
    try:
        for file, sources in [('Reader', [*PRIVACY, READER]), ('Worker', [*PRODUCTION,
                               HERE / 'Worker.cs', HERE / 'MemorySink.cs']),
                              ('Host', [*PRODUCTION, HERE / 'LeaseTests.cs', HERE / 'MemorySink.cs'])]:
            subprocess.run([CSC, '/nologo', '/warnaserror', '/utf8output', '/langversion:5',
                            '/codepage:65001', '/platform:x64', '/out:'+file+'.exe', *sources],
                           cwd=folder, timeout=25, check=True)
        for index, args in enumerate(CASES):
            work = folder / ('case-' + str(index))
            work.mkdir()
            command = [folder / 'Host.exe', *args]
            result = {'case': ' '.join(args), 'passed': False}
            report['results'].append(result)
            if args[0].startswith('kill-parent'):
                result['passed'] = parent_loss(command, work, result)
                if not result['passed']:
                    print('FAIL', args, 'child lingered', flush=True)
            else:
                output = subprocess.run(command, cwd=work, timeout=15, capture_output=True,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                result['passed'] = output.returncode == 0 and not output.stderr
                if result['passed']:
                    result['checks'] = int(output.stdout)
                else:
                    print('FAIL', args, output.stderr.decode('ascii', 'replace')[:120], flush=True)
        report['ok'] = all(case['passed'] for case in report['results'])
        assert report['ok']
        print('PASS', len(CASES), 'cases', flush=True)
    finally:
        (folder/'result.json').write_text(json.dumps(report, indent=2), encoding='utf8')


if __name__ == '__main__':
    run()
