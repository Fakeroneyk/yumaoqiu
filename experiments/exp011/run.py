"""EXP-011. Create only synthetic MP4 test cases, then probe a read-only disk handle."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

if not __debug__ or sys.platform != 'win32':
    raise RuntimeError('Windows with assertions required')

project=Path(__file__).resolve().parents[2]
base=project/'.local/media-tests'
base.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(project/'src/core'))
import rl_files

environment={'SystemRoot':os.environ['SystemRoot']}


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

pins={'ffmpeg':'0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c',
      'ffprobe':'758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb'}
def locate(tool):
    path=shutil.which(tool)
    if not path:
        raise FileNotFoundError(tool)
    return Path(path).resolve()


apps={k:locate(k) for k in pins}
if {k:sha(p) for k,p in apps.items()}!=pins:
    raise ValueError('FFmpeg and FFprobe must match the fixed experiment versions')

root=Path(tempfile.mkdtemp(prefix='EXP-011-',dir=base))
ff,probe=apps['ffmpeg'],apps['ffprobe']
base_opts=['-nostdin','-hide_banner','-loglevel','error','-n']
print(root.name,flush=True)

def invoke(*args,fail=False):
    r=subprocess.run(args,cwd=root,capture_output=True,env=environment,timeout=45,creationflags=subprocess.CREATE_NO_WINDOW)
    if fail:
        assert r.returncode and r.stderr
    else:
        assert r.returncode==0 and not r.stderr,r.stderr.decode('utf8','replace')[-250:]
    return r.stdout

def source(pattern):
    return ['-f','lavfi','-i',pattern+'=size=320x180:rate=60000/1001:duration=3.003']

def common():
    return ['-an','-map_metadata','-1','-metadata','title=TEST-900 synthetic','-video_track_timescale','60000','-movflags','+faststart']

def movie(pattern,path,filters):
    invoke(ff,*base_opts,*source(pattern),'-vf',filters,'-fps_mode','vfr','-c:v','libx264','-preset','veryfast',
           '-crf','22','-threads','2',*common(),path)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def info(p):
    raw=invoke(probe,'-v','error','-protocol_whitelist','file','-count_frames','-show_streams','-print_format','json',p)
    streams=json.loads(raw)['streams']
    main,=[s for s in streams if s['codec_type']=='video' and s['disposition']['attached_pic']==0]
    pics=[s['codec_name'] for s in streams if s['disposition']['attached_pic']]
    raw=invoke(probe,'-v','error','-protocol_whitelist','file','-select_streams','V:0',
               '-show_frames','-show_entries','frame=best_effort_timestamp','-of','json',p)
    pts=[f['best_effort_timestamp'] for f in json.loads(raw)['frames']]
    assert len(pts)==int(main['nb_read_frames']) and pts[0]==main['start_pts']
    assert all(v>u for u,v in zip(pts,pts[1:]))
    decoded=invoke(ff,*base_opts,'-xerror','-protocol_whitelist','file','-i',p,'-map','0:V:0','-fps_mode','passthrough',
                   '-pix_fmt','yuv420p','-f','hash','-hash','sha256','-').decode('ascii').strip()
    assert decoded.startswith('SHA256=') and len(decoded)==71
    return dict(size=p.stat().st_size,sha256=digest(p.read_bytes()),picture=decoded.split('=')[1],
                cover=pics,codec=main['codec_name'],pix=main['pix_fmt'],timebase=main['time_base'],
                pts=pts,steps=sorted({v-u for u,v in zip(pts,pts[1:])}))

proof=dict(synthetic=True,status='started',generator=digest(Path(__file__).read_bytes()),
           ffmpeg=invoke(ff,'-version').decode().split()[2],cases={})
try:
    for name in ['同名甲','同名乙','同内容','格式']:
        (root/name).mkdir()
    a,b,c=[root/n/'片段.mp4' for n in ['同名甲','同名乙','同内容']]
    c=c.with_name('重命名文件.mp4')
    movie('testsrc2',a,'null')
    movie('testsrc2',b,'negate')
    same=max(a.stat().st_size,b.stat().st_size)+8
    for p in [a,b]:
        delta=same-p.stat().st_size
        with p.open('ab') as out:out.write(struct.pack('>I4s',delta,b'free')+bytes(delta-8))
        os.utime(p,ns=(1700000000000000000,1700000000000000000))
    shutil.copyfile(a,c)
    assert a.stat().st_mtime_ns==b.stat().st_mtime_ns
    stats=proof['cases']
    stats['a'],stats['b'],stats['c']=map(info,[a,b,c])
    assert stats['a']==stats['c'] and stats['a']['size']==stats['b']['size']==same
    assert all(stats['a'][k]!=stats['b'][k] for k in ['sha256','picture'])
    assert stats['a']['pts']==stats['b']['pts']==[i*1001 for i in range(180)]
    vfr=root/'格式'/'变帧率 非零起点.mp4'
    movie('testsrc2',vfr,"select='lt(n,60)+between(n,60,119)*not(mod(n,2))+gte(n,120)*not(mod(n,4))',setpts=PTS+120")
    v=stats['vfr']=info(vfr)
    assert v['timebase']=='1/60000' and v['pts'][0]>0 and v['steps']==[1001,2002,4004]
    assert [x-v['pts'][0] for x in v['pts']]==[1001*i for i in [*range(60),*range(60,120,2),*range(120,180,4)]]
    hevc=root/'格式'/'十位带封面.mp4'
    invoke(ff,*base_opts,*source('testsrc2'),'-f','lavfi','-i','color=c=blue:s=96x96:r=1:d=1',
           '-map','0:v:0','-map','1:v:0','-c:v:0','libx265','-pix_fmt:v:0','yuv420p10le','-tag:v:0','hvc1',
           '-preset:v:0','ultrafast','-x265-params','pools=2:frame-threads=1:log-level=error',
           '-c:v:1','mjpeg','-disposition:v:1','attached_pic',*common(),hevc)
    h=stats['hevc']=info(hevc)
    assert h['cover']==['mjpeg'] and h['codec']=='hevc' and h['pix']=='yuv420p10le'
    assert h['pts']==stats['a']['pts']
    bad=root/'格式'/'残缺片尾.mp4'
    data=a.read_bytes()
    blocks=data.index(b'mdat')
    end=blocks-4+int.from_bytes(data[blocks-4:blocks],'big')
    assert 1024<end<=len(data)
    bad.write_bytes(data[:end-768])
    head=json.loads(invoke(probe,'-v','error','-protocol_whitelist','file','-show_entries','stream=nb_frames',
                           '-of','json',bad))
    assert head['streams'][0]['nb_frames']=='180'
    invoke(ff,*base_opts,'-xerror','-protocol_whitelist','file','-i',bad,'-map','0:V:0','-f','null','-',fail=True)
    stats['tail']=dict(sha256=digest(bad.read_bytes()),declared=180,decode_rejected=True)
    for role,p in [('a',a),('b',b),('c',c),('vfr',vfr),('hevc',hevc),('tail',bad)]:
        assert digest(p.read_bytes())==stats[role]['sha256']
        stats[role]['path']=p.relative_to(root).as_posix()
        print(role,p.stat().st_size,len(stats[role].get('pts',[])),stats[role].get('steps',[]),flush=True)
    proof.update(status='pass')
finally:
    verified=root/'verified.json'
    verified.write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print('evidence',digest(verified.read_bytes()))

dst=root/'by_handle'
dst.mkdir()
report={'driver':sha(Path(__file__)),'helpers':sha(Path(rl_files.__file__)), 'synthetic':True,
        'status':'started','checks':{},'pins':pins,'input':sha(verified)}
cases=json.loads(verified.read_bytes())['cases']
handle_options=['-protocol_whitelist','fd','-f','mov','-enable_drefs','0','-use_absolute_path','0','-i','fd:']


def run(source,app,pre,post):
    args=[apps[app],'-v','error',*pre,*handle_options,*post]
    source.seek(0)
    return subprocess.run(args,stdin=source,capture_output=True,timeout=30,cwd=dst,
                          env=environment,creationflags=subprocess.CREATE_NO_WINDOW)


def validate(name,p,item):
    st=p.stat()
    assert sha(p)==item['sha256']
    with rl_files._file(p) as f:
        probe=run(f,'ffprobe',['-select_streams','V','-count_frames','-show_entries',
               'stream=index,nb_frames,nb_read_frames,codec_name,start_pts,time_base','-of','json'],[])
        stream,=json.loads(probe.stdout)['streams']
        full=run(f,'ffmpeg',['-xerror','-nostdin'],['-map','0:V:0','-fps_mode','passthrough','-pix_fmt','yuv420p',
                 '-f','hash','-hash','sha256','-'])
        f.seek(0)
        assert hashlib.file_digest(f,'sha256').hexdigest()==item['sha256']
    assert st.st_mtime_ns==p.stat().st_mtime_ns
    row=report['checks'][name]=dict(probe=probe.returncode,probe_error=bool(probe.stderr),decode=full.returncode,
                       decode_error=bool(full.stderr),stream=stream,verified=False)
    count=int(stream['nb_read_frames'])
    if name=='tail':
        assert probe.returncode==0 and probe.stderr and full.returncode!=0 and full.stderr
        assert int(stream['nb_frames'])==180 and count==179
    else:
        assert probe.returncode==full.returncode==0 and not probe.stderr and not full.stderr
        assert stream['start_pts']==item['pts'][0] and count==len(item['pts'])==int(stream['nb_frames'])
        assert full.stdout.decode().strip()=='SHA256='+item['picture']
    row['verified']=True
    print(name,probe.returncode,count,full.returncode,flush=True)
try:
    for name,item in cases.items():
        p=(root/item['path']).resolve()
        assert p.is_relative_to(root) and p.suffix=='.mp4'
        validate(name,p,item)
    # Mov index at end forces a seek back to the first video packet.
    with rl_files._file(root/cases['a']['path']) as f:
        r=run(f,'ffmpeg',['-nostdin','-n'],['-map','0:V:0','-c','copy','-f','mp4','end.mp4'])
        assert r.returncode==0 and not r.stderr
    late=dst/'end.mp4'
    raw=late.read_bytes()
    assert raw.index(b'mdat')<raw.index(b'moov')
    validate('late_index',late,dict(cases['a'],sha256=sha(late)))
    report['status']='pass'
finally:
    out=dst/'result.json'
    out.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8',newline='\n')
    print(sha(out))
