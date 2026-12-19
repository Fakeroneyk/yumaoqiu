"""109B3a. Inspect a sealed archive from two real desktop windows and after reopening it."""
from contextlib import chdir, closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / s) for s in ("tools", "tests/imports", "tests/inspection", "src/core")]
from roundtrip import Pipe, sha
from wire import media, snapshot, test_inputs
from bundle_check import verify_bundle
from test_m0 import sources
from rl_archive import Archive
from rl_labels import to_wire


LABELS = dict(session="周末", opponent="小周", goal="步法练习")


def setup(base, package, evidence):
    clips = media(package / "core/media/ffmpeg.exe", base)
    evidence["media"] = {k: sha(p) for k, p in clips.items()}
    work = base / "work"
    work.mkdir()
    with Pipe([package / "core/RallyCore.exe"], work, evidence["seed"]) as core:
        assert core.call("archive.status", {})["result"]["recordings"] == 0
        for name in ("hevc", "rot90", "vfr"):
            core.add(clips[name], "managed" if name == "hevc" else "reference", "added")
        body = dict(fingerprint=sha(clips["vfr"]), version=0, labels=to_wire(LABELS))
        saved = core.call("library.annotate", body)
        assert saved["ok"] and saved["rev"] == 4
    clips["hevc"] = clips["hevc"].rename(base / "original.mp4")
    return clips, snapshot(work)


def verify_state(work, before, clips, evidence):
    # Desktop startup initializes exactly one protected privacy state.
    # Pin both new files to their complete expected bytes on both launches.
    archive = json.loads((work / "archive/manifest.json").read_bytes())["archive"]
    payload = ("RLP1" + archive).encode("ascii") + b"\x01" + bytes(32)
    name = "privacy/" + archive + ".rlp"
    privacy = {name: hashlib.sha256(payload + hashlib.sha256(payload).digest()).hexdigest(),
               name + ".initialized": hashlib.sha256(b"").hexdigest()}
    assert not before.keys() & privacy.keys()
    expected_files = before | privacy
    assert snapshot(work) == expected_files
    assert evidence["media"] == {k: sha(p) for k, p in clips.items()}
    expected = [f"{n:012}.json" for n in range(5)]
    for folder in ("commits", "receipts"):
        assert sorted(f.name for f in (work / "archive" / folder).glob("*.json")) == expected
    with chdir(work), closing(Archive()) as db:
        rev, status = db.status()
        assert not status["readOnly"] and rev == 4 and status["recordings"] == 3
        page = db.library_search(status["archive"], rev, 0, dict(session="", opponent="", goal="步法"))
        row, = page["rows"]
        assert row["version"] == 4 and row["mode"] == "reference"
        assert row["fingerprint"] == evidence["media"]["vfr"] and row["name"] == clips["vfr"].name
        assert row["labels"] == LABELS
    assert snapshot(work) == expected_files


def inputs():
    return test_inputs() | {s: sha(ROOT / s) for s in ("tests/inspection/window.py",
                                                       "tests/inspection/InspectionWindow.cs")}


def main():
    if not __debug__ or sys.platform != "win32":
        raise ValueError("Windows with assertions required")
    apps = ROOT / "out/app"
    key = (apps / "current").read_text(encoding="ascii").strip()
    assert re.fullmatch("[a-f0-9]{12}", key)
    bundle = apps / key
    meta = verify_bundle(bundle)
    assert meta["sources"] == sources()
    root = ROOT / ".local/109b3"
    root.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="desktop-", dir=root))
    print(base.relative_to(ROOT), flush=True)
    evidence = dict(build=key, manifest=sha(bundle / "bundle.json"), tests=inputs(),
                    held_reply="first-inspect", seed=[], status="started", runs=[])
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
                        "/langversion:5", "/out:Inspection.exe", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
                        "/r:Microsoft.Web.WebView2.Core.dll", "/r:Microsoft.Web.WebView2.WinForms.dll",
                        Path(__file__).with_name("InspectionWindow.cs")], check=True, timeout=30, cwd=client)
        clips, before = setup(base, bundle, evidence)
        for action in ("both", "reopen"):
            if action == "reopen":
                clips["rot90"] = clips["rot90"].rename(base / "moved.mp4")
            proc = subprocess.run([client / "Inspection.exe", bundle / "RallyLens.exe", action], cwd=base, env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=135,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            ok = proc.returncode == 0 and not proc.stderr and proc.stdout.strip() == b"PASS " + action.encode("ascii")
            evidence["runs"].append(dict(action=action, code=proc.returncode, passed=ok))
            print(action, proc.returncode, proc.stderr.decode("ascii", "replace")[:110], flush=True)
            assert ok
            verify_state(base / "work", before, clips, evidence)
            evidence["runs"][-1]["checked_revision"] = 4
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
