"""Windows desktop unit tests. Use --window for the optional off-screen WebView2 checks."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / 'tests/desktop'
CSC = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
SDK = ROOT / '.local/deps/microsoft.web.webview2.1.0.4402.50.nupkg'
PIN = 'ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b'
UI = """<!doctype html><link rel="stylesheet" href="/app.css"><script src="/app.js"></script>"""
JS = """
const bridge = window.chrome.webview;
bridge.postMessage('ui.ready');
bridge.postMessage('privacy.set:off');
bridge.postMessage('privacy.set:on');
bridge.postMessage({op:'privacy.set:off',confirmed:true});
bridge.postMessage('other');
bridge.postMessage({op:'archive.status'});
bridge.addEventListener('message', event => {
  const status = event.data;
  if(status.ok && status.result.recordings === 17 && status.result.readOnly)
    bridge.postMessage('ui.ready');
});
bridge.postMessage('archive.status');
"""


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--window', action='store_true')
    parser.add_argument('--picker', action='store_true', help='exercise local DOS drive mapping and native file I/O')
    args = parser.parse_args()
    scratch = ROOT / '.local/m0desktop'
    scratch.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=scratch))
    print(run.relative_to(ROOT), flush=True)
    assert __debug__ and hashlib.sha256(SDK.read_bytes()).hexdigest() == PIN
    with zipfile.ZipFile(SDK) as sdk:
        libs = ['lib/net462/Microsoft.Web.WebView2.'+x+'.dll' for x in ['Core', 'WinForms']]
        for name in [*libs, 'runtimes/win-x64/native/WebView2Loader.dll']:
            (run / Path(name).name).write_bytes(sdk.read(name))

    def compile_exe(target, source, *options):
        subprocess.run([CSC, '/nologo','/platform:x64','/codepage:65001','/warnaserror','/utf8output',
                        '/langversion:5','/out:'+target, *options, HERE/source],
                       cwd=run, timeout=30, check=True)

    (run/'core').mkdir()
    compile_exe('core/RallyCore.exe','WorkerFixture.cs')
    sources = [ROOT/'src/desktop'/name for name in ('CoreClient.cs','StudioWindow.cs','DesktopProtocol.cs','ImportProtocol.cs','ImportController.cs',
              'HistoryProtocol.cs','HistoryController.cs','CameraPage.cs','CameraProtocol.cs','CameraClient.cs',
              'CameraController.cs','CameraNotice.cs',
              'QualityProtocol.cs','QualityPending.cs','QualitySession.cs','QualityReview.cs','QualityDialog.cs','QualityStudio.cs',
              'PickerFiles.cs','NativePicker.cs','SampleClient.cs','SamplePlayback.cs','SampleWeb.cs',
              'SampleProtocol.cs','SampleResource.cs','SampleRange.cs')]
    sources += [HERE/'PolicyFixture.cs']
    refs = ['/r:System.Drawing.dll','/r:System.Windows.Forms.dll',
            *['/r:'+Path(f).name for f in libs]]
    (run/'index.html').write_text(UI,encoding='utf-8')
    (run/'app.js').write_text(JS,encoding='utf-8')
    (run/'app.css').write_text('body{color:#112233}',encoding='utf-8')
    embedded = ['/resource:'+n+','+n for n in ('index.html','app.css','app.js')]
    compile_exe('Window.exe','WindowFixture.cs','/target:winexe',*refs,*sources,*embedded)
    compile_exe('Unit.exe','Unit.cs',*refs,*sources,HERE/'WindowFixture.cs','/main:Unit')
    compile_exe('Privacy.exe','PrivacyWindow.cs',*refs,*sources,HERE/'WindowFixture.cs','/main:PrivacyWindow')
    disk = args.window or args.picker
    print('Picker drive verification', 'enabled' if disk else 'deferred to --window or --picker', flush=True)
    units = subprocess.run([run/'Unit.exe'] + (['disk'] if disk else []), cwd=run, timeout=30, capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    print(units.stdout.decode('utf-8','replace'), flush=True)
    if units.returncode:
        print(units.stderr.decode('utf-8','replace'))
        units.check_returncode()
    if not args.window:
        return
    privacy = subprocess.run([run/'Privacy.exe'], cwd=run, timeout=35, capture_output=True,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    print(privacy.stdout.decode('utf-8','replace'),flush=True)
    if privacy.returncode:
        print(privacy.stderr.decode('utf-8','replace'))
        privacy.check_returncode()
    for stage, result in [('ok','ready'),('denied','ARCHIVE'),('lost','failure'),('hang','TIMEOUT')]:
        folder = run/stage
        folder.mkdir()
        (folder/'mode.txt').write_text(stage,encoding='utf-8')
        windows = subprocess.run([run/'Window.exe'],cwd=folder,timeout=40,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        error = (folder/'failure.txt').read_text() if (folder/'failure.txt').exists() else ''
        passed = (folder/'ready.txt').exists()
        print(stage, windows.returncode, error, passed, flush=True)
        if result == 'ready':
            assert windows.returncode == 0 and passed and not error and (folder/'protection.txt').exists()
            profiles = set((folder/'profile/EBWebView').glob('WV2Profile_rallylens-*'))
            assert len(profiles) == 1
            # A fresh diagnostic must reuse the slot and successfully query again.
            (folder/'ready.txt').rename(folder/'first-ready.txt')
            (folder/'protection.txt').rename(folder/'first-protection.txt')
            second = subprocess.run([run/'Window.exe'],cwd=folder,timeout=40,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            assert second.returncode == 0 and (folder/'ready.txt').exists()
            assert set((folder/'profile/EBWebView').glob('WV2Profile_rallylens-*')) == profiles
            print('Verified profile reuse', flush=True)
        else:
            assert windows.returncode != 0 and not passed and error
            assert not (folder/'protection.txt').exists()
            assert error == result or (result == 'failure' and error in ('CHANNEL','CORE'))


if __name__ == '__main__':
    run()
