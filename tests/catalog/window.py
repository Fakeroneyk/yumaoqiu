"""109B1. Exercise the packaged application, two real windows, and seeded pagination."""
from contextlib import chdir, closing
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / s) for s in ("tools", "tests/imports", "src/core")]
from roundtrip import fixture, sha
from bundle_check import verify_bundle
from test_m0 import sources
from rl_archive import Archive
from rl_library import digest


def seed(directory):
    # Reference records only. These 43 inert files are never decoded.
    directory.mkdir()
    with chdir(directory), closing(Archive()) as archive:
        key = archive.status()[1]["archive"]
        revision = 0
        for i in range(43):
            content = ("invented-record-" + str(i)).encode()
            fp = digest(content)
            source = directory.parent / "private" / f"合成-{i:02}.mp4"
            source.write_bytes(content)
            row = dict(fingerprint=fp, name=source.name, source=str(source),
                       size=len(content), mode="reference", staged=None)
            op = uuid4().hex
            revision, _ = archive.library_commit(key, revision, op, digest(op.encode()), row, lambda: False)
            if i < 21:
                item = dict(fingerprint=fp, version=0, labels=dict(session="", opponent="", goal="步法"))
                revision, _ = archive.library_annotate(key, revision, uuid4().hex, item)
        assert revision == 64


def check(directory, number, fp):
    files = [f"{i:012}.json" for i in range(number + 1)]
    for folder in ("commits", "receipts"):
        assert sorted(p.name for p in (directory / "archive" / folder).glob("*.json")) == files
    with chdir(directory), closing(Archive()) as archive:
        rev, status = archive.status()
        assert rev == number and not status["readOnly"]
        many = number in (65, 66)
        filters = dict(session="", opponent="", goal="步法" if many else "接杀")
        page = archive.library_search(status["archive"], rev, 0, filters)
        if many:
            assert (page["recordings"], page["matched"]) == (43, 20)
            assert [row["name"] for row in page["rows"]] == [f"合成-{i:02}.mp4" for i in range(20, 0, -1)]
            tail = archive.library_search(status["archive"], rev, 40, dict(filters, goal=""))["rows"]
            assert len(tail) == 3 and tail[-1]["version"] == 65
            assert tail[-1]["labels"]["goal"] == "" and tail[-1]["prior"]["goal"] == "步法"
            if number == 66:
                written = archive.library_search(status["archive"], rev, 0,
                                                 dict(filters, goal="", session="慢写练习"))
                row, = written["rows"]
                assert row["name"] == "合成-42.mp4" and row["version"] == 66 and written["matched"] == 1
        else:
            assert (page["recordings"], page["matched"]) == (1, 1)
            row, = page["rows"]
            assert row["fingerprint"] == fp and row["version"] == number and row["mode"] == "managed"
            assert row["labels"] == dict(session="周六 Ａ２", opponent="小陈 / 小林", goal="接杀后回中🏸")
            assert row["prior"] == dict.fromkeys(("session", "opponent", "goal"), "")


def inputs():
    return {s: sha(ROOT / s) for s in ("tests/catalog/window.py", "tests/catalog/CatalogWindow.cs",
                                        "tests/imports/roundtrip.py", "tools/bundle_check.py", "tools/test_m0.py")}


def main():
    if not __debug__ or sys.platform != "win32":
        raise ValueError("Windows with assertions required")
    apps = ROOT / "out/app"
    key = (apps / "current").read_text(encoding="ascii").strip()
    assert re.fullmatch("[a-f0-9]{12}", key)
    bundle = apps / key
    meta = verify_bundle(bundle)
    assert meta["sources"] == sources()
    root = ROOT / ".local/109b1"
    root.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="desktop-", dir=root))
    print(base.relative_to(ROOT), flush=True)
    evidence = dict(build=key, manifest=sha(bundle / "bundle.json"), tests=inputs(),
                    selector="synthetic-return", held_replies=["find", "annotate"], seeded_references=43, status="started", runs=[])
    client = base / "client"
    client.mkdir()
    origin = base / "private/合成 片段.mp4"
    origin.parent.mkdir()
    src = fixture()["hevc"]
    fp = sha(src)
    evidence["synthetic"] = fp
    shutil.copyfile(src, origin)
    env = {k: os.environ[k] for k in ("WINDIR", "SystemRoot")}
    env.update(TEMP=str(base), TMP=str(base), PATH=str(Path(env["WINDIR"]) / "System32"))
    try:
        for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
            shutil.copyfile(bundle / name, client / name)
            assert sha(client / name) == meta["files"][name]
        compiler = Path(env["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        assert sha(compiler) == meta["compiler"]
        subprocess.run([compiler, "/nologo", "/platform:x64", "/utf8output", "/codepage:65001", "/warnaserror",
                        "/langversion:5", "/out:Catalog.exe", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
                        "/r:Microsoft.Web.WebView2.Core.dll", "/r:Microsoft.Web.WebView2.WinForms.dll",
                        Path(__file__).with_name("CatalogWindow.cs")], check=True, timeout=30, cwd=client)
        for action, revision in (("import", 2), ("reopen", 4), ("many", 65), ("delays", 66)):
            if action == "many":
                seed(base / "seed")
            proc = subprocess.run([client / "Catalog.exe", bundle / "RallyLens.exe", action], cwd=base, env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=135,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            ok = proc.returncode == 0 and not proc.stderr and proc.stdout.strip() == b"PASS " + action.encode("ascii")
            evidence["runs"].append(dict(action=action, code=proc.returncode, passed=ok))
            print(action, proc.returncode, proc.stderr.decode("ascii", "replace")[:110], flush=True)
            assert ok
            check(base / ("seed" if revision >= 65 else "work"), revision, fp)
            assert sha(base / "work/archive/videos" / fp / "source.mp4") == sha(origin) == sha(src) == fp
            evidence["runs"][-1]["checked_revision"] = revision
        verify_bundle(bundle, meta)
        assert sources() == meta["sources"] and inputs() == evidence["tests"]
        assert (apps / "current").read_text(encoding="ascii").strip() == key
        evidence["status"] = "pass"
    finally:
        report = base / "result.json"
        report.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf8", newline="\n")
        print(sha(report))


if __name__ == "__main__":
    main()
