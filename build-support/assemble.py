"""Build a Windows development bundle offline. Never overwrite earlier builds."""
from pathlib import Path
import json
import os
import secrets
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from toolchain import ROOT, SDK_HASH, CS, BUILD, APPS, digest, provision, extract, run

SRC = ROOT/'src'
WEB = [SRC/'ui'/name for name in ('index.html','app.css','app.js')]
LAUNCHER = SRC/'launcher'


def source_snapshot():
    return {f.relative_to(ROOT).as_posix():digest(f)
            for base in (SRC, ROOT/'build-support', ROOT/'components/rl_timeline')
            for f in sorted(base.rglob('*'))
            if f.is_file() and '__pycache__' not in f.parts}


def files(location):
    return {f.relative_to(location).as_posix():digest(f)
            for f in sorted(location.rglob('*')) if f.is_file()}


MEDIA = {
    'ffmpeg.exe':'0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c',
    'ffprobe.exe':'758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb',
}


def local_media(target):
    # Development build only. The application never consults PATH for codecs.
    folder = target/'core/media'
    folder.mkdir()
    for name, pin in MEDIA.items():
        source = shutil.which(name)
        if not source or digest(Path(source)) != pin:
            raise SystemExit('Missing or unverified local developer tool: '+name)
        with Path(source).open('rb') as original, (folder/name).open('xb') as output:
            shutil.copyfileobj(original, output, 1024*1024)
        if digest(folder/name) != pin:
            raise ValueError('Changed media tool: '+name)


def assemble():
    before = source_snapshot()
    csharp = sorted((SRC/'desktop').glob('*.cs'))+sorted(LAUNCHER.glob('*.cs'))
    entry = SRC/'core/main.py'
    timeline = ROOT/'components/rl_timeline'
    clock = [timeline/name for name in ('__init__.py', 'index.py', 'reader.py')]
    if not all(p.is_file() for p in [entry,*WEB,SRC/'desktop/StudioWindow.cs',*clock]):
        raise SystemExit('Not all production sources are present')
    for f in [*sorted((SRC/'core').glob('*.py')), *clock]:
        compile(f.read_bytes(),f.name,'exec')
    key = secrets.token_hex(6)
    work, target = BUILD/key, APPS/key
    work.mkdir(parents=True)
    target.mkdir(parents=True)
    print('Build', key, flush=True)
    python = provision(work)
    libs = extract(target)
    run([python,'-I','-B','-m','PyInstaller','--onedir','--console','--noupx',
         '--name','RallyCore','--log-level','WARN','--distpath',target,
         '--paths',entry.parent,'--paths',timeline.parent,entry],work,work/'package.log',180)
    (target/'RallyCore').rename(target/'core')
    local_media(target)
    required = {'core/RallyCore.exe','WebView2Loader.dll',*libs,*('core/media/'+n for n in MEDIA)}
    tree = files(target)
    if not required <= set(tree):
        raise RuntimeError('Incomplete runtime')
    checks = [f'{h}  {p}' for p,h in tree.items()]
    checks += [f'{digest(w)}  @{w.name}' for w in WEB]
    inventory = work/'runtime.sha256'
    inventory.write_text('\n'.join(checks)+'\n',encoding='utf8',newline='\n')
    run([CS,'/nologo','/platform:x64','/optimize+','/target:winexe','/warnaserror',
         '/langversion:5','/codepage:65001','/utf8output','/out:RallyLens.exe',
         '/win32manifest:'+str(LAUNCHER/'app.manifest'),
         *['/r:'+n for n in ['System.Drawing.dll','System.Windows.Forms.dll',*libs]],
         *['/resource:'+str(p)+','+p.name for p in [inventory,*WEB]],*csharp],target,work/'compile.log')
    if before != source_snapshot():
        raise SystemExit('Sources changed during build. Preserved previous current build.')
    meta = dict(build=key,stage='M1',version='0.2.0.0',files=files(target),sources=before,
                python=sys.version.split()[0],python_dll=digest(Path(sys.base_prefix)/'python312.dll'),
                compiler=digest(CS), webview_sdk=SDK_HASH)
    (target/'bundle.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    # Verify that the exact new binaries can start a real, private archive before activation.
    run([sys.executable,'-I','-B',ROOT/'tests/launch/test_bundle.py','--build',key],
        work,work/'preflight.log',120)
    marker = work/'verified'
    marker.write_text(key+'\n',encoding='ascii')
    os.replace(marker, APPS/'current')
    print('Ready:',(target/'RallyLens.exe').relative_to(ROOT),digest(target/'RallyLens.exe'))


if __name__ == '__main__':
    assemble()
