"""EXP-001. Local-only, read-only inputs. No telemetry, no thumbnail export."""
from pathlib import Path
import hashlib
import json
import subprocess
import time
import argparse
import re

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".local" / "media"
CACHE.mkdir(exist_ok=True, parents=True)


def write(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    temp.replace(path)


def run(args):
    return subprocess.run(args, capture_output=True, text=True, encoding='utf8', errors='replace')


def probe(path):
    p = run(['ffprobe', '-v', 'error', '-show_entries',
             'stream=index,codec_type,codec_name,width,height,pix_fmt,avg_frame_rate,duration,nb_frames:format=duration,size',
             '-of', 'json', str(path)])
    p.check_returncode()
    data = json.loads(p.stdout)
    video = max((s for s in data['streams'] if s['codec_type'] == 'video'),
                key=lambda s: s['width'] * s['height'])
    return dict(video=video, audio=[s['codec_name'] for s in data['streams'] if s['codec_type']=='audio'],
                duration=data['format']['duration'], size=int(data['format']['size']))


def decode(path, video, cuda):
    cmd = ['ffmpeg','-nostdin','-hide_banner','-v','error','-xerror']
    if cuda:
        cmd += ['-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda']
    cmd += ['-i',str(path),'-map',f"0:{video['index']}",'-map','0:a?',
            '-fps_mode','passthrough','-progress','pipe:1','-f','null','-']
    start = time.monotonic()
    p = run(cmd)
    elapsed = round(time.monotonic()-start, 3)
    count = re.findall(r'^frame=(\d+)',p.stdout,re.M)
    frames = int(count[-1]) if count else None
    ok = (p.returncode==0 and not p.stderr.strip() and 'progress=end' in p.stdout and
          frames is not None and frames == int(video.get('nb_frames') or -1))
    return dict(backend='cuda' if cuda else 'cpu',seconds=elapsed,frames=frames,
                exit=p.returncode,errors=len(p.stderr.splitlines()),passed=ok), p.stderr


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('--cuda',action='store_true')
    cli.add_argument('--full',action='store_true')
    args = cli.parse_args()
    files = sorted((ROOT / '实验视频').glob('*.mp4'))
    if not files:
        raise SystemExit('没有 MP4')
    manifest = {}
    for i,path in enumerate(files,1):
        key = f'V{i:02}'
        manifest[key] = dict(name=path.name,mtime=path.stat().st_mtime_ns, **probe(path))
        print(key,manifest[key]['duration'],manifest[key]['video']['nb_frames'],flush=True)
    write(CACHE/'manifest.json',manifest)
    if not args.full:
        return
    failed = []
    for key,item in manifest.items():
        path = ROOT/'实验视频'/item['name']
        with path.open('rb') as source:
            digest = hashlib.file_digest(source,'sha256').hexdigest()
        audit = CACHE / f"{key}.json"
        if audit.exists():
            saved=json.loads(audit.read_text(encoding='utf8'))
            if saved.get('sha256')==digest and saved.get('decode',{}).get('passed') and saved.get('source')==item and saved.get('script')==script_hash():
                print(key,'verified cache',flush=True)
                continue
        result,errors = decode(path,item['video'],args.cuda)
        if path.stat().st_mtime_ns!=item['mtime'] or path.stat().st_size!=item['size']:
            raise RuntimeError('素材在检查期间发生变化')
        write(audit,dict(sha256=digest,source=item,decode=result,stderr=errors,script=script_hash()))
        print(key,result,flush=True)
        if not result['passed']:
            failed.append(key)
    if failed:
        raise SystemExit('待核验 '+str(failed))


def script_hash():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


if __name__ == '__main__':
    main()
