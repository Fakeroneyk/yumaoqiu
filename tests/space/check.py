"""109A capacity cross-check using synthetic MP4 and a simulated free-space budget."""
import base64
from contextlib import chdir, closing
import hashlib
import json
from pathlib import Path
import struct
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
sys.path.insert(0, str(ROOT/'src/core'))
import rl_archive as archive
import rl_imports as service
import rl_ingest as ingest
import rl_media as media

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def jsonout(data):
    return json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(',',':'))

MiB = 1<<20
size = 96 * MiB
reserve = 256 * 1024
cut = 64 * MiB
assert ingest._BLOCK == 4*MiB
node = Path(shutil.which('node.exe'))
assert node.exists()
sys.path.insert(0, str(ROOT/'tools'))
from test_m0 import sources
from bundle_check import verify_bundle
if not __debug__:
    raise RuntimeError('assertions required')
key=(ROOT/'out/app/current').read_text('ascii').strip()
assert len(key)==12 and all(c in '0123456789abcdef' for c in key)
bundle=ROOT/'out/app'/key
metadata=verify_bundle(bundle)
assert metadata['build']==key and metadata['sources']==sources()
media._BIN = bundle/'core/media'
ui = ROOT/'src/ui/app.js'
inputs = [ui,*(ROOT/'src/core'/('rl_'+name+'.py') for name in (
          'imports','ingest','archive','wire','library','media','files')),
          ROOT/'src/desktop/ImportController.cs',BASE/'ui.cjs',Path(__file__).resolve()]
hashes = {p.name:sha(p) for p in inputs}
local=ROOT/'.local/space-regression'
local.mkdir(exist_ok=True, parents=True)
run = Path(tempfile.mkdtemp(dir=local,prefix='run-'))
print(run.name,flush=True)
report = next(p for p in (ROOT/'.local/media-tests').glob('EXP-011-*/verified.json')
              if sha(p)=='614cf24f83f9a0384efb3bbe0f9663f3b82b054ae9ee11987050581ed1e8eaec')
synthetic = report.parent/json.loads(report.read_bytes())['cases']['a']['path']
assert sha(synthetic) == 'b0f54438b176b6795b97b9b36f02a271d220e2be19fcfa8555878768109a50d5'
source = run/'source.mp4'
with source.open('xb') as f:
    f.write(synthetic.read_bytes())
    f.write(struct.pack('>I4s',size-f.tell(),b'free'))
    while f.tell()<size:
        f.write(bytes(min(MiB,size-f.tell())))
source_sha=sha(source)
result = {'build':key,'manifest':sha(bundle/'bundle.json'),'synthetic_sha256':source_sha,'inputs':hashes,'steps':[]}
def trial(case,work,budget,want,interrupt=False):
    work.mkdir(exist_ok=True)
    with chdir(work), closing(archive.Archive()) as a, closing(service.ImportSession(a)) as s:
        rev,status=a.status()
        assert rev==status['recordings']==0 and not status['readOnly']
        key=uuid4().hex
        op=uuid4().hex
        def request(name,body,id=None):
            raw=jsonout(dict(v=1,op='library.'+name,id=id or uuid4().hex,rev=rev,archive=status['archive'],body=body)).encode('utf8')
            return s.handle(service.parse(raw))
        def nbytes():
            return sum(p.stat().st_size for p in work.glob('staging/*/*.part'))
        before = nbytes()
        assert before == (cut if case.startswith('retry-') else 0)
        space = [budget]
        progress = []
        orig=s._progress
        def observe(phase,done,total):
            orig(phase,done,total)
            progress.append([phase,done,total])
            if phase=='copy':
                space[0]=budget-(done-before)
                if interrupt and done==cut:
                    assert request('cancel',dict(operation=op))['ok']
        s._progress=observe
        with patch.object(ingest,'_available',lambda:space[0]):
            grant = request('prepare',dict(path=base64.b64encode(str(source).encode('utf8')).decode('ascii')),key)
            assert grant['ok'],grant.get('hint')
            data=grant['result']
            assert (data['size'],data['free'])==(size,budget)
            ui_state=json.loads(subprocess.check_output(
                [node,BASE/'ui.cjs',ui],input=jsonout(data).encode(),timeout=10,creationflags=subprocess.CREATE_NO_WINDOW))
            assert data['copyBytes']==size-before
            assert ui_state['disabled']==(budget-reserve<size-before)
            if before:
                assert '核验' in ui_state['message'] and '32 MiB' in ui_state['message']
            if budget==size-before+reserve-1:
                assert ui_state['disabled']
            # Probe core independently, even for a disabled UI control.
            reply = request('import',dict(selection=key,mode='managed',player=None),op)
            assert reply['ok']
            assert s.wait(45)
            final = request('progress',dict(operation=op))
            state = final['result']['state'] if final['ok'] else final['error']
            assert state==want,(state,want)
            assert ['probe',0,0] in progress
            assert [r for r in progress if r[0]=='waiting']==[['waiting',0,0]]*3  # ImportSession and two stability intervals
            assert all(r[0]!='retry' for r in progress)
            if want=='added':
                assert final['result']['fingerprint']==source_sha
                assert final['result']['mode']=='managed'
                checked = [x[1] for x in progress if x[0]=='verify']
                assert checked[:before//ingest._BLOCK] == list(range(ingest._BLOCK,before+1,ingest._BLOCK))
                assert [x[1] for x in progress if x[0]=='copy']==list(range(before+ingest._BLOCK,size+1,ingest._BLOCK))
                assert sha(work/'archive/videos'/source_sha/'source.mp4')==source_sha
            elif want=='cancelled':
                assert nbytes()==cut
            elif want=='NO_SPACE':
                assert nbytes()==before and final['hint']=='space'
            else:
                raise ValueError(want)
    with chdir(work), closing(archive.Archive()) as reopen:
        v,info=reopen.status()
        assert v==info['recordings']==int(want=='added')
    record={'case':case,'copyBytes':data['copyBytes'],'free':budget,'before':before,'ui':ui_state,'state':state,
            'reopened':info['recordings'],'copied':sum(ingest._BLOCK for p,_,_ in progress if p=='copy'),
            'last_part_size':nbytes(),'progress':progress}
    (run/(case+'.json')).write_text(jsonout(record),encoding='utf8')
    record['evidence_sha256']=sha(run/(case+'.json'))
    del record['progress']
    print(jsonout(record),flush=True)
    result['steps'].append(record)
    assert sha(source)==source_sha
    return ui_state['disabled']
resume=run/'resume'
fresh=run/'fresh'
assert not trial('interrupted',resume,150*MiB,'cancelled',True)
assert trial('retry-one-short',resume,size-cut+reserve-1,'NO_SPACE')
assert not trial('retry-48',resume,48*MiB,'added')
assert trial('new-48',fresh,48*MiB,'NO_SPACE')
assert trial('new-size',fresh,size,'NO_SPACE')
assert trial('new-one-short',fresh,size+reserve-1,'NO_SPACE')
assert not trial('new-exact',fresh,size+reserve,'added')
assert all(sha(f)==hashes[f.name] for f in inputs)
assert verify_bundle(bundle)==metadata and metadata['sources']==sources()
report=run/'report.json'
report.write_text(jsonout(result),encoding='utf8')
print('BUG-089 regression passed',sha(report))
