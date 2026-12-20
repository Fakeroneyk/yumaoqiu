"""TEST-109B2. Compile the isolated host protocol/controller and run deterministic checks."""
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
HOST = [SOURCE / name for name in ('ImportController.cs', 'DesktopProtocol.cs', 'ImportProtocol.cs',
                                     'HistoryProtocol.cs', 'HistoryController.cs')]
TEST = HERE / 'SourceTests.cs'
CATALOG = ROOT / 'tests/catalog/host/CatalogTests.cs'
CSC = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


def inputs(catalog):
    files = [*HOST, SOURCE / 'StudioWindow.cs', TEST, Path(__file__).resolve()]
    if catalog:
        files.append(CATALOG)
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in files}


def main():
    if sys.argv[1:] not in ([], ['--catalog-timeout']):
        raise ValueError('no arbitrary test paths')
    area = ROOT / '.local/109b2-host'
    area.mkdir(exist_ok=True)
    if any(x.is_junction() or x.is_symlink() for x in (area, area.parent)):
        raise ValueError('unsafe scratch area')
    run = Path(tempfile.mkdtemp(dir=area))
    print(run.name, flush=True)
    catalog = bool(sys.argv[1:])
    report = dict(inputs=inputs(catalog), passed=False)

    def exercise(suite, prefix='', options=()):
        out = suite.stem + '.exe'
        for phase, args in (
            ('build', [CSC, '/nologo', '/platform:x64', '/codepage:65001', '/warnaserror',
                       '/utf8output', '/langversion:5', '/out:' + out, *HOST, suite]),
            ('exercise', [run / out, *options]),
        ):
            proc = subprocess.run(args, cwd=run, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                  timeout=65)
            (run / (prefix + phase + '.log')).write_bytes(proc.stdout + proc.stderr)
            report[prefix + phase] = proc.returncode
            if proc.returncode or proc.stderr:
                raise RuntimeError(prefix + phase)
        checks = proc.stdout.decode('ascii').splitlines()
        if not checks or not checks[-1].startswith('checks='):
            raise ValueError('incomplete run')
        report[prefix + 'checks'] = checks
        print(', '.join(checks), flush=True)

    try:
        exercise(TEST)
        if catalog:
            exercise(CATALOG, 'catalog_', ('--timeout',))
        if inputs(catalog) != report['inputs']:
            raise ValueError('inputs changed')
        gate = ('if (ready && imports != null && (requestDeadline == 0 || '
                'DesktopProtocol.AllowedDuringRequest(message, imports.SourceRunning))) imports.Handle(message);')
        window = (SOURCE / 'StudioWindow.cs').read_text(encoding='utf8')
        if ' '.join(window.split()).count(gate) != 1:
            raise ValueError('unexpected window request gate')
        report['window_gate_static'] = True
        report['passed'] = True
    finally:
        raw = (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()
        with (run / 'report.json').open('xb') as f:
            f.write(raw)
        print(sha256(raw).hexdigest())


if __name__ == '__main__':
    main()
