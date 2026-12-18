"""EXP-010. Compile a frozen test service, copy it and test its private pipes without a Python PATH."""
from pathlib import Path
import json
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import threading
import sqlite3

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
WORK=ROOT/'.local/exp010'


def run_test():
    assert __debug__
    WORK.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(dir=WORK))
    print(run.relative_to(ROOT),flush=True)
    build_env=os.environ.copy()
    build_env['PYINSTALLER_CONFIG_DIR']=str(run/'pyinstaller')
    build_env['PYTHONIOENCODING']='utf-8'
    start=time.monotonic()
    with (run/'compiler.log').open('wb') as log:
        cp=subprocess.run([sys.executable,'-m','PyInstaller','--onedir','--console','--noupx','--noconfirm',
                           '--name','CoreProbe','--log-level','WARN',str(HERE/'worker.py')],
                          cwd=run,env=build_env,stdout=log,stderr=log,timeout=120)
    if cp.returncode:
        raise RuntimeError('see scratch compiler.log')
    meta=dict(build_s=round(time.monotonic()-start,3), system=platform.platform(), sessions=[],
              sources={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in HERE.glob('*.py')})
    target=run/'新目录 含空格'/'服务'
    shutil.copytree(run/'dist/CoreProbe',target)
    meta.update(bytes=sum(p.stat().st_size for p in target.rglob('*') if p.is_file()))
    app=target/'CoreProbe.exe'
    meta['exe_sha256']=hashlib.sha256(app.read_bytes()).hexdigest()
    scratch=run/'数据 甲'
    scratch.mkdir()
    (scratch/'allow-scratch').touch()
    os.environ['PROBE_SENTINEL']='synthetic'
    env={k:os.environ[k] for k in ('SystemRoot','WINDIR')}
    env.update(TEMP=str(scratch), TMP=str(scratch), PATH=str(Path(env['WINDIR'])/'System32'))
    expected=hashlib.sha256('本机 🏸'.encode('utf-8')).hexdigest()
    msg={'n':7,'cmd':'store','payload':'本机 🏸'}
    read=dict(msg,cmd='read',payload='')
    for attempt in ('kill','restart','bound','reopen'):
        start=time.monotonic()
        with subprocess.Popen([app],cwd=scratch, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                              stdout=subprocess.PIPE,stdin=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            watchdog=threading.Timer(15,proc.kill)
            watchdog.start()
            try:
                def ask(data):
                    wire=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode('utf8')
                    proc.stdin.write(wire+b'\n')
                    proc.stdin.flush()
                    return json.loads(proc.stdout.readline())
                info=json.loads(proc.stdout.readline())
                assert info['frozen'] is True
                info.update(stage=attempt,init_ms=round(1000*(time.monotonic()-start)))
                if attempt=='kill':
                    assert ask(read)=={'id':7,'digest':None}
                    assert ask(msg)=={'id':7,'created':True,'digest':expected}
                    proc.kill()
                elif attempt=='restart':
                    assert ask(read)=={'id':7,'digest':expected}
                    assert ask(msg)=={'id':7,'created':False,'digest':expected}
                    assert ask(dict(msg,payload='另一条'))=={'error':'conflict'}
                    bad=[b'{',b'\xff',b'{"n":1,"n":2,"cmd":"read","payload":""}',[],
                         dict(msg,n=True),dict(msg,n=0),dict(msg,cmd='other'),dict(msg,extra=0),
                         dict(msg,payload='好'*43),dict(read,payload='unexpected')]
                    for row in bad:assert ask(row)=={'error':'invalid'}
                    assert ask(dict(msg,n=999,payload='a'*128))['created']
                    assert ask(read)['digest']==expected
                elif attempt=='bound':
                    assert ask(b'x'*4096)=={'error':'oversize'}
                else:
                    assert ask(read)['digest']==expected
                proc.stdin.close()
                info['exit']=proc.wait(timeout=5)
                assert not proc.stderr.read() and not proc.stdout.read()
                if attempt=='kill':assert info['exit']!=0
                else:assert info['exit']==(4 if attempt=='bound' else 0)
                meta['sessions'].append(info)
                print(info)
            finally:
                watchdog.cancel()
                if proc.poll() is None:proc.kill()
    db=sqlite3.connect((scratch/'实验索引.sqlite').as_uri()+'?mode=ro',uri=True)
    assert db.execute('pragma integrity_check').fetchall()==[('ok',)]
    assert db.execute('select count(*) from probe').fetchone()[0]==2
    db.close()
    (run/'result.json').write_text(json.dumps(meta,indent=2),encoding='utf8')
    print('PASS EXP-010',meta['bytes'],meta['build_s'])


if __name__=='__main__':
    if not __debug__:raise SystemExit('disable -O')
    run_test()
