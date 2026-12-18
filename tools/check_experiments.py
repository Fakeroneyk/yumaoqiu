"""D2 experiment suite. Scope and source hashes accompany every run, including failures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
EXP=ROOT/'experiments'
DOC=ROOT/'docs/07-算法实验'
PY=[sys.executable,'-B','-X','utf8']
ISOLATED=[sys.executable,'-I','-B','-S','-X','utf8']


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_set():
    return {p.relative_to(ROOT).as_posix():digest(p) for p in sorted(EXP.glob('exp*/*'))
            if p.suffix in ('.cjs','.py','.cs','.html','.ps1')}


def probe_output(name):
    data=json.loads((DOC/(name+'.json')).read_text(encoding='utf-8'))
    base=EXP/name.lower().replace('-','')
    for f,h in data['sources'].items():
        if digest(base/f)!=h:
            raise ValueError(f'Run new binary probe for {name} before accepting {f}')
    if name=='EXP-004':
        if data['real_ranges']!=6 or [r['stage'] for r in data['sessions']]!=['cold','warm','hevc','preview']:
            raise ValueError(name)
        for r in data['sessions']:
            if int(r['external'])!=0 or int(r['rejected'])!=1 or not int(r['range']):
                raise ValueError('Unexpected route or missing media')
            if r['stage']=='hevc' and r['status']=='error:media_4':
                continue
            if r['status']!='pass' or abs(float(r['seek'])-2.371)>.034:
                raise ValueError('Playback failed')
    elif name=='EXP-010':
        if [(r['stage'],r['exit']) for r in data['sessions']]!=[('kill',1),('restart',0),('bound',4),('reopen',0)]:
            raise ValueError(name)
    return digest(DOC/(name+'.json'))


def run():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--local-evidence',action='store_true',help='replay EXP-007 observations, no new media reads')
    cli.add_argument('--package',action='store_true',help='rebuild frozen service in a fresh scratch folder')
    cli.add_argument('--desktop',action='store_true',help='launch hidden GUI probe and check bounded reads on the six sources')
    args=cli.parse_args()
    if sys.platform!='win32' or not __debug__:
        raise SystemExit('Windows and Python assertions required')
    work=ROOT/'.local/experiment-runs'
    work.mkdir(exist_ok=True,parents=True)
    directory=Path(tempfile.mkdtemp(dir=work))
    print(directory.relative_to(ROOT),flush=True)
    evidence=dict(source=source_set(), runner=digest(Path(__file__)), flags=vars(args), checks=[], status='running')
    evidence['existing_reports']={name:probe_output(name) for name in ['EXP-004','EXP-010']}
    for f in EXP.glob('exp*/*.py'):
        compile(f.read_bytes(),f.name,'exec')
    scripts=[
        ('storage', [*PY,'experiments/exp005/test_probe.py']),
        ('transport', [*ISOLATED,'experiments/exp006/run.py']),
        ('cancellation', [*ISOLATED,'experiments/exp006/run.py','--with-races']),
        ('revocation', [*ISOLATED,'experiments/exp006/independent.py']),
        ('vision', ['node','experiments/exp007/checks.cjs']),
        ('time', [*PY,'experiments/exp008/test_timebase.py','-v']),
        ('synthetic-media', [*PY,'experiments/exp008/probe.py']),
        ('metrics', [*PY,'experiments/exp009/test_metrics.py']),
        ('metric-boundaries', [*PY,'experiments/exp009/independent.py']),
        ('metric-event-identity', [*PY,'-X','dev','-W','error','experiments/exp009/qa_boundaries.py']),
    ]
    if args.local_evidence:
        for key,sha in [('tmprrfr40_l','d3be8216360c9b66bfc2b00739735e4d1dcd9a02e01eb40e094f60f0aa49c207'),
                        ('tmpli64vqwz','cc5864ed5b042e9abc1d757396258ff8a840aeff3a277d313b91f12b3c153529')]:
            if digest(ROOT/'.local'/'exp008'/key/'result.json')!=sha:
                raise ValueError('Original EXP-008 report mismatch')
            evidence['existing_reports']['EXP-008-'+key]=sha
        scripts.extend([
            ('aggregate', ['node','experiments/exp007/aggregate.cjs','run-1797616381835851000']),
            ('comparison', ['node','experiments/exp007/checks.cjs','run-1797616381835851000','run-1797616652622037500'])
        ])
    if args.package:
        scripts.append(('package', [*PY,'experiments/exp010/test_package.py']))
    if args.desktop:
        scripts.append(('desktop', [*PY,'experiments/exp004/probe.py']))
    def persist():
        staging=directory/'next.tmp'
        staging.write_text(json.dumps(evidence,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
        os.replace(staging,directory/'result.json')
    persist()
    for key,cmd in scripts:
        path=directory/(key+'.log')
        started=time.monotonic()
        with path.open('xb') as log:
            try:
                code=subprocess.run(cmd,cwd=ROOT,timeout=240,stdout=log,stderr=subprocess.STDOUT).returncode
            except subprocess.TimeoutExpired:
                code='timeout'
            except OSError as exc:
                code=type(exc).__name__
        evidence['checks'].append(dict(key=key,exit=code,sha256=digest(path),elapsed_s=round(time.monotonic()-started,3)))
        print(key,code,flush=True)
        persist()
    errors=[item['key'] for item in evidence['checks'] if item['exit']!=0]
    if source_set()!=evidence['source']:
        errors.append('source changed')
    evidence['errors']=errors
    evidence['status']='failed' if errors else 'pass'
    persist()
    print(evidence['status'],errors)
    return int(bool(errors))


if __name__=='__main__':
    sys.exit(run())
