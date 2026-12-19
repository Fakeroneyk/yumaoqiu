"""TEST-112B v08. Run only isolated builds of source copies in .local/112b."""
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
import xml.etree.ElementTree as ET
import _winapi


ROOT = Path(__file__).absolute().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import build_playbook as play


SOURCE = "tools/build_playbook.py"
NAME = "羽迹-看球记分.html"
PANEL = "components/rl_playbook/player.html"
CSS = "components/rl_playbook/player.css"
PLAYER = "components/rl_playbook/player.js"
REVIEW = "docs/08-评审记录/REVIEW-098-离线逐分本验收.md"
INPUTS = (*play.book.SOURCES, REVIEW, SOURCE, PANEL, CSS, PLAYER)
RESULT = {}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def snapshot(directory):
    return {p.name: (p.stat().st_mtime_ns, digest(p.read_bytes())) for p in directory.iterdir()}


def invoke(project, *args, cwd=None):
    return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-W", "error",
                           str(project / SOURCE), *args], cwd=cwd or project, timeout=30,
                          capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        locks = ExitStack()
        cls.addClassCleanup(locks.close)
        play.files.require_local(ROOT)
        for path in (*reversed(ROOT.parents), ROOT):
            if path != Path(ROOT.anchor):
                play.pin(locks, path)
        local = play.pin(locks, ROOT / ".local", create=True)
        parent = play.pin(locks, local / "112b", create=True)
        cls.work = play.pin(locks, Path(tempfile.mkdtemp(dir=parent)))
        print(cls.work.relative_to(ROOT).as_posix(), flush=True)
        for part in (*play.PARENTS, "tests", "tests/playbook"):
            play.pin(locks, ROOT / part)
        cls.sources = {name: play.files.read(ROOT / name, 2 << 20) for name in INPUTS}
        RESULT.update(task="112B", python=sys.version.split()[0],
                      inputs={k: digest(v) for k, v in cls.sources.items()},
                      test_sha256=digest(play.files.read(Path(__file__).absolute(), 1 << 20)))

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
        result = invoke(project, *args, cwd=cwd)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)
        self.assertTrue(result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertNotIn(os.fsencode(ROOT), result.stderr)

    def test_signed_base(self):
        self.assertEqual(play.SOURCES, INPUTS)
        self.assertEqual(len(RESULT["inputs"]), 14)
        old = {k: self.sources[k] for k in play.book.SOURCES}
        meta, contents = play.book.assemble(old)
        self.assertEqual(meta["build"], "d64d10ef7497")
        self.assertEqual(digest(contents["manifest.json"]),
                         "a9501fb704c9f9bfb88c16763e9268797bbe1d46506080f248b6feab1c69c100")
        self.assertEqual(digest(contents["羽迹-逐分本.html"]),
                         "fc3485b9aa54e959d37f2984b9fd79a366022a2a95db925dfaf382412e49bc11")
        self.assertEqual(digest(self.sources[REVIEW]),
                         "ddc97e5e0012a0245e9c2ea22f3964b229178d4196bcd58bf23cef1c33cd617e")
        for name in (*old, REVIEW):
            with self.subTest(name=name), self.assertRaises(ValueError):
                play.assemble(self.sources | {name: self.sources[name] + b" "})
        with self.assertRaises(ValueError):
            play.assemble(self.sources | {"surplus": b"1"})

    def test_repeatable_build(self):
        project = self.project()
        first = invoke(project)
        self.assertEqual(first.returncode, 0, first.stderr)
        version, fingerprint = first.stdout.decode().splitlines()
        self.assertRegex(version, r"^[0-9a-f]{12}$")
        target = project / "out/playbook" / version
        before = snapshot(target)
        self.assertEqual(set(before), {NAME, "manifest.json"})
        raw = (target / NAME).read_bytes()
        self.assertEqual(digest(raw), fingerprint)
        meta = dict(html=NAME, inputs=RESULT["inputs"], sha256=fingerprint)
        self.assertEqual(version, digest(encode(meta))[:12])
        meta["build"] = version
        self.assertEqual((target / "manifest.json").read_bytes(), encode(meta) + b"\n")
        again = invoke(project)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, first.stdout)
        self.assertEqual(snapshot(target), before)
        self.assertEqual([p.name for p in target.parent.iterdir()], [version])
        self.assertFalse((project / "out/scorebook").exists())
        for path, data in self.sources.items():
            self.assertEqual((project / path).read_bytes(), data)
            self.assertEqual(play.files.read(ROOT / path, 2 << 20), data)
        RESULT.update(manifest=meta, artifact=target.relative_to(self.work).as_posix())

    def test_policy_and_hooks(self):
        def lf(raw):
            return raw.decode().replace("\r\n", "\n").replace("\r", "\n")

        parts = {name: lf(data) for name, data in self.sources.items()}
        changed = self.sources | {name: parts[name].replace("\n", "\r\n").encode()
                                  for name in (PANEL, CSS, PLAYER)}
        raw = play.assemble(changed)[1][NAME]
        self.assertEqual(raw, play.assemble(self.sources)[1][NAME])
        doc = raw.decode()
        self.assertNotIn("\r", doc)
        self.assertIn("<title>看球记分 · 羽迹 RallyLens</title>", doc)
        self.assertIn('<span class="product">看球记分</span>', doc)
        self.assertIn("手录时间仅供查找。请核对录像和场次，本页不自动判分。", doc)
        self.assertNotIn("本工具不读取录像", doc)
        self.assertIn('<div class="cols">\n' + parts[PANEL], doc)
        self.assertEqual(doc.count('id="player"'), 1)
        hook = "globalThis.RallyView.addJump(actions, row.id, row.start, row.end)"
        self.assertEqual(doc.count(hook), 1)
        tags = re.findall(r"<(style|script)>(.*?)</\1>", doc, re.S)
        self.assertEqual([k for k, _ in tags], ["style", "script", "script"])
        self.assertEqual(tags[0][1], parts["components/rl_scorebook/book.css"] + "\n" + parts[CSS])
        self.assertEqual(tags[1][1], parts["components/rl_scorebook/ledger.js"])
        expected_page = parts["components/rl_scorebook/page.js"].replace(
            "li.append(info, actions)", hook + "\n      li.append(info, actions)").replace(
            "请使用逐分本下载", "请使用看球记分或逐分本下载")
        self.assertEqual(tags[2][1], parts[PLAYER] + "\n;\n" + expected_page)
        hashes = [base64.b64encode(sha256(text.encode()).digest()).decode() for _, text in tags]
        policies = re.findall(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', doc)
        self.assertEqual(policies, [
            f"default-src 'none'; script-src 'sha256-{hashes[1]}' 'sha256-{hashes[2]}'; "
            f"style-src 'sha256-{hashes[0]}'; base-uri 'none'; form-action 'none'; "
            "connect-src 'none'; media-src blob:"
        ])
        self.assertLess(doc.index(policies[0]), doc.index("<style>"))

    def test_exact_anchors(self):
        args = [self.sources[name].decode() for name in (*play.book.SOURCES[-4:], PANEL, CSS, PLAYER)]
        for index, anchor in ((0, '      <div class="cols">'), (0, '<span class="product">逐分本</span>'),
                              (0, "<!--CSP-->"), (0, "<!--PAGE-->"), (3, "      li.append(info, actions)")):
            self.assertEqual(args[index].count(anchor), 1)
            for copies in (0, 2):
                bad = args.copy()
                bad[index] = bad[index].replace(anchor, anchor * copies)
                with self.subTest(anchor=anchor, copies=copies), self.assertRaises(ValueError):
                    play.render(*bad)

    def test_panel_controls(self):
        args = [self.sources[name].decode() for name in (*play.book.SOURCES[-4:], PANEL, CSS, PLAYER)]
        panel = args[4]

        def render(fragment):
            return play.render(*args[:4], fragment, *args[5:])

        def reject(case, fragment):
            self.assertNotEqual(fragment, panel)
            with self.subTest(case=case), self.assertRaises(ValueError):
                render(fragment)

        # Mutate one complete element at a time, keeping its opening and closing tags paired.
        xml = panel.replace(" hidden>", ' hidden="">')
        tree = ET.fromstring(re.sub(r"(<input\b[^>]+)>", r"\1/>", xml))
        controls = {el.get("id"): el for el in tree.iter() if "id" in el.attrib}
        self.assertEqual(set(controls), set(
            "player playerTitle pickVideo closeVideo videoFile videoIntro videoStage videoInfo videoName "
            "videoDuration videoTools position takeStart takeEnd videoStatus useVideo videoHint".split()))
        render(panel)
        render(ET.tostring(tree, encoding="unicode", method="html"))
        for name, control in controls.items():
            token = f'id="{name}"'
            self.assertEqual(panel.count(token), 1)
            reject("remove " + name, panel.replace(token, ""))
            reject("rename " + name, panel.replace(token, 'id="unused"'))
            original = control.tag
            control.tag = "span" if original != "span" else "bdi"
            reject("tag " + name, ET.tostring(tree, encoding="unicode", method="html"))
            control.tag = original

        for old, new in (
                ('type="file"', ""), ('type="file"', 'type="text"'),
                ('type="file"', 'type="file" multiple'), ('type="file"', 'type="file" webkitdirectory'),
                ('type="file"', 'type="file" disabled'), ('type="button"', 'type="submit"'),
                ('type="file"', 'type="file" capture'), ('type="file"', 'type="file" directory'),
                ('accept=".mp4,.webm,video/mp4,video/webm"', 'accept="*/*"'),
                ('aria-labelledby="playerTitle"', 'aria-labelledby="missing"'),
                ('aria-live="off"', 'aria-live="assertive"'), ('id="takeStart"', 'id="takeStart" inert'),
                ('role="status"', ""), ('tabindex="-1"', ""),
                ('id="videoTools" hidden', 'id="videoTools"'),
                ('id="videoStage" hidden></div>', 'id="videoStage" hidden />'),
                ('<bdi id="videoName"></bdi>', '<svg><bdi id="videoName"></bdi></svg>'),
                ('<bdi id="videoName"></bdi>', '<div hidden><bdi id="videoName"></bdi></div>'),
                ('id="videoStage"', 'id="videoStage" ID="stage"'),
                ('id="videoStage"', 'id="videoInfo"'), ('id="videoInfo"', 'id="rows"')):
            reject((old, new), panel.replace(old, new, 1))
        reject("swapped marks", panel.replace("takeStart", "tmp").replace("takeEnd", "takeStart")
               .replace("tmp", "takeEnd"))
        # Only the parent changes. A document-order check alone must not suffice.
        duration = '<span id="videoDuration"></span>'
        outside = panel.replace(duration, "").replace('<div id="videoTools"', duration + '<div id="videoTools"')
        self.assertEqual(re.findall('id="([^"]+)"', outside), re.findall('id="([^"]+)"', panel))
        reject("duration outside info", outside)
        misplaced = panel.replace('<bdi id="videoName"></bdi>', "")
        reject("cleared on load", misplaced.replace('id="videoStage" hidden>',
                                                    'id="videoStage" hidden><bdi id="videoName"></bdi>'))
        for extra in ('<span id="film"></span>', '<span id="videoName"></span>',
                      '<input type="file">', '<button type="button"></button>'):
            reject(extra, panel.replace("</section>", extra + "</section>"))

    def test_fragment_boundaries(self):
        panel = self.sources[PANEL]
        for extra in (b'<script></script>', b'<style></style>', b'<base>', b'<iframe></iframe>',
                      b'<a href="//other/">', b'<img src="other.png">', b'<use href="other.svg#id"/>',
                      b'<button onclick="return false"></button>', b'<p style="color:red"></p>',
                      b'<p id="rows"></p>', b'<p id="pickVideo"></p>', b'<input id="a" id="b">',
                      b'<p>', b'</div>', b'<!--CSP-->', b'<meta http-equiv="refresh">'):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                play.assemble(self.sources | {PANEL: panel.replace(b"</section>", extra + b"</section>")})
        for bad in (panel + panel, panel + b"other", panel.replace(b'id="videoStage"', b""),
                    panel.replace(b"</section>", b"")):
            with self.assertRaises(ValueError):
                play.assemble(self.sources | {PANEL: bad})
        for name, data in ((CSS, b"</STYLE>"), (PLAYER, b"</ScRiPt>"), (PLAYER, b"<!--")):
            with self.assertRaises(ValueError):
                play.assemble(self.sources | {name: self.sources[name] + data})
        for name in (PANEL, CSS, PLAYER):
            for invalid in (b"", b" \r\n", b"\0", b"\xff"):
                with self.assertRaises(ValueError):
                    play.assemble(self.sources | {name: invalid})

    def test_cli_rejects(self):
        for name in (*play.HELPERS, REVIEW):
            project = self.project({name: self.sources[name] + b" "})
            self.reject(project)
            self.assertFalse((project / "out").exists())
        for bad in (None, b"a" * ((2 << 20) + 1), b"\xff"):
            project = self.project({PLAYER: bad})
            self.reject(project)
            self.assertFalse((project / "out").exists())
        project = self.project()
        self.reject(project, "other.html")
        self.reject(project, cwd=self.work)
        self.assertFalse((project / "out").exists())
        self.assertFalse((self.work / "out").exists())

    def test_output_conflicts(self):
        project = self.project()
        result = invoke(project)
        self.assertEqual(result.returncode, 0, result.stderr)
        target = project / "out/playbook" / result.stdout.decode().splitlines()[0]
        for name in (NAME, "manifest.json", "unexpected.txt"):
            path = target / name
            before = path.read_bytes() if path.exists() else None
            path.write_bytes(b"private test copy")
            failed = snapshot(target)
            self.reject(project)
            self.assertEqual(snapshot(target), failed)
            if before is not None:
                path.write_bytes(before)

    def test_links(self):
        for directory in ("out", "out/playbook", ".local/112b", "components/rl_playbook"):
            panel = directory == "components/rl_playbook"
            project = self.project({k: None for k in (PANEL, CSS, PLAYER)} if panel else None)
            link = project / directory
            link.parent.mkdir(parents=True, exist_ok=True)
            decoy = project / "decoy"
            decoy.mkdir()
            if panel:
                for key in (PANEL, CSS, PLAYER):
                    (decoy / Path(key).name).write_bytes(self.sources[key])
            before = snapshot(decoy)
            _winapi.CreateJunction(str(decoy), str(link))
            self.assertTrue(link.is_junction() and link.samefile(decoy))
            self.reject(project)
            self.assertEqual(snapshot(decoy), before)
        for name in (PLAYER, "components/rl_scorebook/page.js", REVIEW):
            project = self.project()
            (project / "copy").hardlink_to(project / name)
            self.reject(project)
            self.assertFalse((project / "out").exists())
        project = self.project()
        first = invoke(project)
        self.assertEqual(first.returncode, 0, first.stderr)
        target = project / "out/playbook" / first.stdout.decode().splitlines()[0]
        before = snapshot(target)
        (project / "copy").hardlink_to(target / NAME)
        self.reject(project)
        self.assertEqual(snapshot(target), before)

    def test_output_failures(self):
        project = self.project()
        version = "123456789abc"
        files = {NAME: b"private page", "manifest.json": b"private manifest"}
        with ExitStack() as locks, patch.object(os, "fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                play.publish(locks, project, version, files)
        self.assertFalse(list((project / "out/playbook").iterdir()))
        with ExitStack() as locks:
            with self.assertRaises(ValueError):
                play.publish(locks, project, "../" + version, files)
            with self.assertRaises(ValueError):
                play.publish(locks, project, version, files | {"../outside": b"unexpected"})
        self.assertFalse((project / "outside").exists())


if __name__ == "__main__":
    if len(sys.argv) != 1 or Path.cwd() != ROOT:
        raise SystemExit("请从项目根目录无参数执行")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BuildTests)
    names = [test.id() for test in suite]
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    passed = (result.wasSuccessful() and not result.skipped and not result.expectedFailures
              and len(set(names)) == len(names) == result.testsRun == 10)
    RESULT.update(tests=result.testsRun, cases=names, passed=passed, skipped=len(result.skipped),
                  errors=len(result.errors), failures=len(result.failures))
    if hasattr(BuildTests, "work"):
        with (BuildTests.work / "results.json").open("xb") as report:
            report.write(encode(RESULT) + b"\n")
    raise SystemExit(0 if passed else 1)
