"""Run M0 checks against one selected bundle. Keep failed runs and source hashes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
sys.path.insert(0,str(ROOT/'build-support'))
from production_inputs import snapshot
from bundle_check import verify_bundle

APPS = ROOT/'out/app'
PY = [sys.executable,'-B','-X','utf8']
ISOLATED = [sys.executable,'-I','-B','-X','utf8']


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def sources():
    return snapshot(ROOT, sha)


def scripts():
    paths = [ROOT/x for x in ('tools/test_m0.py','tools/bundle_check.py','tools/measure_startup.py',
                              'tools/observe_offline.py','experiments/exp011/run.py','start.ps1','test.ps1','build.ps1')]
    for name in ('core','ui','desktop','launch','privacy','approval','dispatch','requests','offline','imports','ingest','library'):
        paths.extend((ROOT/'tests'/name).glob('*'))
    paths.extend(p for p in (ROOT/'tests/catalog').rglob('*') if p.suffix in ('.py','.cs','.cjs'))
    paths.extend(p for p in (ROOT/'tests/relink').rglob('*') if p.suffix in ('.py','.cs','.cjs'))
    paths.extend(p for p in (ROOT/'tests/inspection').rglob('*') if p.suffix in ('.py','.cs','.cjs'))
    paths.extend(ROOT/'tests/sample'/name for name in ('fixtures.py','test_capture.py','test_route.py'))
    paths.extend(p for p in (ROOT/'tests/sample_pipe').rglob('*') if p.suffix in ('.py','.cs','.cjs'))
    paths.extend(p for p in (ROOT/'tests/sample_window').rglob('*') if p.suffix in ('.py','.cs','.cjs'))
    return {p.relative_to(ROOT).as_posix():sha(p) for p in sorted(paths) if p.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop',action='store_true',help='launch hidden WebView2 and desktop processes')
    flags = parser.parse_args()
    if sys.platform != 'win32' or not __debug__:
        raise SystemExit('Windows with assertions required')
    key = (APPS/'current').read_text().strip()
    if not re.fullmatch('[0-9a-f]{12}',key):
        raise SystemExit('Invalid build marker')
    bundle = APPS/key
    manifest = bundle/'bundle.json'
    meta = verify_bundle(bundle)
    if meta['sources'] != sources() or meta['build'] != key:
        raise SystemExit('Source or build marker changed. Run ./build.ps1 first.')
    logroot = ROOT/'.local'/'m0-runs'
    logroot.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=logroot))
    print(folder.relative_to(ROOT),flush=True)
    report = dict(build=key, manifest=sha(manifest),sources=meta['sources'],scripts=scripts(),
                  desktop=flags.desktop, checks=[],status='running')
    def save():
        temp = folder/'next'
        temp.write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
        os.replace(temp,folder/'result.json')
    for f in (report['sources'] | report['scripts']):
        if f.endswith('.py'):
            compile((ROOT/f).read_bytes(),f,'exec')
    save()
    core = [*PY,'-W','error','-m','unittest','discover','-s','tests/core','-p','test_*.py','-v']
    checks = [
        ('client-syntax',['node','--check','src/ui/app.js'],{}),
        ('test-syntax',['node','--check','tests/ui/workspace.cjs'],{}),
        ('privacy-syntax',['node','--check','tests/ui/privacy.cjs'],{}),
        ('core-source',core,{}),
        ('core-packaged',['test_core.py' if x=='test_*.py' else x for x in core],{'RL_TEST_CORE':str(bundle/'core/RallyCore.exe')}),
        ('privacy-state', [*PY,'tests/privacy/check.py']+(['--links'] if flags.desktop else []),{}),
        ('requests', [*PY,'tests/requests/check.py'],{}),
        ('approval', [*PY,'tests/approval/check.py']+(['--window'] if flags.desktop else []),{}),
        ('dispatch', [*PY,'tests/dispatch/check.py'],{}),
        ('flow', [*PY,'tests/requests/flow.py'],{}),
        ('offline-tools', [*PY,'tests/offline/check.py'],{}),
        ('desktop', [*PY,'tests/desktop/check.py']+(['--window'] if flags.desktop else []),{}),
        ('ui', ['node','tests/ui/workspace.cjs'],{}),
        ('launch', [*PY,'tests/launch/test_bundle.py'],{'RL_TEST_DESKTOP':str(int(flags.desktop))})
    ]
    checks.extend([
        ('fixtures', [*ISOLATED,'experiments/exp011/run.py'],{}),
        ('library', [*ISOLATED,'-W','error','tests/library/test_library.py','-v'],{}),
        ('ingest', [*ISOLATED,'-W','error','tests/ingest/check.py']+(['--links'] if flags.desktop else []),{}),
        ('import-syntax', ['node','--check','tests/ui/import.cjs'],{}),
        ('import-service', [*ISOLATED,'-W','error','-m','unittest','discover','-s','tests/imports','-v'],{}),
        ('import-pipe', [*ISOLATED,'-W','error','-m','unittest','discover','-s','tests/imports',
                         '-p','test_pipe.py','-v'],{'RL_TEST_CORE':str(bundle/'core/RallyCore.exe')}),
        ('import-roundtrip', [*ISOLATED,'-W','error','tests/imports/roundtrip.py','--packaged'],{})
    ])
    if flags.desktop:
        checks.append(('import-window', [*ISOLATED,'-W','error','tests/imports/window.py'],{}))
        checks.append(('native-picker', [*ISOLATED,'-W','error','tests/imports/picker.py',
                                        '--build',key,'--manifest',report['manifest']],{}))
        checks.append(('library-links', [*ISOLATED,'-W','error','tests/library/check_links.py'],{}))
        checks.append(('flow-native', [*ISOLATED,'tests/requests/flow.py','--build',key,
                                        '--manifest-sha256',report['manifest']],{}))
        checks.append(('offline-observation', [*ISOLATED,'tools/observe_offline.py','--build',key,
                                                 '--manifest-sha256',report['manifest']],{}))
    checks.extend([
        ('catalog-syntax', ['node','--check','tests/catalog/ui/browser.cjs'],{}),
        ('catalog-core', [*ISOLATED,'-W','error','-m','unittest','discover','-s','tests/catalog','-v'],{}),
        ('catalog-host', [*ISOLATED,'-W','error','tests/catalog/host/check.py']+
                         (['--timeout'] if flags.desktop else []),{}),
        ('catalog-ui', ['node','tests/catalog/ui/browser.cjs'],{}),
        ('history-host', [*ISOLATED,'-W','error','tests/catalog/host/history.py']+
                         (['--timeout'] if flags.desktop else []),{}),
        ('history-ui', ['node','tests/catalog/ui/history.cjs'],{}),
        ('quality-host', [*ISOLATED,'-W','error','tests/catalog/host/quality.py']+
                         (['--links'] if flags.desktop else []),{}),
        ('quality-session-pipe', [*ISOLATED,'-W','error','tests/catalog/quality_session.py'],{})
    ])
    # Separate disposable archives and deadlines for transfer and both interruptions.
    for scenario in ('transfer', 'transfer-before', 'transfer-recovery'):
        checks.append(('quality-' + scenario,
                       [*ISOLATED, '-W', 'error', 'tests/catalog/quality_session.py', '--' + scenario], {}))
    if flags.desktop:
        checks.append(('catalog-window', [*ISOLATED,'-W','error','tests/catalog/window.py'],{}))
        checks.append(('history-window', [*ISOLATED,'-W','error','tests/catalog/history_window.py'],{}))
    checks.extend([
        ('relink-syntax', ['node','--check','tests/relink/ui/browser.cjs'],{}),
        ('relink-sources', [*ISOLATED,'-W','error','tests/relink/test_sources.py']+
                           (['--links'] if flags.desktop else []),{}),
        ('relink-core', [*ISOLATED,'-W','error','tests/relink/test_relink.py'],{}),
        ('relink-host', [*ISOLATED,'-W','error','tests/relink/host/check.py'],{}),
        ('relink-ui', ['node','tests/relink/ui/browser.cjs'],{}),
        ('relink-pipe', [*ISOLATED,'-W','error','tests/relink/wire.py','--packaged'],{})
    ])
    if flags.desktop:
        checks.append(('relink-window', [*ISOLATED,'-W','error','tests/relink/window.py'],{}))
    checks.extend([
        ('inspection-syntax', ['node','--check','tests/inspection/ui/browser.cjs'],{}),
        ('inspection-inputs', [*ISOLATED,'-W','error','tests/inspection/test_inputs.py'],{}),
        ('inspection-media', [*ISOLATED,'-W','error','tests/inspection/test_media.py'],{}),
        ('inspection-session', [*ISOLATED,'-W','error','tests/inspection/test_session.py'],{}),
        ('inspection-host', [*ISOLATED,'-W','error','tests/inspection/host/check.py'],{}),
        ('inspection-ui', ['node','tests/inspection/ui/browser.cjs'],{}),
        ('inspection-pipe', [*ISOLATED,'-W','error','tests/inspection/wire.py','--packaged'],{})
    ])
    if flags.desktop:
        checks.append(('inspection-window', [*ISOLATED,'-W','error','tests/inspection/window.py'],{}))
    for group,script in (
            ('capture', 'sample/test_capture.py'), ('route', 'sample/test_route.py'),
            ('inputs', 'sample_pipe/test_inputs.py'), ('jobs', 'sample_pipe/test_jobs.py'),
            ('ranges', 'sample_pipe/ranges.py'), ('protocol', 'sample_pipe/protocol.py')):
        checks.append(('sample-'+group, [*ISOLATED,'-W','error','tests/'+script],{}))
    checks.append(('sample-pipe', [*ISOLATED,'-W','error','tests/sample_pipe/wire.py','--packaged'],{}))
    checks.append(('sample-client', [*ISOLATED,'-W','error','tests/sample_pipe/client.py'],{}))
    for name in ('host','resource'):
        checks.append(('playback-'+name, [*ISOLATED,'-W','error','tests/sample_window/'+name+'.py'],{}))
    checks.append(('playback-ui', ['node','tests/sample_window/ui/browser.cjs'],{}))
    checks.append(('quality-ui', ['node','tests/sample_window/ui/quality.cjs'],{}))
    checks.append(('quality-exit', [*ISOLATED,'-W','error','tests/sample_window/quality_exit.py'],{}))
    checks.append(('quality-session', [*ISOLATED,'-W','error','tests/sample_pipe/test_review_session.py'],{}))
    checks.append(('quality-wire', [*ISOLATED,'-W','error','tests/sample_pipe/quality_wire.py','--packaged'],{}))
    for name in ('encoding','markers','sound'):
        checks.append(('playback-'+name, [*ISOLATED,'-W','error','tests/sample_window/test_'+name+'.py'],{}))
    if flags.desktop:
        checks.append(('playback-window', [*ISOLATED,'-W','error','tests/sample_window/window.py'],{}))
        # Each window gets its own deadline and receipt.
        for mode in ('silent','44100','48000'):
            checks.append(('playback-audio-'+mode,
                           [*ISOLATED,'-W','error','tests/sample_window/sound.py',mode],{}))
        checks.append(('playback-transfer', [*ISOLATED,'-W','error','tests/sample_window/transfer.py'],{}))
        checks.append(('quality-window', [*ISOLATED,'-W','error','tests/sample_window/quality.py'],{}))
        # Run the foreground-only confirmation while the interactive run starts,
        # before the other test windows have opened and closed.
        checks.insert(0, ('quality-review-window', [*ISOLATED,'-W','error','tests/sample_window/test_review_window.py'],{}))
    for name,command,extra in checks:
        verify_bundle(bundle,meta)
        if (APPS/'current').read_text().strip()!=key:
            raise SystemExit('Build selection changed')
        env = os.environ.copy()
        for var in ('RL_TEST_CORE','RL_TEST_DESKTOP','PYTHONPATH','PYTHONHOME'):
            env.pop(var,None)
        env.update(extra)
        start = time.monotonic()
        log = folder/(name+'.log')
        with log.open('xb') as out:
            try:
                code = subprocess.run(command,cwd=ROOT,env=env,stdin=subprocess.DEVNULL,
                                      stdout=out,stderr=subprocess.STDOUT,timeout=200).returncode
            except subprocess.TimeoutExpired:
                code = 'timeout'
            except OSError as err:
                code = type(err).__name__
        report['checks'].append(dict(test=name,exit=code,sha256=sha(log),seconds=round(time.monotonic()-start,3)))
        print(name,code,flush=True)
        save()
    failed = [r['test'] for r in report['checks'] if r['exit'] != 0]
    if scripts() != report['scripts'] or sources() != report['sources'] or (APPS/'current').read_text().strip()!=key:
        failed.append('source changed')
    try:
        verify_bundle(bundle,meta)
        if sha(manifest) != report['manifest']:
            failed.append('bundle changed')
    except (OSError, ValueError, TypeError, KeyError):
        failed.append('bundle changed')
    report.update(failed=failed,status='failed' if failed else 'pass')
    save()
    if failed:
        raise SystemExit('Failed: '+', '.join(failed))
    print('M0 development checks passed. Desktop tests:',flags.desktop)


if __name__ == '__main__':
    main()
