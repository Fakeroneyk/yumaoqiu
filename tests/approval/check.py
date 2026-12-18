"""Test approval controls in isolation and, with --window, with the real policy and lease."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HOST = ROOT / 'src/desktop'
CSC = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--window', action='store_true')
    args = parser.parse_args()
    scratch = ROOT / '.local/approval'
    scratch.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=scratch))
    print(run.relative_to(ROOT), flush=True)
    sources = [HOST/'ApprovalBroker.cs', HOST/'ApprovalConfirmation.cs', HOST/'CoachRequest.cs']
    policy = [*sorted(HOST.glob('Privacy*.cs')), *sorted(HOST.glob('Send*.cs'))]
    inputs = [*sources, HOST/'ApprovalTime.cs', *sorted(HERE.glob('*.cs')), Path(__file__).resolve()]
    if args.window:
        inputs.extend(policy)

    def hashes():
        return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in inputs}

    evidence = dict(sources=hashes(), window=args.window, checks={}, status='failed')

    def exercise(name, clock, *tests):
        command = [CSC, '/nologo', '/platform:x64', '/codepage:65001', '/warnaserror', '/utf8output',
                   '/langversion:5', '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll',
                   '/out:'+name+'.exe', *sources, clock, *tests]
        subprocess.run(command, cwd=run, check=True, timeout=30)
        result = subprocess.run([run/(name+'.exe')], cwd=run, timeout=30, capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode != 0 or result.stderr:
            print(result.stderr.decode('utf-8', 'replace'))
            raise SystemExit(name + ' failed')
        status, count = result.stdout.decode('ascii').split()
        if status != 'OK' or int(count) < 1:
            raise SystemExit(name + ' missing checks')
        print(name, status, count, flush=True)
        evidence['checks'][name] = int(count)

    try:
        fixture = HERE/'Dependencies.cs'
        exercise('Unit', HOST/'ApprovalTime.cs', fixture, HERE/'Unit.cs')
        exercise('Expiry', HERE/'TestClock.cs', fixture, HERE/'Expiry.cs')
        if args.window:
            exercise('Window', HOST/'ApprovalTime.cs', fixture, HERE/'Window.cs')
            exercise('NativePolicy', HOST/'ApprovalTime.cs', *policy, HERE/'NativePolicy.cs')
        if evidence['sources'] != hashes():
            raise SystemExit('sources changed during test')
        evidence['status'] = 'pass'
    finally:
        (run/'result.json').write_text(json.dumps(evidence, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()
