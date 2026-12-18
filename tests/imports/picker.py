"""Run the native Windows picker on a private desktop and isolated registry view."""
import argparse
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

here=Path(__file__).resolve().parent
root=here.parents[1]
sys.path.insert(0,str(root/'tools'))
from bundle_check import verify_bundle, regular

def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def bind(dll,name,restype,*args):
    fn=getattr(dll,name)
    fn.restype=restype
    fn.argtypes=args
    return fn

class Startup(c.Structure):
    _fields_=[('size',w.DWORD),('reserved',w.LPWSTR),('desktop',w.LPWSTR),('title',w.LPWSTR),
              ('unused',w.DWORD*7),('flags',w.DWORD),('show',w.WORD),('padding',w.WORD),
              ('extra',w.LPVOID),('handles',w.HANDLE*3)]

class Process(c.Structure):
    _fields_=[('process',w.HANDLE),('thread',w.HANDLE),('pid',w.DWORD),('tid',w.DWORD)]

ui=c.WinDLL('user32.dll',use_last_error=True)
kernel=c.WinDLL('kernel32.dll',use_last_error=True)
newdesktop=bind(ui,'CreateDesktopW',w.HANDLE,w.LPCWSTR,w.LPCWSTR,w.LPVOID,w.DWORD,w.DWORD,w.LPVOID)
closedesktop=bind(ui,'CloseDesktop',w.BOOL,w.HANDLE)
start=bind(kernel,'CreateProcessW',w.BOOL,w.LPCWSTR,w.LPWSTR,w.LPVOID,w.LPVOID,w.BOOL,w.DWORD,w.LPVOID,
           w.LPCWSTR,c.POINTER(Startup),c.POINTER(Process))
close=bind(kernel,'CloseHandle',w.BOOL,w.HANDLE)
wait=bind(kernel,'WaitForSingleObject',w.DWORD,w.HANDLE,w.DWORD)
kill=bind(kernel,'TerminateProcess',w.BOOL,w.HANDLE,w.DWORD)
code=bind(kernel,'GetExitCodeProcess',w.BOOL,w.HANDLE,c.POINTER(w.DWORD))

def require(value):
    if not value:
        raise c.WinError(c.get_last_error())
    return value

def host(folder,exe,app,mode,env):
    name='RallyLensTest-'+uuid4().hex
    # Only our private desktop. No desktop switch rights, input hooks, global input or enumeration.
    desktop=require(newdesktop(name,None,None,0,0xc7,None))
    try:
        si,pi=Startup(),Process()
        si.size=c.sizeof(Startup)
        si.desktop=name
        si.flags=1
        si.show=0
        cmd=c.create_unicode_buffer(subprocess.list2cmdline([str(exe),name,mode,str(app)]))
        block=c.create_unicode_buffer('\0'.join(k+'='+v for k,v in sorted(env.items()))+'\0\0')
        require(start(str(exe),cmd,None,None,False,0x08000400,block,str(folder),c.byref(si),c.byref(pi)))
        close(pi.thread)
        try:
            if wait(pi.process,15000)!=0:
                require(kill(pi.process,9))
                require(wait(pi.process,5000)==0)
            result=w.DWORD()
            require(code(pi.process,c.byref(result)))
            return result.value
        finally:
            close(pi.process)
    finally:
        require(closedesktop(desktop))

MODES=['esc','cancel','cancel-load','enter','list','keys','edited','retry','259','260','261','515']


def setup(folder,mode,fixture):
    assets=folder/'样本 文件夹'
    assets.mkdir()
    (assets/'第一场').mkdir()
    (assets/'ignored.txt').write_bytes(b'')
    (assets/'ignored.lnk').write_bytes(b'')
    (assets/'错误选项.mov').write_bytes(b'wrong')
    name='合成 测试录像.mp4'
    native=Path('\\\\?\\'+str(assets))
    if mode.isdigit():
        extra=int(mode)-len(str(assets/name).encode('utf-16-le'))//2
        assert extra>=0
        prefix=''
        while extra+len(name)>255:
            part='文'*144
            native=native/part
            native.mkdir()
            prefix+=part+'\\'
            extra-=145
        name=prefix+'测'*extra+name
    source=Path('\\\\?\\'+str(assets/name))
    shutil.copyfile(fixture,source)
    setattrs=bind(kernel,'SetFileAttributesW',w.BOOL,w.LPCWSTR,w.DWORD)
    require(setattrs(str(source),1))
    (folder/'file.txt').write_text(name,encoding='utf8')
    return source


def run():
    parser=argparse.ArgumentParser()
    parser.add_argument('--build',help='Pin a package ID together with --manifest.')
    parser.add_argument('--manifest',help='Trusted bundle.json SHA-256.')
    parser.add_argument('--source',action='store_true')
    parser.add_argument('--cases',choices=MODES,nargs='+',default=MODES)
    args=parser.parse_args()
    if not __debug__:
        raise ValueError("assertions required")
    app=root/'out/app'
    if (args.build is None)!=(args.manifest is None):
        parser.error('provide --build and --manifest together')
    build=args.build if args.build is not None else (app/'current').read_text().strip()
    if not (len(build)==12 and all(x in '0123456789abcdef' for x in build)):
        raise ValueError("invalid build")
    pkg=app/build
    local=root/'.local/109a-picker'
    local.mkdir(exist_ok=True)
    for p in (root,root/'out',app,pkg,root/'.local',local,here):
        assert not regular(p)
    assert regular(pkg/'bundle.json')
    pin=sha(pkg/'bundle.json')
    if args.manifest is not None and pin!=args.manifest:
        parser.error('manifest mismatch')
    meta=verify_bundle(pkg)
    cc=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    assert sha(cc)==meta['compiler']
    scope=Path(tempfile.mkdtemp(dir=local,prefix='ui-'))
    print(scope.name,build,'source' if args.source else 'packaged',flush=True)
    scripts={f:sha(here/f) for f in ['PickerWindow.cs','picker.py']}
    for f,digest in scripts.items():
        assert regular(here/f)
        shutil.copyfile(here/f,scope/f)
        assert digest==sha(scope/f)
    env={k:os.environ[k] for k in ('WINDIR','SystemRoot')}
    env.update(TEMP=str(scope),TMP=str(scope),PATH=str(Path(env['WINDIR'])/'System32'))
    exe=scope/'PickerWindow.exe'
    def compile_app(*argv):
        result=subprocess.run([cc,'/nologo','/platform:x64','/codepage:65001','/utf8output','/langversion:5',
            '/warnaserror','/r:System.Windows.Forms.dll','/r:System.Drawing.dll',*argv],cwd=scope,env=env,
            capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            print(result.stdout.decode('utf8','replace')[:500],result.stderr.decode('utf8','replace')[:200])
            result.check_returncode()
    compile_app('/out:PickerWindow.exe','PickerWindow.cs')
    exe_sha=sha(exe)
    application=pkg/'RallyLens.exe'
    sources={}
    if args.source:
        for source in ('DesktopProtocol.cs','ImportProtocol.cs','PickerFiles.cs','NativePicker.cs'):
            p=root/'src/desktop'/source
            assert regular(p)
            sources[source]=sha(p)
            shutil.copyfile(p,scope/source)
            assert sha(scope/source)==sources[source]
        compile_app('/target:library','/out:Source.dll',*sources)
        application=scope/'Source.dll'
    host_digest=sha(application)
    assert args.source or host_digest==meta['files']['RallyLens.exe']
    fixture=scope/'source.mp4'
    ff=pkg/'core/media/ffmpeg.exe'
    subprocess.run([ff,'-nostdin','-v','error','-n','-f','lavfi','-i','testsrc2=s=128x96:r=25','-t','1',
                    '-an','-c:v','libx264','-pix_fmt','yuv420p',fixture.name],cwd=scope,env=env,
                   timeout=30,check=True,creationflags=subprocess.CREATE_NO_WINDOW)
    sample=sha(fixture)
    report=dict(build=build,manifest=pin,host=host_digest,sample=sample,packaged=not args.source,sources=sources,
                sample_bytes=fixture.stat().st_size,probe=exe_sha,scripts=scripts,checks=[])
    for n,mode in enumerate(args.cases):
        run_dir=scope/('case-'+str(n))
        run_dir.mkdir()
        source=setup(run_dir,mode,fixture)
        assert sha(source)==sample and sha(exe)==exe_sha and sha(application)==host_digest
        custom=env|{k:str(run_dir) for k in ['TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA']}
        custom['HOMEDRIVE']=run_dir.drive
        custom['HOMEPATH']=str(run_dir)[2:]
        t=time.monotonic()
        out=host(run_dir,exe,application,mode,custom)
        trace=run_dir/'trace.txt'
        item=dict(mode=mode,exit=out,ms=round((time.monotonic()-t)*1000),
                  unchanged=sha(source)==sample,events=trace.read_text('ascii').splitlines() if trace.exists() else [])
        expected=0 if mode.startswith('cancel') or mode=='esc' else len(str(source).encode('utf-16-le'))//2-4
        if mode.isdigit():
            assert expected==int(mode)
        events=item['events']
        item['passed']=(out==0 and item['unchanged'] and events[:2]==['private_desktop_and_hive=1','step=0']
                        and events[-1]=='length='+str(expected))
        print(mode, 'pass' if item['passed'] else item,flush=True)
        report['checks'].append(item)
        assert item['unchanged']
    assert verify_bundle(pkg)==meta and sha(pkg/'bundle.json')==pin and sha(exe)==exe_sha
    assert all(sha(scope/f)==v and sha(here/f)==v for f,v in scripts.items())
    assert all(sha(scope/f)==v and sha(root/'src/desktop'/f)==v for f,v in sources.items())
    dst=scope/'result.json'
    passed=sum(item['passed'] for item in report['checks'])
    print('native picker',passed,'of',len(args.cases),flush=True)
    dst.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8',newline='\n')
    print(sha(dst))
    return int(passed!=len(args.cases))

if __name__=='__main__':
    raise SystemExit(run())
