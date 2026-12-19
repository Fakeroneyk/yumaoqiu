"""TEST-112A s08. Exercise the builder only in fresh projects below .local/112a."""
import base64
from contextlib import ExitStack
from hashlib import sha256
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
import build_scorebook as book


SOURCE = "tools/build_scorebook.py"
FILES = (book.D3, book.PRODUCT, book.TECH, SOURCE, "src/core/rl_files.py")
UI = {
    "components/rl_scorebook/index.html": (
        b'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><!--CSP-->'
        b'<!--STYLE--></head><body><svg><use href="#local"/></svg><!--LEDGER--><!--PAGE--></body></html>'
    ),
    "components/rl_scorebook/book.css": b"body {\r\n  color: black;\r\n}\r\n",
    "components/rl_scorebook/ledger.js": b"'use strict';\r\nconst totals = [0, 0]\r",
    "components/rl_scorebook/page.js": b"'use strict';\nconst first = totals[0]\n",
}
FIXTURE = False
REPORT = {}


def digest(raw):
    return sha256(raw).hexdigest()


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def snapshot(directory):
    return {p.name: (p.stat().st_mtime_ns, digest(p.read_bytes())) for p in directory.iterdir()}


def execute(project, *args, cwd=None):
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(project / SOURCE), *args]
    return subprocess.run(cmd, cwd=cwd or project, capture_output=True, timeout=30,
                          creationflags=subprocess.CREATE_NO_WINDOW)


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        locks = ExitStack()
        cls.addClassCleanup(locks.close)
        book.files.require_local(ROOT)
        for path in (*reversed(ROOT.parents), ROOT):
            if path != Path(ROOT.anchor):
                book.pin(locks, path)
        local = book.pin(locks, ROOT / ".local", create=True)
        parent = book.pin(locks, local / "112a", create=True)
        cls.work = book.pin(locks, Path(tempfile.mkdtemp(dir=parent)))
        print(cls.work.relative_to(ROOT).as_posix(), flush=True)
        for name in ("docs", "docs/06-测试与验收", "src", "src/core", "tools", "tests", "tests/scorebook"):
            book.pin(locks, ROOT / name)
        if not FIXTURE:
            for name in ("components", "components/rl_scorebook"):
                book.pin(locks, ROOT / name)
        cls.sources = {name: book.files.read(ROOT / name, 2 << 20)
                       for name in FILES + (() if FIXTURE else tuple(UI))}
        if FIXTURE:
            cls.sources.update(UI)
        REPORT.update(fixture=FIXTURE, python=sys.version.split()[0],
                      inputs={k: digest(v) for k, v in cls.sources.items()},
                      test_sha256=digest(book.files.read(Path(__file__).absolute(), 1 << 20)))

    def project(self, changes=None):
        root = Path(tempfile.mkdtemp(dir=self.work))
        for name, raw in (self.sources | (changes or {})).items():
            if raw is not None:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    self.assertEqual(stream.write(raw), len(raw))
        return root

    def reject(self, project, *args, cwd=None):
        result = execute(project, *args, cwd=cwd)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)
        self.assertTrue(result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertNotIn(os.fsencode(ROOT), result.stderr)

    def test_build_twice(self):
        project = self.project()
        result = execute(project)
        self.assertEqual(result.returncode, 0, result.stderr)
        version, fingerprint = result.stdout.decode().splitlines()
        self.assertRegex(version, r"^[0-9a-f]{12}$")
        target = project / "out/scorebook" / version
        before = snapshot(target)
        self.assertEqual(set(before), {"羽迹-逐分本.html", "manifest.json"})
        raw = (target / "羽迹-逐分本.html").read_bytes()
        self.assertEqual(digest(raw), fingerprint)
        manifest = dict(html="羽迹-逐分本.html", sha256=fingerprint, inputs=REPORT["inputs"])
        self.assertEqual(version, digest(encode(manifest))[:12])
        manifest["build"] = version
        self.assertEqual((target / "manifest.json").read_bytes(), encode(manifest) + b"\n")
        self.assertEqual(len(manifest["inputs"]), 9)
        page = raw.decode()
        tags = re.findall(r"<(script|style)>(.*?)</\1>", page, re.S)
        self.assertEqual([tag for tag, _ in tags], ["style", "script", "script"])
        hashes = []
        for (_, text), name in zip(tags, list(UI)[1:], strict=True):
            expected = self.sources[name].decode().replace("\r\n", "\n").replace("\r", "\n")
            self.assertEqual(text, expected)
            hashes.append(base64.b64encode(sha256(text.encode()).digest()).decode())
        policies = re.findall(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page)
        self.assertEqual(policies, [
            f"default-src 'none'; script-src 'sha256-{hashes[1]}' 'sha256-{hashes[2]}'; "
            f"style-src 'sha256-{hashes[0]}'; base-uri 'none'; form-action 'none'; connect-src 'none'"
        ])
        self.assertLess(page.index(policies[0]), page.index("<style>"))
        self.assertNotIn("\r", page)
        again = execute(project)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, result.stdout)
        self.assertEqual(snapshot(target), before)
        self.assertEqual([p.name for p in target.parent.iterdir()], [version])
        for name, original in self.sources.items():
            self.assertEqual((project / name).read_bytes(), original)
        REPORT.update(manifest=manifest, artifact=target.relative_to(self.work).as_posix())

    def test_wrong_sources_and_arguments(self):
        for name in (book.D3, book.PRODUCT, book.TECH, *UI):
            with self.subTest(name=name):
                project = self.project({name: self.sources[name] + b" " if name not in UI else b""})
                self.reject(project)
                self.assertFalse((project / "out").exists())
        for value in (None, b"\xff", b"a" * ((2 << 20) + 1)):
            project = self.project({"components/rl_scorebook/page.js": value})
            self.reject(project)
            self.assertFalse((project / "out").exists())
        project = self.project()
        self.reject(project, "other.html")
        self.reject(project, cwd=self.work)
        self.assertFalse((project / "out").exists())
        self.assertFalse((self.work / "out").exists())

    def test_template_boundaries(self):
        template, css, ledger, page = (v.decode() for v in UI.values())
        for marker in ("<!--CSP-->", "<!--STYLE-->", "<!--LEDGER-->", "<!--PAGE-->"):
            for replacement in ("", marker + marker):
                with self.assertRaises(ValueError):
                    book.render(template.replace(marker, replacement), css, ledger, page)
        for extra in ('<script></script>', '<style></style>', '<base>', '<meta HTTP-EQUIV="refresh">',
                      '<use href="other.svg#local"/>', '<img src="other.png">', '<a href="//other/">',
                      '<a onclick="return false">', '<form action="#">', '<p style="color:red">'):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                book.render(template.replace("<body>", "<body>" + extra), css, ledger, page)
        for bad in ((css + "</STYLE>", ledger, page), (css, ledger + "</script>", page),
                    (css, ledger, page + "</ScRiPt>"), (css, ledger, "<!--"), ("\0", ledger, page)):
            with self.assertRaises(ValueError):
                book.render(template, *bad)

    def test_output_conflicts(self):
        project = self.project()
        first = execute(project)
        self.assertEqual(first.returncode, 0, first.stderr)
        directory = project / "out/scorebook" / first.stdout.decode().splitlines()[0]
        for filename in ("manifest.json", "羽迹-逐分本.html", "extra.txt"):
            with self.subTest(filename=filename):
                item = directory / filename
                original = item.read_bytes() if item.exists() else None
                item.write_bytes(b"untouched")
                before = snapshot(directory)
                self.reject(project)
                self.assertEqual(snapshot(directory), before)
                if original is not None:
                    item.write_bytes(original)

    def test_rejects_links(self):
        project = self.project()
        decoy = project / "decoy"
        decoy.mkdir()
        link = project / "out"
        _winapi.CreateJunction(str(decoy), str(link))
        self.assertTrue(link.is_junction() and link.samefile(decoy))
        self.reject(project)
        self.assertFalse(list(decoy.iterdir()))
        copy = self.project()
        (copy / "duplicated").hardlink_to(copy / "components/rl_scorebook/page.js")
        self.reject(copy)
        self.assertFalse((copy / "out").exists())

    def test_flush_failure(self):
        project = self.project()
        with ExitStack() as locks, patch.object(os, "fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                book.publish(locks, project, "123456789abc", {book.HTML: b"h", "manifest.json": b"m"})
        self.assertFalse(list((project / "out/scorebook").iterdir()))


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--fixture"]):
        raise SystemExit("只接受 --fixture 或无参数")
    FIXTURE = bool(sys.argv[1:])
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BuildTests)
    names = [test.id() for test in suite]
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    passed = result.wasSuccessful() and not result.skipped and len(names) == result.testsRun == 6
    REPORT.update(tests=result.testsRun, cases=names, passed=passed, skipped=len(result.skipped),
                  errors=len(result.errors), failures=len(result.failures))
    if hasattr(BuildTests, "work"):
        with (BuildTests.work / "results.json").open("xb") as report:
            report.write(encode(REPORT) + b"\n")
    raise SystemExit(0 if passed else 1)
