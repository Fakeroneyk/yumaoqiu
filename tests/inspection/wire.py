"""109B3a live pipe. No paths in inspect commands. Only generated, private media."""
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(p) for p in (ROOT / "tools", ROOT / "tests/imports", Path(__file__).parent, ROOT / "src/core")]
from bundle_check import verify_bundle
from media_cases import make_clips, make_vfr
from roundtrip import Pipe, sha
from test_m0 import sources
import rl_media


def snapshot(work):
    return {p.relative_to(work).as_posix(): sha(p) for p in work.rglob("*")
            if p.is_file() and p != work / "archive/writer.lock"}


def test_inputs():
    paths = ["tests/imports/roundtrip.py", "tests/inspection/media_cases.py", "tests/inspection/wire.py",
             "tools/bundle_check.py", "tools/test_m0.py"]
    return {p: sha(ROOT / p) for p in paths}


def media(ffmpeg, base):
    assert sha(ffmpeg) == rl_media._SHA["ffmpeg.exe"]
    folder = base / "private"
    folder.mkdir()
    clips = make_clips(ffmpeg, folder)
    clips["vfr"] = make_vfr(ffmpeg, folder, 600)
    return clips


def expected(name):
    vfr = name == "vfr"
    return dict(width=320, height=180, rotation={"rot90": "90", "mirror": "unknown"}.get(name, "0"),
                codec="hevc" if name == "hevc" else "h264", stream=int(vfr), frames=3 if vfr else 12,
                durationMs=9999 if vfr else 1200)


def inspect(client, name, report, expect="inspected", cancel=False):
    fp = report["media"][name]
    req = client.call("library.inspect", {"fingerprint": fp})
    assert req["ok"] and req["rev"] == client.rev
    assert req["result"] == dict(state="running", phase="waiting", done=0, total=0)
    steps = []
    response = req
    while response["ok"] and response["result"]["state"] == "running":
        info = response["result"]
        assert response["rev"] == client.rev
        phase = info["phase"]
        assert phase in ("waiting", "hash", "probe")
        assert 0 <= info["done"] <= info["total"]
        if phase == "hash":
            assert info["total"] == report["sizes"][name]
        else:
            assert info["total"] == 0
        if not steps or phase != steps[-1]:
            steps.append(phase)
        if not cancel:
            time.sleep(.03)
        op = "library.cancel" if cancel else "library.progress"
        response = client.call(op, {"operation": req["id"]})
        cancel = False
    actual = response["result"]["state"] if response["ok"] else response["hint"]
    print(name, actual, flush=True)
    report["cases"].append(dict(clip=name, state=actual, phases=steps))
    assert actual == expect
    if actual == "inspected":
        result = response["result"]
        assert result == dict(expected(name), state="inspected", fingerprint=fp, recordings=4,
                              mode="managed" if name == "hevc" else "reference")
        assert response["rev"] == client.rev
        report["cases"][-1]["facts"] = expected(name)
    elif actual == "cancelled":
        assert response["rev"] == client.rev and response["result"] == {"state": actual}


def check(command, clips, base, report):
    work = base / "work"
    work.mkdir()
    report["media"] = {k: sha(v) for k, v in clips.items()}
    report["sizes"] = {k: v.stat().st_size for k, v in clips.items()}
    with Pipe(command, work, report["imports"]) as writer:
        assert writer.call("archive.status", {})["rev"] == 0
        for name in ("hevc", "rot90", "mirror", "vfr"):
            writer.add(clips[name], "managed" if name == "hevc" else "reference", "added")
        clips["hevc"] = clips["hevc"].rename(base / "original.mp4")
        before = snapshot(work)
        with Pipe(command, work, report["imports"]) as reader:
            status = reader.call("archive.status", {})
            assert status["rev"] == 4 and status["result"]["readOnly"]
            inspect(reader, "vfr", report, "cancelled", cancel=True)
            for name in ("vfr", "hevc", "rot90", "mirror"):
                inspect(reader, name, report)
            ref = clips["rot90"]
            temp = ref.rename(base / "moved.mp4")
            inspect(writer, "rot90", report, "missing")
            damaged = bytearray(temp.read_bytes())
            damaged[len(damaged) // 2] ^= 1
            ref.write_bytes(damaged)
            inspect(reader, "rot90", report, "changed")
            ref.rename(base / "mismatch.mp4")
            temp.rename(ref)
            inspect(writer, "rot90", report)
        managed = work / "archive/videos" / report["media"]["hevc"] / "source.mp4"
        assert sha(managed) == report["media"]["hevc"]
        intact = managed.rename(base / "intact.mp4")
        try:
            managed.write_bytes(bytes(report["sizes"]["hevc"]))
            inspect(writer, "hevc", report, "changed")
        finally:
            if managed.exists():
                managed.rename(base / "bad-copy.mp4")
            intact.rename(managed)
        inspect(writer, "hevc", report)
    with Pipe(command, work, report["imports"]) as reopened:
        assert reopened.call("archive.status", {})["rev"] == 4
        # Normal refresh may recover an interrupted commit. Inspection never may.
        last = work / "archive/receipts/000000000004.json"
        saved = last.rename(base / "last-receipt.json")
        incomplete = snapshot(work)
        inspect(reopened, "vfr", report, "archive")
        assert snapshot(work) == incomplete and not last.exists()
        assert reopened.call("archive.status", {})["rev"] == 4 and sha(saved) == sha(last)
        report["refresh_repaired_receipt"] = True
        inspect(reopened, "vfr", report)
    assert before == snapshot(work)
    assert all(sha(v) == report["media"][k] for k, v in clips.items())
    report["unchanged"] = True


def main():
    if not __debug__ or sys.argv[1:] not in ([], ["--packaged"]):
        raise ValueError("assertions required, optional --packaged")
    area = ROOT / ".local/109b3"
    area.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(dir=area, prefix="wire-"))
    print(base.relative_to(ROOT), flush=True)
    report = dict(inputs=test_inputs(), cases=[], imports=[], passed=False)
    if sys.argv[1:]:
        apps = ROOT / "out/app"
        key = (apps / "current").read_text(encoding="ascii").strip()
        assert re.fullmatch("[0-9a-f]{12}", key)
        package = apps / key
        bundle = verify_bundle(package)
        assert sources() == bundle["sources"]
        report.update(build=key, manifest=sha(package / "bundle.json"))
        command = [package / "core/RallyCore.exe"]
        ffmpeg = package / "core/media/ffmpeg.exe"
    else:
        ffmpeg = Path(shutil.which("ffmpeg.exe"))
        command = [sys.executable, "-I", "-B", "-X", "utf8", ROOT / "tests/imports/roundtrip.py",
                   "worker", ffmpeg.parent]
        report["source"] = {k: v for k, v in sources().items() if k.startswith(("src/core/", "components/"))}
    try:
        check(command, media(ffmpeg, base), base, report)
        if sys.argv[1:]:
            verify_bundle(package, bundle)
            assert sources() == bundle["sources"] and (apps / "current").read_text().strip() == key
        else:
            assert all(sha(ROOT / k) == v for k, v in report["source"].items())
        assert test_inputs() == report["inputs"]
        report["passed"] = True
    finally:
        result = base / "result.json"
        result.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8", newline="\n")
        print(sha(result))


if __name__ == "__main__":
    main()
