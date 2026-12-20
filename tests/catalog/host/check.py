"""TEST-109B1. Compile the isolated host protocol/controller and run deterministic checks."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
SOURCE = ROOT / 'src/desktop'
FILES = [SOURCE / name for name in ('ImportController.cs', 'DesktopProtocol.cs', 'ImportProtocol.cs',
                                     'HistoryProtocol.cs', 'HistoryController.cs')]
FILES += [HERE / 'CatalogTests.cs', Path(__file__).resolve()]
CSC = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


def inputs():
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in FILES}


def main():
    if sys.argv[1:] not in ([], ['--timeout']):
        raise ValueError('no arbitrary test paths')
    area = ROOT / '.local/109b1-host'
    area.mkdir(exist_ok=True)
    if any(x.is_junction() or x.is_symlink() for x in (area, area.parent)):
        raise ValueError('unsafe scratch area')
    run = Path(tempfile.mkdtemp(dir=area))
    print(run.name, flush=True)
    report = dict(inputs=inputs(), timeout=bool(sys.argv[1:]), passed=False)
    try:
        for phase, args in (
            ('build', [CSC, '/nologo', '/platform:x64', '/codepage:65001', '/warnaserror',
                       '/utf8output', '/langversion:5', '/out:CatalogTests.exe', *FILES[:-1]]),
            ('exercise', [run / 'CatalogTests.exe', *sys.argv[1:]]),
        ):
            proc = subprocess.run(args, cwd=run, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                  timeout=65)
            (run / (phase + '.log')).write_bytes(proc.stdout + proc.stderr)
            report[phase] = proc.returncode
            if proc.returncode or proc.stderr:
                raise RuntimeError(phase)
        checks = proc.stdout.decode('ascii').splitlines()
        if not checks or not checks[-1].startswith('checks=') or inputs() != report['inputs']:
            raise ValueError('incomplete run')
        report['checks'] = checks
        report['passed'] = True
        print(', '.join(checks))
    finally:
        raw = (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()
        with (run / 'report.json').open('xb') as f:
            f.write(raw)
        print(sha256(raw).hexdigest())


if __name__ == '__main__':
    main()
