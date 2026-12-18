"""Controlled TEST-106b composition. No live service or connection is involved."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HOST = ROOT/'src/desktop'
CSC = Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
DISPATCH = ROOT/'tests/dispatch'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked_bundle(args):
    sys.path.insert(0,str(ROOT/'tools'))
    from measure_startup import target,preflight
    from test_m0 import sources
    build, pin = target(args)
    bundle = ROOT/'out/app'/build
    meta = preflight(bundle,pin)
    assert meta['sources'] == sources()
    return bundle/'RallyLens.exe', meta['files']['RallyLens.exe']


def run(args):
    if not __debug__:
        raise RuntimeError('assertions required')
    native = checked_bundle(args) if args else None
    scratch = ROOT/'.local/requests'
    scratch.mkdir(exist_ok=True,parents=True)
    folder = Path(tempfile.mkdtemp(dir=scratch, prefix='native-' if native else 'chain-'))
    print(folder.relative_to(ROOT),flush=True)
    dispatch = [*sorted(HOST.glob('Privacy*.cs')), *sorted(HOST.glob('Send*.cs')), DISPATCH/'MemorySink.cs']
    worker = [*dispatch,DISPATCH/'Worker.cs']
    if native:
        app = [*dispatch,HERE/'Native.cs']
    else:
        app = [*dispatch, HOST/'CoachRequest.cs',*sorted(HOST.glob('Approval*.cs')),HERE/'Flow.cs',HERE/'Overlap.cs']
    inputs = sorted(set(worker + app + [Path(__file__)]))
    sources = {p.relative_to(ROOT).as_posix():digest(p) for p in inputs}
    evidence = dict(status='running',sources=sources)
    if native:
        evidence.update(entry=native[1],build=native[0].parent.name)
    try:
        for name,files in [('Worker',worker),('Flow',app)]:
            subprocess.run([CSC,'/nologo','/warnaserror','/utf8output','/langversion:5','/codepage:65001',
                            '/platform:x64','/r:System.Drawing.dll','/r:System.Windows.Forms.dll',
                            '/out:'+name+'.exe',*files],cwd=folder,check=True,timeout=30)
        env = {k:os.environ[k] for k in ('SystemRoot','WINDIR')}
        env.update(TEMP=str(folder), TMP=str(folder), PATH=str(Path(env['WINDIR'])/'System32'),
                   RL_TEST_PARENT_ONLY='synthetic')
        command = [folder/'Flow.exe']
        if native:
            command.append(native[0])
        out = subprocess.run(command,env=env,cwd=folder,timeout=80,capture_output=True,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        lines = out.stdout.decode('ascii','replace').splitlines()
        evidence.update(exit=out.returncode,reported=lines)
        if out.stderr or out.returncode:
            print(out.stderr.decode('ascii','replace'))
            raise SystemExit('assembly chain failed')
        assert sources == {p.relative_to(ROOT).as_posix():digest(p) for p in inputs}
        assert lines[-1].startswith('PASS ') and int(lines[-1].split()[-1]) > 0
        if native:
            assert lines[:-1] == ['cancel denied','revoke denied','allow received=362','partial received=17']
            assert native == checked_bundle(args)
            print('Native preview, cancel, revoke, exact reception, partial reception and replay.',lines[-1])
            evidence.update(status='pass')
            return
        messages = {}
        for line in lines[:-1]:
            case, number = line.split(' received=')
            assert case not in messages
            messages[case] = int(number)
        assert len(messages) == 40 and messages['complete'] > 17
        for reason in ('viewer','owner','cancel','service'):
            for phase in ('Resolve','Connect','Handshake','Writable'):
                assert messages[f'{reason}-{phase}-0'] == 0
            size = messages['complete']
            assert messages[f'{reason}-Reply-{size}'] == size
        for reason in ('viewer','owner','cancel','service','target','exit','disconnect'):
            assert messages[f'{reason}-Writable-17'] == 17
        for prefix in (0,17):
            assert messages[f'dispose-race-{prefix}'] == prefix
        for action in ('swap-cancel','swap-exit','revoke','reject','close'):
            for prefix in (0,17):
                assert messages[f'overlap-{action}-{prefix}']==prefix
        print('1 complete, 16 stopped before writing, 7 partial, 4 late replies dropped, 10 overlaps, 2 disposal races.',lines[-1])
        evidence.update(status='pass',received=messages)
    finally:
        if evidence['status']=='running':
            evidence['status']='failed'
        (folder/'result.json').write_text(json.dumps(evidence,indent=2)+'\n',encoding='utf8')


if __name__ == '__main__':
    run(sys.argv[1:])
