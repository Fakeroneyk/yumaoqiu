"""M0 acceptance. All test writes use a private directory beneath .local."""
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(PROJECT/'tools'))
from bundle_check import verify_bundle

APP = PROJECT / 'out' / 'app'
DIAG = 'RallyLens-Diagnostic'
BUILD = sys.argv.pop(2) if len(sys.argv) > 2 and sys.argv[1] == '--build' else None
if BUILD:
    sys.argv.pop(1)
GUI = BUILD is None and os.environ.get('RL_TEST_DESKTOP') == '1'


def digest(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def build_dir():
    key = BUILD or (APP/'current').read_text(encoding='ascii').strip()
    if len(key) != 12 or any(c not in '0123456789abcdef' for c in key):
        raise ValueError('INVALID_BUILD')
    return APP/key


def fault_bundle(test):
    """Check out one private copy for a serial negative test, never a live build."""
    @wraps(test)
    def run(self):
        cls = type(self)
        copy, cls.idle_copy = cls.idle_copy, None
        if copy is None:
            # This is the only shared location. Work, logs and diagnostics
            # remain per test. Do not use a previous process's directory.
            home = Path(tempfile.mkdtemp(prefix="故障副本-", dir=self.root.parent))
            copy = home / "羽迹 离线" / self.bundle.name
            shutil.copytree(self.bundle, copy)
        self.copy = copy
        verify_bundle(copy, self.meta)
        test(self)
        # No finally: leave the evidence alone and retire this copy from
        # the pool if the test, restoration or verification raises.
        verify_bundle(copy, self.meta)
        cls.idle_copy = copy

    return run


class Bundle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.idle_copy = None
        cls.bundle = build_dir()
        cls.meta = verify_bundle(cls.bundle)

    @classmethod
    def tearDownClass(cls):
        verify_bundle(cls.bundle,cls.meta)

    def setUp(self):
        verify_bundle(self.bundle,self.meta)
        home = PROJECT/'.local'/'launch'
        home.mkdir(exist_ok=True, parents=True)
        self.root = Path(tempfile.mkdtemp(prefix='首次 启动-', dir=home))
        self.tmp = self.root/'temp'
        self.tmp.mkdir()
        self.copy = self.root/'羽迹 离线'/self.bundle.name
        self.env = {k: os.environ[k] for k in ('WINDIR', 'SystemRoot')}
        self.env.update(TEMP=str(self.tmp), TMP=str(self.tmp), PATH=str(Path(self.env['WINDIR'])/'System32'))

    def boot(self, location, expect, *, saved=True):
        diag = self.tmp/DIAG/'status.json'
        before = diag.stat().st_mtime_ns if diag.exists() else 0
        proc = subprocess.run([location/'RallyLens.exe','--diagnose'], cwd=self.root, env=self.env,
                              capture_output=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertFalse(proc.stdout or proc.stderr)
        self.assertTrue(diag.is_file(), proc.returncode)
        self.assertGreater(diag.stat().st_mtime_ns, before)
        payload = json.loads(diag.read_bytes())
        self.assertEqual(payload['code'], expect)
        self.assertEqual(proc.returncode == 0, expect == 'OK')
        if expect == 'OK':
            self.assertIs(payload['privacyEnabled'], True)
            self.assertIsInstance(payload['privacySaved'], bool)
            if not payload['readOnly']:
                self.assertIs(payload['privacySaved'], saved)
            self.assertEqual(set(payload), {'code', 'archiveDigest', 'readOnly', 'recordings',
                                            'privacyEnabled', 'privacySaved'})
        else:
            self.assertEqual(set(payload), {'code'})
        self.assertNotIn(str(self.root), str(payload))
        return payload

    def test_01_bundle(self):
        paths = {p.relative_to(self.bundle).as_posix() for p in self.bundle.rglob('*') if p.is_file()}
        self.assertEqual(set(self.meta['files'])|{'bundle.json'}, paths)
        self.assertTrue({'RallyLens.exe','core/RallyCore.exe','WebView2Loader.dll'} <= paths)
        for path, expected in self.meta['files'].items():
            self.assertEqual(digest(self.bundle/path),expected)
            self.assertNotIn((self.bundle/path).suffix.lower(), ('.py','.ps1','.pdb','.mp4','.key','.sqlite','.log'))
        self.assertNotIn(str(PROJECT), str(self.meta))
        self.assertEqual(self.meta['files'].get('core/media/ffmpeg.exe'),
                         '0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c')
        self.assertEqual(self.meta['files'].get('core/media/ffprobe.exe'),
                         '758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb')

    @fault_bundle
    def test_01_reject_extra_before_start(self):
        from unittest.mock import patch
        folder = self.copy
        (folder/'core'/'unlisted.txt').write_bytes(b'extra')
        class Untrusted(Bundle):
            pass
        with patch(__name__+'.build_dir',return_value=folder), patch('subprocess.run') as calls:
            with self.assertRaisesRegex(ValueError,'membership'):
                Untrusted.setUpClass()
            calls.assert_not_called()
        (folder/'core/unlisted.txt').rename(self.root/'unlisted.txt')

    def test_02_isolated_core(self):
        work = self.root/'工作区'
        work.mkdir()
        record = {'v':1,'op':'archive.status','id':'first','rev':None,'archive':None,'body':{}}
        request = (json.dumps(record)+'\n').encode()
        identities = []
        for _ in range(2):
            run = subprocess.run([self.bundle/'core/RallyCore.exe'],cwd=work,env=self.env,
                                 input=request,capture_output=True,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual((run.returncode,run.stderr),(0,b''))
            result = json.loads(run.stdout)
            self.assertTrue(result['ok'])
            self.assertEqual(result['id'],'first')
            self.assertFalse(result['result']['readOnly'])
            self.assertEqual(result['result']['recordings'],0)
            identities.append(result['result']['archive'])
        self.assertRegex(identities[0], r'^[0-9a-f]{32}$')
        self.assertEqual(*identities)

    @unittest.skipUnless(GUI,'explicit Windows desktop test required')
    def test_03_desktop(self):
        shutil.copytree(self.bundle,self.copy)
        first = self.boot(self.copy,'OK')
        self.assertEqual(first['recordings'],0)
        self.assertFalse(first['readOnly'])
        self.assertRegex(first['archiveDigest'],r'^[a-f0-9]{64}$')
        again = self.boot(self.copy,'OK')
        self.assertEqual(first['archiveDigest'],again['archiveDigest'])

    @unittest.skipUnless(GUI,'explicit Windows desktop test required')
    @fault_bundle
    def test_04_incomplete_distribution(self):
        for rel, code in [('WebView2Loader.dll','RUNTIME'),('core/RallyCore.exe','CORE')]:
            p = self.copy/rel
            p.rename(self.root/p.name)
            self.boot(self.copy,code)
            (self.root/p.name).rename(p)
        core = self.copy/'core/RallyCore.exe'
        with core.open('ab') as out:
            out.write(b'altered')
        self.boot(self.copy,'RESOURCE')
        self.assertFalse((self.tmp/DIAG/'work'/'archive').exists())
        core.rename(self.root/'altered-core.exe')
        shutil.copyfile(self.bundle/'core/RallyCore.exe',core)


    @unittest.skipUnless(GUI,'explicit Windows desktop test required')
    def test_05_against_live_writer_and_corrupt_archive(self):
        # Use the real bundled service to hold the write lease, then open the
        # diagnostic desktop on the same private archive. No fabricated UI results.
        import threading
        folder = self.tmp/DIAG/'work'
        folder.mkdir(parents=True)
        request = b'{"v":1,"op":"archive.status","id":"hold","rev":null,"archive":null,"body":{}}\n'
        with subprocess.Popen([self.bundle/'core/RallyCore.exe'],cwd=folder,env=self.env,
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              creationflags=subprocess.CREATE_NO_WINDOW) as owner:
            timer = threading.Timer(60,owner.kill)
            timer.start()
            try:
                owner.stdin.write(request)
                owner.stdin.flush()
                status = json.loads(owner.stdout.readline())
                self.assertFalse(status['result']['readOnly'])
                locked = self.boot(self.bundle,'OK')
                self.assertTrue(locked['readOnly'])
                self.assertIs(locked['privacySaved'], False)
                expected = hashlib.sha256(status['result']['archive'].encode()).hexdigest()
                self.assertEqual(locked['archiveDigest'],expected)
            finally:
                owner.stdin.close()
                owner.wait(timeout=10)
                timer.cancel()
        fresh = self.boot(self.bundle,'OK')
        self.assertEqual(fresh['archiveDigest'],expected)
        self.assertFalse(fresh['readOnly'])
        commit = folder/'archive'/'commits'/'000000000000.json'
        commit.rename(folder/'isolated-original.json')
        before = {p:digest(p) for p in folder.rglob('*') if p.is_file()}
        self.boot(self.bundle,'ARCHIVE')
        self.assertEqual(before,{p:digest(p) for p in folder.rglob('*') if p.is_file()})

    @unittest.skipUnless(GUI,'explicit Windows desktop test required')
    @fault_bundle
    def test_06_extra_components_and_environment_overrides(self):
        self.env['WEBVIEW2_BROWSER_EXECUTABLE_FOLDER'] = str(self.root/'absent')
        self.env['WEBVIEW2_USER_DATA_FOLDER'] = str(self.root/'redirect')
        self.boot(self.copy,'OK')
        self.assertFalse((self.root/'redirect').exists())
        (self.copy/'core'/'extra.dll').write_bytes(b'unexpected')
        self.boot(self.copy,'RESOURCE')
        (self.copy/'core/extra.dll').rename(self.root/'extra.dll')


    @unittest.skipUnless(GUI,'explicit Windows desktop test required')
    @fault_bundle
    def test_07_runtime_notices_and_asset_names(self):
        for rel in ('licenses/unlisted.txt', '@app.js'):
            extra = self.copy/rel
            extra.write_bytes(b'not part of the build')
            self.boot(self.copy,'RESOURCE')
            extra.rename(self.root/extra.name)
        verify_bundle(self.copy)
        extra_dir = self.copy/'core'/'extra-dir'
        extra_dir.mkdir()
        with self.assertRaisesRegex(ValueError,'Unexpected bundle directory'):
            verify_bundle(self.copy)
        self.boot(self.copy,'RESOURCE')
        extra_dir.rename(self.root/'extra-dir')
        license_path = self.copy/'licenses'/'WebView2-NOTICE.txt'
        license_path.rename(self.root/license_path.name)
        self.boot(self.copy,'RESOURCE')
        license_path.write_bytes(b'damaged')
        self.boot(self.copy,'RESOURCE')
        self.assertFalse((self.tmp/DIAG/'work').exists())
        license_path.rename(self.root/'damaged-notice.txt')
        (self.root/license_path.name).rename(license_path)


    @unittest.skipUnless(GUI,'explicit Windows desktop test required')
    def test_08_bad_privacy_record_preserves_archive(self):
        first = self.boot(self.bundle,'OK')
        work = self.tmp/DIAG/'work'
        policies = list((work/'privacy').glob('*.rlp'))
        self.assertEqual(len(policies), 1)
        self.assertEqual(hashlib.sha256(policies[0].stem.encode('ascii')).hexdigest(), first['archiveDigest'])
        archive = work/'archive'
        before = {p:digest(p) for p in archive.rglob('*') if p.is_file()}
        # Only this test's own newly created preference is damaged.
        record = policies[0]
        original = record.read_bytes()
        self.assertGreater(len(original), 5)
        held = record.rename(self.root/'isolated-preference.rlp')
        missing = self.boot(self.bundle,'OK',saved=False)
        self.assertEqual(missing['archiveDigest'],first['archiveDigest'])
        self.assertFalse(record.exists())
        self.assertEqual(held.read_bytes(),original)
        self.assertEqual(before,{p:digest(p) for p in archive.rglob('*') if p.is_file()})
        record.write_bytes(original[:5])
        for _ in range(2):
            again = self.boot(self.bundle,'OK',saved=False)
            self.assertEqual(again['archiveDigest'],first['archiveDigest'])
            self.assertEqual(record.read_bytes(),original[:5])
            self.assertEqual(before,{p:digest(p) for p in archive.rglob('*') if p.is_file()})

    @unittest.skipUnless(GUI,'explicit Windows desktop test required')
    def test_09_native_confirmation_and_second_window(self):
        # A private test runner loads the actual StudioWindow from the unchanged
        # application. Give that runner its own byte-identical core and SDK.
        fixture = self.root/'client'
        fixture.mkdir()
        for rel, sha in self.meta['files'].items():
            if rel.startswith('core/') or rel.endswith('.dll'):
                target = fixture/rel
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(self.bundle/rel,target)
                self.assertEqual(digest(target),sha)
        csc = Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        driver = fixture/'PrivacyWindow.exe'
        subprocess.run([csc, '/nologo','/target:exe','/langversion:5','/platform:x64',
                        '/warnaserror','/utf8output','/codepage:65001','/r:System.Windows.Forms.dll',
                        '/r:System.Drawing.dll','/r:Microsoft.Web.WebView2.Core.dll',
                        '/r:Microsoft.Web.WebView2.WinForms.dll','/out:'+driver.name,
                        Path(__file__).with_name('PrivacyWindow.cs').resolve()],
                        cwd=fixture,timeout=30,check=True)
        verify_bundle(self.bundle,self.meta)
        base = self.tmp/DIAG
        base.mkdir()
        def run(mode):
            return subprocess.Popen([driver, self.bundle/'RallyLens.exe', mode], cwd=base,
                                    env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        with run('main') as owner, run('viewer') as reader:
            try:
                out,err = owner.communicate(timeout=70)
                second,errors = reader.communicate(timeout=45)
            finally:
                for p in (owner,reader):
                    if p.poll() is None:
                        p.kill()
            results = [data.decode('ascii','replace') for data in (out,err,second,errors)]
            self.assertEqual((owner.returncode,reader.returncode),(0,0),results)
            self.assertFalse(err or errors)
            self.assertIn('PASS main',results[0])
            self.assertIn('PASS viewer',results[2])
        # The writer exits while privacy is relaxed. A real clean boot of
        # that same archive must re-enable protection.
        again = self.boot(self.bundle,'OK')
        self.assertFalse(again['readOnly'])
        ids = list((base/'work/privacy').glob('*.rlp'))
        self.assertEqual(len(ids),1)
        self.assertEqual(hashlib.sha256(ids[0].stem.encode('ascii')).hexdigest(),again['archiveDigest'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
