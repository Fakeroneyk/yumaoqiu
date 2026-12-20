"""Create an isolated, offline packaging toolchain from the pinned wheels."""
import hashlib
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DEPS = ROOT/'.local/deps'
WHEELS = DEPS/'m0-wheels'
LOCK = ROOT/'build-support/requirements.lock'
ANALYSIS = DEPS/'analysis-wheels'
ANALYSIS_LOCK = ROOT/'build-support/analysis.lock'
SDK = DEPS/'microsoft.web.webview2.1.0.4402.50.nupkg'
SDK_HASH = 'ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b'
CS = Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
BUILD = ROOT/'.local'/'builds'
APPS = ROOT/'out'/'app'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def analysis_wheel():
    wheel = ANALYSIS/'numpy-2.3.5-cp312-cp312-win_amd64.whl'
    if (list(ANALYSIS.glob('*.whl')) != [wheel] or not wheel.is_file()
            or ANALYSIS_LOCK.read_text(encoding='ascii').splitlines()
            != ['numpy==2.3.5 --hash=sha256:' + digest(wheel)]):
        raise SystemExit('Analysis wheel cache missing or contains unapproved files')
    return wheel


def check_compiler():
    if (sys.platform != 'win32' or platform.machine().upper() != 'AMD64'
            or platform.python_version() != '3.12.14' or sys.version_info.releaselevel != 'final'
            or platform.architecture()[0] != '64bit' or not CS.is_file()):
        raise SystemExit('Expected stable Python 3.12.14 x64 and .NET Framework 4.8 on Windows x64')
    if not SDK.is_file() or digest(SDK) != SDK_HASH:
        raise SystemExit('Pinned WebView2 SDK missing or damaged')
    locked = {s.rsplit(':',1)[-1] for s in LOCK.read_text(encoding='ascii').splitlines() if s}
    wheels = sorted(WHEELS.glob('*.whl'))
    if len(locked) != 7 or len(wheels) != len(locked) or {digest(f) for f in wheels} != locked:
        raise SystemExit('Build wheel cache missing or contains unapproved files')
    analysis_wheel()


def run(command, cwd, log, timeout=120):
    env = {k: os.environ[k] for k in ('WINDIR','SystemRoot','TEMP','TMP','LOCALAPPDATA','USERPROFILE',
                                        'ProgramFiles','ProgramFiles(x86)','ProgramData','APPDATA') if k in os.environ}
    env.update(PATH=str(Path(os.environ['WINDIR'])/'System32'), PYINSTALLER_CONFIG_DIR=str(cwd/'pyi-conf'),
               PYTHONDONTWRITEBYTECODE='1', SOURCE_DATE_EPOCH='1797609600')
    with log.open('wb') as out:
        proc = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=subprocess.STDOUT, timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode:
        raise SystemExit(f'Failed ({proc.returncode}). See {log.relative_to(ROOT)}')


def provision(work):
    check_compiler()
    run([sys.executable, '-I','-B','-m','venv','--without-pip','venv'],work,work/'venv.log')
    python = work/'venv'/'Scripts'/'python.exe'
    run([sys.executable, '-I','-B','-m','pip','--isolated','--disable-pip-version-check',
         '--python',python,'install','--no-deps','--no-compile','--no-index','--no-cache-dir',
         '--only-binary=:all:','--require-hashes','--find-links',WHEELS,
         '--find-links',ANALYSIS,'-r',LOCK,'-r',ANALYSIS_LOCK],work,work/'wheels.log')
    run([python,'-I','-B','-c','import numpy; print(numpy.__version__)'],work,work/'analysis.log')
    if (work/'analysis.log').read_text().strip() != '2.3.5':
        raise SystemExit('Unexpected analysis library version')
    run([python,'-I','-B','-m','PyInstaller','--version'],work,work/'packager.log')
    if (work/'packager.log').read_text().strip() != '6.20.0':
        raise SystemExit('Unexpected PyInstaller version')
    return python


def extract(target):
    notices = target/'licenses'
    notices.mkdir()
    names = ['lib/net462/Microsoft.Web.WebView2.Core.dll',
             'lib/net462/Microsoft.Web.WebView2.WinForms.dll',
             'runtimes/win-x64/native/WebView2Loader.dll']
    with zipfile.ZipFile(SDK) as z:
        for path in names:
            (target/Path(path).name).write_bytes(z.read(path))
        for path in ['LICENSE.txt','NOTICE.txt']:
            (notices/('WebView2-'+path)).write_bytes(z.read(path))
    (notices/'Python-LICENSE.txt').write_bytes((Path(sys.base_prefix)/'LICENSE.txt').read_bytes())
    with zipfile.ZipFile(next(WHEELS.glob('pyinstaller-*.whl'))) as pyi:
        for name in pyi.namelist():
            if name.endswith(('/COPYING.txt','/LICENSE.txt','/COPYING','/LICENSE')):
                (notices/('PyInstaller-'+Path(name).name)).write_bytes(pyi.read(name))
    with zipfile.ZipFile(analysis_wheel()) as numpy:
        for path in ('numpy-2.3.5.dist-info/LICENSE.txt', 'numpy/ma/LICENSE', 'numpy/random/LICENSE.md',
                     'numpy/_core/include/numpy/random/LICENSE.txt'):
            (notices/('NumPy-'+path.replace('/', '-'))).write_bytes(numpy.read(path))
    return [Path(p).name for p in names[:2]]


if __name__ == '__main__':
    BUILD.mkdir(parents=True,exist_ok=True)
    scratch = Path(tempfile.mkdtemp(dir=BUILD))
    print(scratch.relative_to(ROOT),flush=True)
    provision(scratch)
    extract(scratch)
    print('Build kit verified.')
