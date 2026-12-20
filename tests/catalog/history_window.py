"""109B3d d10b1. Browse seeded archive history through the packaged Windows client.

The two silent MP4s are generated locally. The checks, including deliberately
extreme timestamps, are archive API fixtures, not observations of those clips.
One extra handoff case prepares a muted silent sample, closes it and opens
other history. No camera analysis or desktop save is exercised here.
"""
from contextlib import chdir, closing
from hashlib import sha256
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
sys.path[:0] = [str(ROOT / p) for p in ("tools", "src/core", "tests/inspection")]
from bundle_check import verify_bundle
from media_cases import _encode
from rl_archive import Archive, _receipt
from rl_library import digest, encode, read_json
import rl_media
from test_m0 import sha, sources

AREA = ROOT / ".local/152-window"
TEST = Path(__file__).with_name("HistoryWindow.cs")
SPAN = dict(stream=0, startTicks="9007199254740993", stopTicks="9007199254800993",
            firstPts="-120", frames=25)


def inputs():
    files = [Path(__file__), TEST, *(ROOT / p for p in (
        "tools/bundle_check.py", "tools/test_m0.py", "build-support/production_inputs.py",
        "tests/inspection/media_cases.py")), *(ROOT / "src/core").glob("*.py")]
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in files}


def clips(base, bundle):
    rl_media._BIN = bundle / "core/media"
    files = []
    with rl_media._tool("ffmpeg.exe", lambda: False) as ffmpeg:
        for color in ("blue", "green"):
            folder = base / "private" / color
            folder.mkdir(parents=True)
            path = folder / ("同名合成 & " + "W" * 78 + ".mp4")
            _encode(ffmpeg, folder, "-f", "lavfi", "-i", f"color=c={color}:s=160x90:r=25:d=1",
                    "-an", "-c:v", "libx264", "-threads:v", "1", "-video_track_timescale", "60000", path)
            files.append(path)
    assert sha(files[0]) != sha(files[1])
    return files


def legacy(work, labels):
    # Recreate a pre-quality revision zero only inside our new test directory.
    with chdir(work), closing(Archive()) as db:
        rev, status = db.status()
        assert rev == 0 and not status["readOnly"]
    archive = status["archive"]
    meta = dict(archive=archive, format=1)
    if labels:
        meta["features"] = ["recordingLabels"]
    root = work / "archive"
    first = "000000000000.json"
    state = read_json(root / "commits" / first)[0]["state"]
    state["parent"] = digest(encode(meta))
    commit = encode(dict(state=state, sha256=digest(encode(state))))
    (root / "manifest.json").write_bytes(encode(meta))
    (root / "commits" / first).write_bytes(commit)
    (root / "receipts" / first).write_bytes(_receipt(archive, 0, digest(commit)))


def seed(work, files, mode):
    work.mkdir()
    if mode != "write":
        legacy(work, mode == "labels")
    with chdir(work), closing(Archive()) as db:
        rev, info = db.status()
        archive = info["archive"]
        assert rev == 0 and not info["readOnly"]
        for path in files:
            fp, op = sha(path), uuid4().hex
            row = dict(fingerprint=fp, name=path.name, source=str(path),
                       size=path.stat().st_size, mode="reference", staged=None)
            rev, _ = db.library_commit(archive, rev, op, digest(op.encode()), row, lambda: False)
        assert rev == 2
        assert [r["fingerprint"] for r in db.library_rows(archive, rev, 0, 20)] == [fp, sha(files[0])]

        def page(clip=None, offset=0):
            return db.quality_history(archive, rev, dict(fingerprint=fp, clip=clip, offset=offset))

        if mode != "write":
            assert page() == dict(fingerprint=fp, supported=False, offset=0, total=0, rows=[])
            return rev
        assert page() == dict(fingerprint=fp, supported=True, offset=0, total=0, rows=[])

        def add(previous, clip=SPAN, restore=0, **changes):
            nonlocal rev
            answers = dict.fromkeys(("court", "feet", "far", "shake"), "keep")
            answers.update(changes)
            body = dict(fingerprint=fp, clip=clip, version=previous, answers=answers,
                        restore=restore, sample=None if restore else uuid4().hex,
                        observed=not restore and answers["shake"] in ("good", "adjust"))
            rev, _ = db.quality_save(archive, rev, uuid4().hex, body)

        first = dict(court="good", feet="unknown", far="adjust", shake="good")
        add(0, **first)
        # Keep the same rounded milliseconds. Only the original ticks distinguish 3 and 4.
        add(0, dict(SPAN, startTicks="9007199254740992"), far="good")
        add(0, dict(SPAN, stream=1), court="adjust")
        add(0, dict(SPAN, frames=1), feet="good")
        for index in range(17):
            add(3 if index == 0 else rev, feet="adjust" if index % 2 else "good")
        add(23, court="unknown")
        add(24, restore=3, **first)
        add(25, far="good")
        assert rev == 26 and page()["total"] == 24 and page(SPAN)["total"] == 21
        assert [r["version"] for r in page(offset=20)["rows"]] == [6, 5, 4, 3]
        assert [r["version"] for r in page(SPAN, 20)["rows"]] == [3]
        return rev


def snapshot(folder):
    # Compare every archive file, auxiliary file and synthetic source. Keep only
    # the aggregate digest in the report. No local path or operation is exported.
    return {p.relative_to(folder).as_posix(): sha(p) for p in folder.rglob("*") if p.is_file()}


def bootstrap_privacy(work):
    archive = read_json(work / "archive/manifest.json")[0]["archive"]
    payload = ("RLP1" + archive).encode("ascii") + b"\x01" + bytes(32)
    name = "privacy/" + archive + ".rlp"
    return {name: digest(payload + sha256(payload).digest()), name + ".initialized": digest(b"")}


def compile_test(client, bundle, meta):
    client.mkdir()
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    assert sha(compiler) == meta["compiler"]
    args = [compiler, "/nologo", "/platform:x64", "/utf8output", "/codepage:65001",
            "/warnaserror", "/langversion:5", "/out:History.exe", "/r:System.Drawing.dll",
            "/r:System.Windows.Forms.dll"]
    for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
        shutil.copyfile(bundle / name, client / name)
        assert sha(client / name) == meta["files"][name]
        if name != "WebView2Loader.dll":
            args.append("/r:" + name)
    proc = subprocess.run([*args, TEST], cwd=client, capture_output=True, timeout=30,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode or proc.stdout or proc.stderr:
        (client / "compile.log").write_bytes(proc.stdout + proc.stderr)
        raise ValueError("harness compile")
    return client / "History.exe"


def run(base, bundle, exe, private, mode, rev, evidence):
    work = base / ("write" if mode in ("read", "handoff") else mode)
    before = snapshot(work)
    expected = before if mode == "read" else before | bootstrap_privacy(work)
    report = dict(mode=mode, revision=rev, before=digest(encode(snapshot(work / "archive"))), passed=False)
    evidence["runs"].append(report)
    env = {k: os.environ[k] for k in ("WINDIR", "SystemRoot")}
    env.update(TEMP=str(base), TMP=str(base), PATH=str(Path(env["WINDIR"]) / "System32"))

    def launch():
        return subprocess.run([exe, bundle / "RallyLens.exe", mode, *evidence["sources"]],
                              cwd=base, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)

    if mode == "read":
        # Retain the genuine archive writer lease while the packaged core opens.
        with chdir(work), closing(Archive()) as writer:
            current, status = writer.status()
            assert current == rev and not status["readOnly"]
            proc = launch()
    else:
        proc = launch()
    report.update(code=proc.returncode)
    if proc.stderr:
        lines = proc.stderr.decode("ascii", "replace").splitlines()
        report["failures"] = [s for s in lines if re.fullmatch("[a-zA-Z0-9 -]{1,100}", s)][:3]
    print(mode, proc.returncode, *report.get("failures", []), flush=True)
    report["sources_intact"] = snapshot(base / "private") == private
    after = snapshot(work)
    report.update(after=digest(encode(snapshot(work / "archive"))), intact=after == expected)
    assert report["sources_intact"] and report["before"] == report["after"] and after == expected
    with chdir(work), closing(Archive()) as db:
        current, status = db.status()
        assert current == rev and status["recordings"] == 2 and not status["readOnly"]
    assert snapshot(work) == after
    assert proc.returncode == 0 and not proc.stderr and proc.stdout.strip() == b"PASS " + mode.encode("ascii")
    report.update(passed=True)


def scratch():
    for p in (AREA.parent, AREA):
        if p.is_symlink() or p.is_junction() or p.resolve() != p:
            raise ValueError("invalid test data root")
    AREA.mkdir(exist_ok=True)
    if AREA.resolve(strict=True) != AREA or any(p.is_junction() or p.is_symlink() for p in (AREA.parent, AREA)):
        raise ValueError("changed test data root")
    run = Path(tempfile.mkdtemp(prefix="desktop-", dir=AREA))
    if run.parent != AREA or run.resolve(strict=True) != run or run.is_junction() or run.is_symlink():
        raise ValueError("unsafe desktop run")
    return run


def main():
    if (sys.argv[1:] or not __debug__ or sys.platform != "win32" or not sys.flags.isolated
            or not sys.flags.dont_write_bytecode or not sys.flags.utf8_mode or sys.warnoptions != ["error"]):
        raise ValueError("run on Windows with -I -B -X utf8 -W error and no arguments")
    marker = ROOT / "out/app/current"
    key = marker.read_text(encoding="ascii").strip()
    assert re.fullmatch("[a-f0-9]{12}", key)
    bundle = marker.parent / key
    meta = verify_bundle(bundle)
    assert meta["sources"] == sources()
    base = scratch()
    print(base.relative_to(ROOT), flush=True)
    evidence = dict(build=key, manifest=sha(bundle / "bundle.json"), tests=inputs(), status="started",
                    fixture="silent synthetic MP4, Archive.library_commit and Archive.quality_save",
                    offline="second", seeded=24, exact=21, runs=[])
    try:
        exe = compile_test(base / "client", bundle, meta)
        files = clips(base, bundle)
        evidence.update(harness=sha(exe), sources=[sha(p) for p in files])
        revisions = {m: seed(base / m, files, m) for m in ("write", "labels", "legacy")}
        offline = files[1].rename(files[1].with_name("missing.mp4"))
        private = snapshot(base / "private")
        assert not files[1].exists() and [sha(files[0]), sha(offline)] == evidence["sources"]
        for mode in ("write", "read", "labels", "legacy", "handoff"):
            run(base, bundle, exe, private, mode, revisions["write" if mode in ("read", "handoff") else mode], evidence)
        verify_bundle(bundle, meta)
        assert sources() == meta["sources"] and inputs() == evidence["tests"] and sha(exe) == evidence["harness"]
        assert marker.read_text(encoding="ascii").strip() == key
        evidence["status"] = "pass"
    finally:
        report = base / "result.json"
        report.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf8", newline="\n")
        print(sha(report), flush=True)


if __name__ == "__main__":
    main()
