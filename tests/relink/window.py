"""109B2. Exercise the packaged application, two windows, a moved reference and a same-size mismatch."""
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
from roundtrip import Pipe, fixture, sha
from bundle_check import verify_bundle
from test_m0 import sources
from rl_archive import Archive
from rl_labels import to_wire


def setup(base, package, evidence):
    fixed = fixture()
    assert fixed["a"].stat().st_size == fixed["b"].stat().st_size
    src, wrong = fixed["a"], fixed["b"]
    evidence["inputs"] = [sha(src), sha(wrong)]
    assert evidence["inputs"][0] != evidence["inputs"][1]
    (base / "work").mkdir()
    original = base / "private/原始录像.mp4"
    original.parent.mkdir()
    shutil.copyfile(src, original)
    shutil.copyfile(wrong, base / "private/同长错片.mp4")
    with Pipe([package / "core/RallyCore.exe"], base / "work", evidence["seed"]) as core:
        assert core.call("archive.status", {})["result"]["recordings"] == 0
        core.add(original, "reference", "added")
        body = dict(fingerprint=sha(original), version=0,
                    labels=to_wire(dict(session="周末", opponent="小周", goal="接杀后回中")))
        assert core.call("library.annotate", body)["rev"] == 2
    return original, base / "private/改名录像.mp4"


def verify_state(base, active, evidence, revision):
    work = base / "work"
    fp, other = evidence["inputs"]
    assert sha(active) == fp and sha(base / "private/同长错片.mp4") == other
    assert not list((work / "archive").rglob("source.*"))
    expected = [f"{n:012}.json" for n in range(revision + 1)]
    for folder in ("commits", "receipts"):
        assert sorted(f.name for f in (work / "archive" / folder).glob("*.json")) == expected
    with chdir(work), closing(Archive()) as db:
        rev, status = db.status()
        assert not status["readOnly"] and rev == revision and status["recordings"] == 1
        page = db.library_search(status["archive"], rev, 0, dict(session="", opponent="", goal="接杀"))
        row, = page["rows"]
        assert row["version"] == 2 and row["mode"] == "reference" and row["fingerprint"] == fp
        assert row["name"] == active.name
        assert row["labels"] == dict(session="周末", opponent="小周", goal="接杀后回中")
        origins = work / "origins" / status["archive"] / fp
        assert len(list(origins.glob("*.json"))) == revision - 1
        state = json.loads((work / "archive/commits" / expected[1 if revision == 2 else 3]).read_bytes())["state"]
        current = json.loads((origins / (state["operation"] + ".json")).read_bytes())
        assert current == dict(fingerprint=fp, source=str(active), request=state["request"])


def inputs():
    return {s: sha(ROOT / s) for s in ("tests/relink/window.py", "tests/relink/ReferenceWindow.cs",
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
    root = ROOT / ".local/109b2"
    root.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="desktop-", dir=root))
    print(base.relative_to(ROOT), flush=True)
    evidence = dict(build=key, manifest=sha(bundle / "bundle.json"), tests=inputs(),
                    selector="synthetic-return", held_reply="second-relink", seed=[], status="started", runs=[])
    client = base / "client"
    client.mkdir()
    env = {k: os.environ[k] for k in ("WINDIR", "SystemRoot")}
    env.update(TEMP=str(base), TMP=str(base), PATH=str(Path(env["WINDIR"]) / "System32"))
    try:
        for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
            shutil.copyfile(bundle / name, client / name)
            assert sha(client / name) == meta["files"][name]
        compiler = Path(env["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        assert sha(compiler) == meta["compiler"]
        subprocess.run([compiler, "/nologo", "/platform:x64", "/utf8output", "/codepage:65001", "/warnaserror",
                        "/langversion:5", "/out:Reference.exe", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
                        "/r:Microsoft.Web.WebView2.Core.dll", "/r:Microsoft.Web.WebView2.WinForms.dll",
                        Path(__file__).with_name("ReferenceWindow.cs")], check=True, timeout=30, cwd=client)
        original, moved = setup(base, bundle, evidence)
        for action, revision in (("original", 2), ("move", 3), ("reopen", 3)):
            if action == "move":
                original.rename(moved)
            proc = subprocess.run([client / "Reference.exe", bundle / "RallyLens.exe", action], cwd=base, env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=135,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            ok = proc.returncode == 0 and not proc.stderr and proc.stdout.strip() == b"PASS " + action.encode("ascii")
            evidence["runs"].append(dict(action=action, code=proc.returncode, passed=ok))
            print(action, proc.returncode, proc.stderr.decode("ascii", "replace")[:110], flush=True)
            assert ok
            verify_state(base, original if action == "original" else moved, evidence, revision)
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
