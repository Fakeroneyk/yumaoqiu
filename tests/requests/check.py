"""TEST-106B. Compile the real immutable request class without any transport."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
CSC = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
SOURCES = [ROOT/'src/desktop/CoachRequest.cs', ROOT/'tests/requests/RequestTests.cs']


def fields(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError('duplicate field')
    return dict(pairs)


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    folder = ROOT/'.local/requests'
    folder.mkdir(exist_ok=True, parents=True)
    run = Path(tempfile.mkdtemp(dir=folder))
    print(run.relative_to(ROOT), flush=True)
    subprocess.run([CSC,'/nologo','/utf8output','/platform:x64','/warnaserror','/langversion:5',
                    '/codepage:65001','/out:Checks.exe',*SOURCES],cwd=run,check=True,timeout=30)
    output = subprocess.run([run/'Checks.exe'],cwd=run, capture_output=True,timeout=20,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if output.returncode:
        print(output.stderr.decode('utf8','replace'))
        output.check_returncode()
    assert not output.stderr
    encoded, count = output.stdout.splitlines()
    assert int(count) >= 185
    data = base64.b64decode(encoded, validate=True)
    assert len(data) == 362 and not data.startswith(b'\xef\xbb\xbf')
    assert hashlib.sha256(data).hexdigest() == 'ffebc588f82053df40f6d0e22cf5d58155bfb55705e28f3c976116dbfd99a5db'
    body = json.loads(data.decode('utf8'),object_pairs_hook=fields)
    assert set(body) == {'model','stream','max_tokens','messages'}
    assert body['stream'] is False and body['max_tokens'] == 128 and body['model'] == 'local-evaluation-1'
    msg, = body['messages']
    assert set(msg) == {'role','content'} and msg['role'] == 'user'
    assert '虚构' in msg['content'] and msg['content'].count('E1') == msg['content'].count('E2') == 1
    assert 'E3' not in msg['content'] and '吊上网' in msg['content']
    result = {'sources':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in SOURCES + [Path(__file__)]},
              'bytes':len(data),'wire':hashlib.sha256(data).hexdigest(),'checks':int(count),'json':True}
    (run/'result.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(result['checks'],'checks, serialized message verified')


if __name__ == '__main__':
    main()
