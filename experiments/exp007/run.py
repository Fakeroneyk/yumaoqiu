"""Offline EXP-007 paired source observation. No network, no browser, no frame files."""
import argparse
import concurrent.futures as futures
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import threading
import time

import psutil

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
MEDIA=ROOT/'实验视频'
LOCAL=ROOT/'.local'
OUT=LOCAL/'exp007'
SOURCES=[HERE/'run.py', HERE/'worker.cjs', HERE/'geometry.cjs']
FREQUENCY=60000/1001


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src,'sha256').hexdigest()


def save(path,item):
    tmp=path.with_suffix('.part')
    tmp.write_text(json.dumps(item,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf8')
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def check(ok,label):
    if not ok:
        raise ValueError(label)


def plan(key,source):
    path=MEDIA/source['name']
    audit=read(LOCAL/'media'/f'{key}.json')
    prior=read(LOCAL/'vision'/f'{key}.json')
    check(path.resolve().parent==MEDIA.resolve() and not path.is_symlink(),'source location')
    check(source==audit['source'] and audit['decode']['passed'],'EXP-001 state')
    source_digest=hashlib.sha256(json.dumps(source,sort_keys=True).encode()).hexdigest()
    check(source_digest==prior['sourceId'],'EXP-002 source version')
    check(digest(path)==audit['sha256'],'source hash mismatch')
    meta=sp.run(['ffprobe','-v','error','-select_streams','v:0','-show_entries',
                 'stream=index,start_pts,time_base,r_frame_rate,avg_frame_rate,pix_fmt',
                 '-of','json',path],capture_output=True,timeout=20)
    check(meta.returncode==0,'ffprobe')
    stream=json.loads(meta.stdout)['streams'][0]
    check(stream['index']==stream['start_pts']==0 and stream['time_base']=='1/60000' and
          stream['r_frame_rate']==stream['avg_frame_rate']=='60000/1001' and
          stream['pix_fmt']=='yuv420p10le','this experiment requires the six EXP-001 source streams')
    check(len(prior['windows'])==9,'missing windows')
    for i,w in enumerate(prior['windows']):
        ts=w['times']
        check(len(ts)==9 and all(abs(t-(w['start']+(j+.22)*6/9))<=.0011
                                 for j,t in enumerate(ts)),'EXP-002 timestamps')
        yield (key,i,path,source,ts)


def decode(request):
    key,i,path,source,ts=request
    start=time.monotonic()
    pts=[round(t*FREQUENCY)*1001 for t in ts]
    # Select before download/conversion, using original PTS. No timestamps inferred from seek position.
    vf=("select='"+'+'.join(f'eq(pts,{pt})' for pt in pts)+"',hwdownload,format=p010le,"
        "showinfo,scale=640:384:flags=area,format=rgba")
    cmd=['ffmpeg','-nostdin','-hide_banner','-loglevel','info','-xerror','-copyts',
         '-hwaccel','cuda','-hwaccel_output_format','cuda','-ss',f'{ts[0]-.2:.6f}',
         '-i',path,'-map','0:v:0','-vf',vf,'-fps_mode','passthrough','-frames:v','9',
         '-an','-c:v','rawvideo','-f','rawvideo','pipe:1']
    out=sp.run(cmd,capture_output=True,timeout=45)
    check(out.returncode==0 and len(out.stdout)==9*640*384*4,'source decode')
    actual=[int(k) for k in re.findall(rb'showinfo[^\r\n]+\bn:\s*\d+\s+pts:\s*(\d+)',out.stderr)]
    check(pts==actual,'frame PTS mismatch')
    check(path.stat().st_mtime_ns==source['mtime'] and path.stat().st_size==source['size'],'source changed')
    return out.stdout, dict(key=key,index=i,targets=ts,pts=actual,decodeSec=time.monotonic()-start)


class Monitor:
    def __init__(self,node):
        self.root=psutil.Process()
        self.node=psutil.Process(node.pid)
        self.peak=self.worker_peak=0
        self.vram=[]
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self.measure,daemon=True)

    def measure(self):
        last=-10
        while not self.stop.is_set():
            rss=0
            for p in [self.root,*self.root.children(recursive=True)]:
                try:
                    amount=p.memory_info().rss
                    rss+=amount
                    if p.pid==self.node.pid:
                        self.worker_peak=max(self.worker_peak,amount)
                except psutil.Error:
                    continue
            self.peak=max(self.peak,rss)
            if time.monotonic()-last>=1:
                last=time.monotonic()
                try:
                    self.vram.append(int(sp.check_output(['nvidia-smi','--id=0','--query-gpu=memory.used',
                                                            '--format=csv,noheader,nounits'],timeout=3)))
                except (OSError,sp.SubprocessError,ValueError):
                    pass
            self.stop.wait(.25)

    def close(self):
        self.stop.set()
        self.thread.join()
        return dict(workerRssPeak=self.worker_peak,treeRssPeak=self.peak,
                    boardStartMiB=self.vram[0] if self.vram else None,
                    boardPeakMiB=max(self.vram,default=None),gpuSamples=len(self.vram))


def consume(proc,buffer=None):
    if buffer is not None:
        proc.stdin.write(buffer)
        proc.stdin.flush()
    line=proc.stdout.readline()
    check(line and len(line)<8*1024*1024,'worker reply missing')
    return json.loads(line)


def main(run,keys):
    run.mkdir(parents=True)
    manifest=read(LOCAL/'media/manifest.json')
    script={f.name:digest(f) for f in SOURCES}
    version=sp.check_output(['ffmpeg','-version']).splitlines()[0].decode()
    status=dict(code=script,keys=keys,python=sys.version.split()[0],psutil=psutil.__version__,
                ffmpeg=version,windows=[],experiment='EXP-007',complete=False)
    save(run/'run.json',status)
    # Read original files only for integrity and exact selected frames. Time integrity separately.
    begin=time.monotonic()
    jobs=[record for key in keys for record in plan(key,manifest[key])]
    status['verifySeconds']=time.monotonic()-begin
    print('source identities OK, planned windows',len(jobs),flush=True)
    begin=time.monotonic()
    env={k:v for k,v in os.environ.items() if k.upper() in {
        'SYSTEMROOT','PATH','USERPROFILE','TEMP','TMP','WINDIR','COMSPEC','PROCESSOR_ARCHITECTURE'}}
    with sp.Popen([shutil.which('node'),str(HERE/'worker.cjs')],cwd=HERE,env=env,stdin=sp.PIPE,
                  stdout=sp.PIPE,stderr=sp.DEVNULL) as worker:
        monitor=Monitor(worker)
        monitor.thread.start()
        try:
            with futures.ThreadPoolExecutor(max_workers=2) as pool:
                info=pool.submit(consume,worker).result(timeout=25)
                status['worker']=info
                save(run/'run.json',status)
                upcoming=pool.submit(decode,jobs[0])
                for j in range(len(jobs)):
                    buf,record=upcoming.result(timeout=60)
                    if j+1<len(jobs):
                        upcoming=pool.submit(decode,jobs[j+1])
                    t=time.monotonic()
                    future=pool.submit(consume,worker,buf)
                    try:
                        output=future.result(timeout=90)
                    except futures.TimeoutError:
                        worker.kill()
                        raise
                    record['requestSec']=time.monotonic()-t
                    check(len(output['frames'])==9 and all(set(f)==set('FCLR') for f in output['frames']),
                          'worker response shape')
                    record['tensors']=output['tensors']
                    artifact=run/(record['key']+'-'+str(record['index'])+'.json')
                    save(artifact,dict(**record,frames=output['frames']))
                    record.update(file=artifact.name,sha256=digest(artifact),size=artifact.stat().st_size)
                    status['windows'].append(record)
                    save(run/'run.json',status)
                    if (j+1)%9==0 or j==0:
                        print('windows',j+1,'elapsed',round(time.monotonic()-begin,2),flush=True)
            worker.stdin.close()
            check(worker.wait(timeout=8)==0,'worker stop')
            status['processingSeconds']=time.monotonic()-begin
            status['complete']=True
        finally:
            if worker.poll() is None:
                worker.kill()
            status['usage']=monitor.close()
            save(run/'run.json',status)
    print('complete',len(status['windows']),'windows',status['usage'],flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--only',choices=[f'V{i:02}' for i in range(1,7)])
    args=cli.parse_args()
    run=OUT/f'run-{time.time_ns()}'
    print(run.name,flush=True)
    try:
        main(run,[args.only] if args.only else [f'V{i:02}' for i in range(1,7)])
    except Exception as err:
        # A traceback or FFmpeg log can contain user paths. Keep the console anonymous.
        print('FAILED',type(err).__name__,str(err) if type(err)==ValueError and len(str(err))<50 else '')
        sys.exit(1)
