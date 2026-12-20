"""Only tiny, newly created local fixtures. No original launch directories."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import cleanup_test_copies as c
from bundle_check import REQUIRED


class HistoricCopies(unittest.TestCase):
    def setUp(self):
        home = ROOT / ".local" / "maintenance"
        home.mkdir(exist_ok=True)
        self.assertFalse(home.is_symlink() or home.is_junction())
        self.root = Path(tempfile.mkdtemp(prefix="history-", dir=home))
        self.local = self.root / ".local"
        self.launch = self.local / "launch"
        self.launch.mkdir(parents=True)
        self.source = self.root / "out/app/0123456789ab"
        self.pins = {key: (4, c.history.digest(b"tool")) for key in c.PINS}
        for attr, value in (("ROOT", self.root), ("LOCAL", self.local), ("PINS", self.pins), ("AGE", 0)):
            self.enterContext(patch.object(c, attr, value))
        files = {}
        for key in REQUIRED | {c.history.NOTICE} | {"core/media/" + key for key in self.pins}:
            path = self.source / key
            path.parent.mkdir(exist_ok=True, parents=True)
            data = b"tool" if path.name in self.pins else key.encode("ascii")
            path.write_bytes(data)
            files[key] = hashlib.sha256(data).hexdigest()
        manifest = json.dumps(dict(build=self.source.name, files=files)).encode()
        (self.source / "bundle.json").write_bytes(manifest)
        self.manifest = c.history.digest(manifest)
        self.log = self.enterContext((self.root / "receipt").open("x", encoding="utf8"))
        self.serial = 0

    def run_case(self, kind, desktop=True, duplicate=False):
        self.serial += 1
        parent = (self.local / "m0-runs" / f"tmp{self.serial:08d}" if desktop else
                  self.local / "builds" / self.source.name)
        parent.mkdir(parents=True)
        log = parent / ("launch.log" if desktop else "preflight.log")
        log.touch()
        time.sleep(0.02)
        name = ("故障副本-" if kind == "restored" else "首次 启动-") + f"{self.serial:08d}"
        run = self.launch / name
        client = (run if kind == "01" else run / "羽迹 离线") / self.source.name
        shutil.copytree(self.source, client)
        if kind == "01":
            (run / "temp").mkdir()
            (client / "core/unlisted.txt").write_bytes(b"extra")
        elif kind != "restored":
            diag = run / "temp/RallyLens-Diagnostic"
            diag.mkdir(parents=True)
            (diag / "status.json").write_bytes(b'{"code":"RESOURCE"}')
            if kind == "04":
                with (client / c.history.CORE).open("ab") as f:
                    f.write(b"altered")
            elif kind == "06":
                for path in (diag / "work", diag / "browser", run / "%SystemDrive%"):
                    path.mkdir()
                (client / "core/extra.dll").write_bytes(b"unexpected")
            elif kind == "07":
                notice = client / c.history.NOTICE
                shutil.copyfile(notice, run / notice.name)
                notice.write_bytes(b"damaged")
                (run / "extra-dir").mkdir()
                for key in ("@app.js", "unlisted.txt"):
                    (run / key).write_bytes(b"not part of the build")
        if duplicate:
            shutil.copytree(run, self.launch / "故障副本-dup00001")
        lines = []
        for i, case in enumerate(c.history.CASES):
            outcome = "ok" if desktop or i < 3 else "skipped 'explicit Windows desktop test required'"
            lines.append(f"test_{case} (__main__.Bundle.test_{case}) ... {outcome}")
        lines.extend(["", "-" * 70, "Ran 10 tests in 3.100s", "", "OK" if desktop else "OK (skipped=7)"])
        time.sleep(0.02)
        log.write_bytes(("\n".join(lines) + "\n").encode())
        if desktop:
            check = dict(test="launch", exit=0, sha256=c.history.digest(log.read_bytes()))
            report = dict(desktop=True, build=self.source.name, manifest=self.manifest, checks=[check],
                          status="pass", failed=[])
            (parent / "result.json").write_bytes(json.dumps(report).encode())
        return run, client, log

    def pair(self, kind="restored", **options):
        run, client, log = self.run_case(kind, **options)
        latest = self.run_case(kind)[1]
        return run, client, log, latest

    def test_five_layouts_and_repeated_inventory(self):
        for kind in ("restored", "01", "04", "06", "07"):
            with self.subTest(kind=kind):
                run, client, proof, latest = self.pair(kind, desktop=kind != "01")
                item, = c.inventory()
                self.assertEqual((item[0], item[4]), ("history-" + kind, client / "core/media"))
                before = {p: p.read_bytes() for p in run.rglob("*") if p.is_file() and p.name not in self.pins}
                c.retire(item, None)
                self.assertEqual(set(os.listdir(item[4])), self.pins.keys())
                c.retire(item, self.log)
                self.assertEqual(os.listdir(item[4]), [])
                self.assertEqual(before, {p: p.read_bytes() for p in before})
                self.assertTrue(proof.is_file())
                for key in self.pins:
                    for path in (latest, self.source):
                        self.assertEqual((path / "core/media" / key).read_bytes(), b"tool")
                self.assertEqual(list(c.inventory()), [])
        rows = [json.loads(line) for line in Path(self.log.name).read_text(encoding="utf8").splitlines()]
        self.assertEqual(len(rows), 10)
        for a, b in zip(rows[::2], rows[1::2]):
            self.assertEqual(a["manifest"], self.manifest)
            self.assertEqual(a["verified"], b["retired"])

    def reject(self, item):
        with self.assertRaises(c.REJECT):
            c.retire(item, self.log)
        self.assertEqual(self.log.tell(), 0)
        self.assertEqual(set(os.listdir(item[4])), self.pins.keys())

    def test_keep_recent_and_duplicate(self):
        self.pair(duplicate=True)
        self.assertEqual(list(c.inventory()), [])
        run, client, log, latest = self.pair("01")
        with patch.object(c, "AGE", 3600):
            self.assertEqual(list(c.inventory()), [])
        item, = c.inventory()
        (run / ".keep").touch()
        self.reject(item)
        self.assertEqual(list(c.inventory()), [])

    def test_missing_wrong_or_failed_proof(self):
        run, client, log, latest = self.pair("04")
        item, = c.inventory()
        report = log.parent / "result.json"
        original = json.loads(report.read_bytes())
        for values in ({"manifest": "a" * 64}, {"build": "0" * 12}, {"failed": ["launch"]},
                       {"checks": original["checks"] * 2}, {"desktop": False},
                       {"checks": [dict(original["checks"][0], exit=False)]},
                       {"checks": [dict(original["checks"][0], exit=1)]}):
            report.write_bytes(json.dumps(dict(original, **values)).encode())
            self.reject(item)
            self.assertEqual(list(c.inventory()), [])
        report.write_bytes(json.dumps(original).encode())
        log.write_bytes(log.read_bytes().replace(b"... ok", b"... FAIL"))
        self.reject(item)
        log.rename(log.with_suffix(".held"))
        self.reject(item)

    def test_preflight_cannot_prove_desktop(self):
        self.pair("06", desktop=False)
        self.assertEqual(list(c.inventory()), [])

    def test_reject_unknown_damage_and_diagnostic(self):
        run, client, log, latest = self.pair("07")
        item, = c.inventory()
        (run / "WebView2-NOTICE.txt").write_bytes(b"invalid")
        self.reject(item)
        (run / "temp/RallyLens-Diagnostic/status.json").write_bytes(b'{"code":"OTHER"}')
        self.assertEqual(list(c.inventory()), [])

    def test_unexpected_change_and_missing_tool(self):
        run, client, log, latest = self.pair("04")
        item, = c.inventory()
        core = client / c.history.CORE
        before = core.stat()
        core.write_bytes(b"wrong base-altered")
        os.utime(core, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.reject(item)
        tool = item[4] / "ffprobe.exe"
        tool.rename(self.root / "held")
        self.assertEqual(list(c.inventory()), [])
        with self.assertRaises(c.REJECT):
            c.retire(item, self.log)
        self.assertTrue((item[4] / "ffmpeg.exe").is_file())

    def test_changed_source(self):
        self.pair()
        item, = c.inventory()
        (self.source / "core/media/ffprobe.exe").write_bytes(b"oops")
        self.reject(item)

    def test_reject_before_deleting_either_tool(self):
        run, client, log, latest = self.pair("06")
        item, = c.inventory()
        tool = item[4] / "ffprobe.exe"
        with tool.open("rb"):
            self.reject(item)
        Path(str(tool) + ":note").write_bytes(b"keep")
        self.reject(item)
        os.link(item[4] / "ffmpeg.exe", self.root / "second")
        self.reject(item)
        self.assertEqual((item[4] / "ffmpeg.exe").read_bytes(), b"tool")

    def test_ambiguous_window(self):
        run, client, log = self.run_case("restored")
        self.run_case("restored")
        item, = c.inventory()
        os.utime(log, None)
        self.assertEqual(list(c.inventory()), [])
        self.reject(item)


if __name__ == "__main__":
    unittest.main(verbosity=2)
