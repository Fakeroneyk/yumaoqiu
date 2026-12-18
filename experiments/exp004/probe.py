"""EXP-004. Build an isolated Windows x64 WebView2 test. WebView uses synthetic media. Native range check reads 53 bytes per source twice."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORK = ROOT / '.local' / 'exp004'
SDK = ROOT / '.local/deps/microsoft.web.webview2.1.0.4402.50.nupkg'
PIN = 'ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b'
LIBS = ['lib/net462/Microsoft.Web.WebView2.' + n + '.dll' for n in ('Core', 'WinForms')]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked(args, folder, timeout=30):
    t = time.perf_counter()
    child = subprocess.run(args, cwd=folder, timeout=timeout, capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    elapsed = time.perf_counter() - t
    if child.returncode:
        print(child.stdout.decode('utf-8', 'replace')[-2000:], child.stderr.decode('utf-8', 'replace')[-1200:])
        raise RuntimeError(f'{Path(args[0]).name} failed {child.returncode}')
    return round(elapsed, 3)


def main():
    if not __debug__:
        raise SystemExit('Assertions must be enabled.')
    if sys.platform != 'win32' or not SDK.is_file() or digest(SDK) != PIN:
        raise SystemExit('Requires Windows and pinned Microsoft.Web.WebView2 1.0.4402.50 NuGet package.')
    WORK.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=WORK))
    print(run.relative_to(ROOT), flush=True)
    with zipfile.ZipFile(SDK) as z:
        for key in [*LIBS, 'runtimes/win-x64/native/WebView2Loader.dll', 'LICENSE.txt', 'NOTICE.txt']:
            (run / Path(key).name).write_bytes(z.read(key))
    compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    app = run / 'Probe.exe'
    build = checked([compiler, '/nologo', '/platform:x64', '/target:winexe', '/warnaserror',
                     '/out:Probe.exe', '/r:System.Drawing.dll', '/r:System.Windows.Forms.dll',
                     *['/r:' + Path(f).name for f in LIBS],
                     '/resource:' + str(HERE / 'page.html') + ',probe.html', HERE / 'Probe.cs', HERE / 'Clip.cs'], run)
    checked([compiler,'/nologo','/codepage:65001','/platform:x64','/warnaserror',
             '/out:RangeCheck.exe', HERE/'RangeCheck.cs',HERE/'Clip.cs'],run)
    checked([run/'RangeCheck.exe'],run)
    real_ranges = int((run/'ranges.txt').read_text(encoding='utf-8-sig'))
    if (ROOT/'实验视频').is_dir() and real_ranges != 6:
        raise RuntimeError('Input count changed. Recheck large-file coverage.')
    checked(['ffmpeg', '-v','error','-nostdin','-n','-f','lavfi','-i',
             'testsrc2=size=640x360:rate=30000/1001:duration=6', '-an','-c:v','libx264',
             '-pix_fmt', 'yuv420p','-g','30','-movflags','+faststart','sample.mp4'], run)
    checked(['ffmpeg', '-v','error','-nostdin','-n','-i','sample.mp4','-an','-c:v','libx265',
             '-preset','ultrafast','-pix_fmt','yuv420p10le','-tag:v','hvc1','-g','30',
             '-movflags','+faststart','hevc.mp4'], run)
    meta = dict(real_ranges=real_ranges,system=platform.platform(), sdk=PIN, build_seconds=build, app_bytes=app.stat().st_size,
                payload_bytes=sum(p.stat().st_size for p in run.iterdir() if p==app or p.suffix=='.dll'),
                sample_bytes=(run/'sample.mp4').stat().st_size,
                sources={p.name:digest(p) for p in HERE.iterdir() if p.is_file()}, sessions=[])
    if '--compile' in sys.argv:
        print(meta)
        return
    for stage in ('cold', 'warm', 'hevc', 'preview'):
        if stage=='preview':
            meta['preview_seconds'] = checked(['ffmpeg','-v','error','-nostdin','-n','-i','hevc.mp4',
                                               '-map','0:v:0','-an','-c:v','libx264','-preset','fast',
                                               '-pix_fmt','yuv420p','-g','30','-fps_mode','passthrough',
                                               '-movflags','+faststart','preview.mp4'],run)
            meta['preview_bytes']=(run/'preview.mp4').stat().st_size
        elapsed = checked([app, stage], run, timeout=40)
        data = dict(line.split('=',1) for line in (run/(stage+'.txt')).read_text(encoding='utf-8-sig').splitlines())
        data.update(elapsed=elapsed, stage=stage)
        meta['sessions'].append(data)
        (run/'result.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
        print(data, flush=True)
        assert int(data['rejected'])==1 and int(data['blocked'])>=1
        assert int(data['media'])>=1 and int(data['range'])>=1 and int(data['external'])==0
        if stage=='hevc' and data['status']=='error:media_4':
            print('HEVC unavailable. Must create local H.264 preview.')
            continue
        assert data['status']=='pass'
        assert abs(float(data['seek']) - 2.371)<.034
    print('PASS EXP-004', meta['build_seconds'], meta['payload_bytes'])


if __name__=='__main__':
    main()
