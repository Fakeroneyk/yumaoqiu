"""TEST-115A t01. Run in an isolated project copy under .local/115a."""
import base64
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import _winapi


ROOT = Path(__file__).absolute().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import build_guide as guide


SOURCE = "tools/build_guide.py"
FILES = (guide.D3, guide.PRODUCT, guide.TECH, SOURCE, "src/core/rl_files.py")
UI = {
    "components/rl_guide/index.html": (
        b'<!doctype html><head><meta charset="utf-8"><!--CSP--><!--STYLE--></head>'
        b'<body><!--DATA--><!--SCRIPT--></body>'
    ),
    "components/rl_guide/guide.css": b"body {\r\n  color: black;\r\n}",
    "components/rl_guide/guide.js": b'"use strict";\r\n',
}
FIXTURE = False
REPORT = {}


def checksum(raw):
    return sha256(raw).hexdigest()


def serialize(manifest):
    return json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def snapshot(directory):
    return {p.name: (p.stat().st_mtime_ns, checksum(p.read_bytes())) for p in directory.iterdir()}


def execute(directory, *args):
    return subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", SOURCE, *args],
        cwd=directory, capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
    )


class GuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        locks = ExitStack()
        cls.addClassCleanup(locks.close)
        guide.files.require_local(ROOT)
        for path in (*reversed(ROOT.parents), ROOT):
            if path != Path(ROOT.anchor):
                guide.pin(locks, path)
        local = guide.pin(locks, ROOT / ".local", create=True)
        parent = guide.pin(locks, local / "115a", create=True)
        cls.work = guide.pin(locks, Path(tempfile.mkdtemp(dir=parent)))
        print(cls.work.relative_to(ROOT).as_posix(), flush=True)
        cls.sources = {name: guide.files.read(ROOT / name, 2**21)
                       for name in FILES + (() if FIXTURE else tuple(UI))}
        if FIXTURE:
            cls.sources.update(UI)
        cls.product = cls.sources[guide.PRODUCT].decode()
        cls.technical = cls.sources[guide.TECH].decode()
        REPORT.update(fixture=FIXTURE, python=sys.version.split()[0],
                      inputs={name: checksum(raw) for name, raw in cls.sources.items()},
                      test_sha256=checksum(Path(__file__).read_bytes()))

    def project(self, changes=None):
        directory = Path(tempfile.mkdtemp(dir=self.work))
        for name, raw in (self.sources | (changes or {})).items():
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(raw)
        return directory

    def reject(self, project, *args):
        result = execute(project, *args)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)
        self.assertTrue(result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertNotIn(os.fsencode(ROOT), result.stderr)

    def assert_rows(self, rows):
        categories = {"后场技术": 18, "步法": 16, "发接发": 5, "网前技术": 14,
                      "中场技术": 4, "反手技术": 7, "进阶技战术": 9}
        self.assertEqual([r["cat"] for r in rows], list(Counter(categories).elements()))
        self.assertEqual(Counter(r["tier"] for r in rows), {"自动候选": 42, "需复核": 25, "仅教学": 6})
        self.assertEqual([r["id"] for r in rows if r["tier"] == "仅教学"],
                         "T53 T65 T67 T71 T72 T73".split())
        self.assertIn("教练确认的脚序", rows[27]["drill"])
        self.assertIn("术语待确认", rows[52]["look"])
        self.assertIn("只复看已有救球录像", rows[72]["look"])
        self.assertIn("只做站立防守", rows[72]["drill"])
        self.assertIn("不扑地", rows[72]["drill"])
        # Compare the final JSON directly with the two frozen pages, without
        # using the builder's extraction routines to obtain expected values.
        skills = json.loads(re.search(r"const skills=window.coachData=(.+)", self.product)[1])
        tiers = json.loads(re.search(r"const evidence11=(.+)", self.product)[1])
        details = re.findall(r'<details><summary><span class="mono">(T\d\d)</span>(.*?)'
                             r'</summary><dl>(.*?)</dl></details>', self.technical)
        fields = dict(zip("观察点 易混淆 取证条件 建议机位 动作口令 练习 复测".split(),
                          "look risk need view cue drill metric".split(), strict=True))
        for i, (row, skill, detail) in enumerate(zip(rows, skills, details, strict=True), 1):
            code, tier, need = tiers[skill["name"]]
            self.assertEqual(code, f"T{i:02}")
            self.assertEqual(row, dict(skill, id=code, tier=tier, need=need))
            self.assertEqual(detail[0], code)
            self.assertEqual(unescape(detail[1]), f'　{row["name"]}<small>{row["group"]} · {tier}</small>')
            self.assertEqual(unescape(detail[2]),
                             "".join(f"<dt>{key}</dt><dd>{row[attr]}</dd>" for key, attr in fields.items()))

    def test_build_twice(self):
        project = self.project()
        result = execute(project)
        self.assertEqual(result.returncode, 0, result.stderr)
        version, digest = result.stdout.decode().splitlines()
        self.assertRegex(version, r"^[0-9a-f]{12}$")
        directory = project / "out/guide" / version
        before = snapshot(directory)
        self.assertEqual(set(before), {"羽迹-技术库.html", "manifest.json"})
        raw = (directory / "羽迹-技术库.html").read_bytes()
        self.assertEqual(checksum(raw), digest)
        page = raw.decode()
        payload = re.search(r'<script type="application/json" id="skills">(.*?)</script>', page)[1]
        rows = json.loads(payload)
        self.assert_rows(rows)
        self.assertFalse(re.search(r"[<>&]", payload))
        for tag, filename in (("script", "guide.js"), ("style", "guide.css")):
            content = self.sources["components/rl_guide/" + filename].decode().replace("\r\n", "\n").replace("\r", "\n")
            self.assertIn(f"<{tag}>{content}</{tag}>", page)
            token = base64.b64encode(sha256(content.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{token}'", page)
        for directive in ("default-src", "connect-src", "base-uri", "form-action"):
            self.assertIn(f"{directive} 'none'", page)
        manifest = dict(html="羽迹-技术库.html", sha256=digest, count=73,
                        inputs=REPORT["inputs"], data_sha256=checksum(payload.encode()),
                        categories=Counter(r["cat"] for r in rows), tiers=Counter(r["tier"] for r in rows))
        self.assertEqual(version, checksum(serialize(manifest))[:12])
        manifest["build"] = version
        self.assertEqual((directory / "manifest.json").read_bytes(), serialize(manifest) + b"\n")
        again = execute(project)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, result.stdout)
        self.assertEqual(snapshot(directory), before)
        self.assertEqual([p.name for p in directory.parent.iterdir()], [version])
        for name, original in self.sources.items():
            self.assertEqual((project / name).read_bytes(), original)
        REPORT.update(manifest=manifest, artifact=directory.relative_to(self.work).as_posix())

    def test_cli_rejects_wrong_sources_and_arguments(self):
        for name in (guide.D3, guide.PRODUCT, guide.TECH, *UI):
            with self.subTest(name=name):
                project = self.project({name: self.sources[name] + b" " if name not in UI else b""})
                self.reject(project)
                self.assertFalse((project / "out").exists())
        project = self.project()
        self.reject(project, "other.html")
        self.assertFalse((project / "out").exists())

    def test_invalid_dictionary(self):
        for source, replacements in (
            (self.product, [
                ('{"cat":', '{"cat":"步法","cat":'),
                ('evidence11={', 'evidence11={"直线高远球":[],'),
                ('"cat":"后场技术"', '"cat":"步法"'),
                ('"group":"高远球"', '"extra":"高远球"'),
                ('"name":"直线高远球"', '"name":"斜线高远球"'),
                ('"cue":"', '"cue":"错'),
                ('["T01", "自动候选"', '["T01", "仅教学"'),
                ('["T01", "自动候选"', '["T00", "自动候选"'),
                ('window.coachData=[', 'window.coachData=[{},'),
                ('window.coachData=[', 'window.coachData=!['),
            ]),
            (self.technical, [
                ('>T01</span>', '>T02</span>'),
                ('　直线高远球<small>', '　斜线高远球<small>'),
                ('高远球 · 自动候选', '高远球 · 需复核'),
                ('<dt>观察点</dt>', '<dt>观察点</dt><dd>多余</dd><dt>观察点</dt>'),
                ('<dt>复测</dt>', ''),
                ('<dt>取证条件</dt><dd>', '<dt>取证条件</dt><dd>错'),
                ('<h3 id="cat0">后场技术', '<h3 id="cat0">其他类别'),
                ('<h3 id="cat0">', '<h3 id="cat1">'),
            ]),
        ):
            for old, new in replacements:
                with self.subTest(old=old, new=new):
                    self.assertIn(old, source)
                    bad = source.replace(old, new, 1)
                    with self.assertRaises(ValueError):
                        if source is self.product:
                            guide.combine(bad, self.technical)
                        else:
                            guide.combine(self.product, bad)
        pair = re.search(r"<dt>练习</dt><dd>([^<]+)</dd>", self.technical)
        empty = pair[0].replace(pair[1], " ")
        with self.assertRaises(ValueError):
            guide.combine(self.product.replace(pair[1], " "), self.technical.replace(pair[0], empty))

    def test_script_boundary(self):
        template, css, js = (v.decode() for v in UI.values())
        data = ['</ScRiPt><script>&<!--SCRIPT-->']
        output, _ = guide.render(template, css, js, data)
        payload = output.decode().split('id="skills">')[1].split("</script>")[0]
        self.assertFalse(re.search("[<>&]", payload))
        self.assertEqual(json.loads(payload), data)
        for substitutions in (
            (template.replace("<!--CSP-->", ""), css, js),
            (template + "<!--DATA-->", css, js),
            (template + "<script></script>", css, js),
            (template, css + "</Style>", js),
            (template, css, js + "</ScRiPt>"),
        ):
            with self.assertRaises(ValueError):
                guide.render(*substitutions, data)

    def test_refuses_existing_conflicts(self):
        project = self.project()
        first = execute(project)
        self.assertEqual(first.returncode, 0, first.stderr)
        target = project / "out/guide" / first.stdout.decode().splitlines()[0]
        for filename in ("manifest.json", "羽迹-技术库.html", "other.txt"):
            with self.subTest(name=filename):
                item = target / filename
                saved = item.read_bytes() if item.exists() else None
                item.write_bytes(b"untouched")
                before = snapshot(target)
                self.reject(project)
                self.assertEqual(snapshot(target), before)
                if saved:
                    item.write_bytes(saved)

    def test_rejects_junction_and_hard_link(self):
        project = self.project()
        decoy = project / "decoy"
        decoy.mkdir()
        link = project / "out"
        _winapi.CreateJunction(str(decoy), str(link))
        self.assertTrue(link.is_junction())
        self.assertTrue(link.samefile(decoy))
        try:
            self.reject(project)
            self.assertEqual(list(decoy.iterdir()), [])
        finally:
            link.rmdir()
        (decoy / "copy").hardlink_to(project / guide.TECH)
        self.reject(project)
        self.assertFalse(link.exists())

    def test_failed_flush_never_publishes(self):
        project = self.project()
        with ExitStack() as locks, patch.object(os, "fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                guide.publish(locks, project, "123456789abc", {"a": b"a", "b": b"b"})
        self.assertEqual(list((project / "out/guide").iterdir()), [])


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--fixture"]):
        raise SystemExit("只接受 --fixture 或无参数")
    FIXTURE = bool(sys.argv[1:])
    tests = unittest.defaultTestLoader.loadTestsFromTestCase(GuideTests)
    result = unittest.TextTestRunner(verbosity=2).run(tests)
    REPORT.update(tests=result.testsRun, errors=len(result.errors),
                  failures=len(result.failures), skipped=len(result.skipped))
    if hasattr(GuideTests, "work"):
        with (GuideTests.work / "results.json").open("xb") as report:
            report.write(serialize(REPORT) + b"\n")
    raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
