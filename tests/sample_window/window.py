"""109B3b d08.7b. Compare the packaged player's composited pixels with a sequential decode."""
from contextlib import ExitStack, chdir, closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("tools", "src/core", "tests/imports", "tests/inspection", "tests/sample")]
from bundle_check import unique, verify_bundle
from fixtures import decode
from media_cases import _encode
from roundtrip import Pipe, sha
from test_m0 import sources
from rl_archive import Archive
import rl_files
import rl_media


AREA = ROOT / ".local/124-window"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
TEST = Path(__file__).with_name("PlaybackWindow.cs")
# A non-zero original PTS, uneven display intervals, and a ten-second boundary.
PTS = [12000, 72000, 162000, 252000, 384000, 492000, 612000, 684000]
MARKS = ((160, 90), (32, 18), (288, 18), (32, 162), (288, 162))


def inputs():
    files = [Path(__file__), TEST, *(ROOT / p for p in (
        "tools/bundle_check.py", "tools/test_m0.py", "build-support/production_inputs.py",
        "tests/imports/roundtrip.py", "tests/inspection/media_cases.py", "tests/sample/fixtures.py"))]
    files.extend((ROOT / "src/core").glob("*.py"))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in files}


def generate(ff, probe, folder, alternate, *, audio=None, wide=False):
    target = folder / ("second.mp4" if alternate else "first.mp4")
    markers = ["0xdf381c", "0x38dd26", "0x3539dd", "0xf4d840"]
    if alternate:
        markers.reverse()
    values = [24 + n * 29 for n in range(len(PTS))]
    expr = str(PTS[-1])
    for n in reversed(range(len(PTS)-1)):
        expr = f"if(eq(N,{n}),{PTS[n]},{expr})"
    size = 3 if wide else 1
    width = 320*size
    if wide:
        # A large silent response without padding the MP4. Use fresh luma
        # texture on every frame, clear patches at the five reference points.
        assert audio is None and not alternate
        import random
        pixels = random.Random(137)
        with (folder / "texture.yuv").open("xb") as raw:
            for _ in PTS:
                raw.write(pixels.randbytes(width*540))
                raw.write(bytes([128])*(width*270))
        source = ["-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", "960x540",
                  "-framerate", "2", "-i", "texture.yuv"]
        area = "384:216:192:108"
    else:
        source = ["-f", "lavfi", "-i", "color=black:size=320x180:rate=2"]
        area = "0:0:iw:ih"
    boxes = [f"drawbox={area}:0x{level:02x}{level:02x}{level:02x}:t=fill:enable='eq(n,{n})'"
             for n, level in enumerate(values)]
    boxes += [f"drawbox={(x-32)*size}:{(y-18)*size}:{64*size}:{36*size}:{rgb}:t=fill"
              for (x, y), rgb in zip(MARKS[1:], markers, strict=True)]
    filters = ["trim=end_frame=8", *boxes, "settb=1/60000", f"setpts='{expr}'"]
    if wide:
        # Raw test frames carry no display aspect metadata by default.
        filters.append("setsar=1")
    options = []
    if audio is not None:
        rate, pcm = audio
        with (folder / "markers.raw").open("xb") as raw:
            raw.write(pcm)
        options = ["-f", "s16le", "-ar", str(rate), "-ac", "2", "-i", "markers.raw",
                   "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "224k"]
    _encode(ff, folder, *source, *options, "-vf", ",".join(filters),
            "-enc_time_base:v", "1/60000", "-fps_mode", "passthrough", "-c:v", "libx264", "-threads:v", "2",
            "-bf", "0", "-movie_timescale", "17640000" if audio else "60000", "-video_track_timescale", "60000", target)
    with target.open("rb") as stream:
        clip = decode(ff, probe, stream)
    assert clip.fingerprint == sha(target) and not clip.covers
    if wide:
        assert (clip.video["width"], clip.video["height"]) == (960, 540)
    if audio is None:
        assert clip.audio is None
    else:
        assert int(clip.audio["sample_rate"]) == rate and clip.audio["channels"] == 2 and clip.blocks[0]["pts"] == 0
    assert clip.video["time_base"] == "1/60000" and clip.video["start_pts"] == PTS[0]
    assert [f["pts"] for f in clip.frames] == PTS and clip.frames[-1]["duration"] == 30000
    rows = []
    for pts, level, frame in zip(PTS, values, clip.rgb, strict=True):
        row = [pts]
        for x, y in MARKS:
            start = (y * width + x) * size * 3
            row.extend(frame[start:start+3])
        assert all(abs(c-level) <= 5 for c in row[1:4])
        assert len(row) == 16 and all(max(row[i:i+3])-min(row[i:i+3]) >= 100 for i in range(4, 16, 3))
        rows.append(row)
    return target, rows


def snap(work):
    return {p.relative_to(work).as_posix(): sha(p) for p in work.rglob("*")
            if p.is_file() and p != work / "archive/writer.lock"}


def compile_test(base, package, meta, *, sound=False, transfer=False, quality=False):
    assert sum((sound, transfer, quality)) <= 1
    assert sha(CSC) == meta["compiler"]
    target = base / "Playback.exe"
    command = [CSC, "/nologo", "/platform:x64", "/utf8output", "/codepage:65001", "/warnaserror",
               "/langversion:5", "/out:" + target.name, "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
               "/r:System.Web.Extensions.dll"]
    for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
        shutil.copyfile(package / name, base / name)
        assert sha(base / name) == meta["files"][name]
        if name != "WebView2Loader.dll":
            command.append("/r:" + name)
    if transfer:
        command.extend(["/define:TRANSFER_TEST", TEST.with_name("TransferWindow.cs"),
                        TEST.with_name("TransferTiming.cs")])
    if quality:
        command.extend(["/define:QUALITY_TEST", TEST.with_name("QualityWindow.cs")])
    if sound:
        command.extend(["/define:SOUND_TEST", TEST.with_name("AudioWindow.cs")])
    result = subprocess.run([*command, TEST], cwd=base, capture_output=True, timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or result.stdout or result.stderr:
        (base / "compile.log").write_bytes(result.stdout + result.stderr)
        raise ValueError("harness compile")
    return target


def check_archive(work, before, clips, report, *, edited=False):
    edited = edited or len(clips) == 2
    archive = json.loads((work / "archive/manifest.json").read_bytes(), object_pairs_hook=unique)["archive"]
    payload = ("RLP1" + archive).encode("ascii") + b"\x01" + bytes(32)
    name = "privacy/" + archive + ".rlp"
    privacy = {name: sha256(payload + sha256(payload).digest()).hexdigest(), name + ".initialized": sha256(b"").hexdigest()}
    expected = before | privacy
    assert not before.keys() & privacy.keys()
    rev = len(clips)
    after = snap(work)
    if edited:
        rev += 1
        changes = {f"archive/{part}/{rev:012}.json" for part in ("commits", "receipts")}
        # The one intentional edit writes a content-addressed item alongside
        # its commit and receipt. Require the exact original row and labels.
        fingerprint = report["sources"][0]
        item = dict(fingerprint=fingerprint, version=0, labels=dict(session="", opponent="", goal="步法练习"))
        encoded = json.dumps(item, sort_keys=True, separators=(",", ":")).encode("ascii")
        digest = sha256(encoded).hexdigest()
        relative_item = f"archive/videos/{fingerprint}/items/{digest}.json"
        assert relative_item not in before and after.get(relative_item) == digest
        expected[relative_item] = digest
        assert set(after) - set(expected) == changes
        commit = json.loads((work / f"archive/commits/{rev:012}.json").read_bytes(), object_pairs_hook=unique)
        assert commit["state"]["annotation"] == digest and commit["state"]["fingerprint"] == fingerprint
        for relative in changes:
            expected[relative] = after[relative]
    assert after == expected and not list(work.glob("clip-*.mp4"))
    assert [sha(path) for path in clips] == report["sources"]
    clips[0].rename(clips[0].with_name("released.mp4")).rename(clips[0])
    with chdir(work), closing(Archive()) as db:
        current, status = db.status()
        assert not status["readOnly"] and current == rev and status["recordings"] == len(clips)
        if edited:
            row, = db.library_search(archive, rev, 0, dict(session="", opponent="", goal="步法"))["rows"]
            assert row["version"] == rev and row["fingerprint"] == report["sources"][0]
            assert row["labels"] == dict(session="", opponent="", goal="步法练习")
    assert snap(work) == expected
    report.update(revision=rev, intact=True)


def run(base, report):
    marker = ROOT / "out/app/current"
    key = marker.read_text(encoding="ascii").strip()
    assert re.fullmatch("[a-f0-9]{12}", key)
    package = marker.parent / key
    meta = verify_bundle(package)
    report.update(build=key, manifest=sha(package / "bundle.json"))
    if meta["sources"] != sources():
        raise ValueError("stale desktop bundle")
    exe = compile_test(base, package, meta)
    report.update(compiler=sha(CSC), harness=sha(exe))
    folder = base / "private"
    folder.mkdir()
    work = base / "work"
    work.mkdir()
    rl_media._BIN = package / "core/media"
    clips, reference = [], []
    with rl_media._tool("ffmpeg.exe", lambda: False) as ff, rl_media._tool("ffprobe.exe", lambda: False) as probe:
        for alternate in range(1 if report["smoke"] else 2):
            path, rgb = generate(ff, probe, folder, alternate)
            clips.append(path)
            reference.append(rgb)
    report.update(sources=[sha(f) for f in clips], pts=PTS)
    calibration = json.dumps(reference, separators=(",", ":")).encode("ascii") + b"\n"
    report.update(calibration=sha256(calibration).hexdigest())
    with Pipe([package / "core/RallyCore.exe"], work, report["seed"]) as writer:
        assert writer.call("archive.status", {})["rev"] == 0
        for i, clip in enumerate(clips):
            writer.add(clip, "managed" if i else "reference", "added")
    before = snap(work)
    desktop(base, package, exe, calibration, report)
    data = report["live"]
    expected = [("first", 0, 0), ("playing", 0, 1), ("paused", 0, 1), ("seek", 0, 3)]
    if report["smoke"]:
        assert data["cleared"] == ["closed"] and data["revisionMs"] == 0
    else:
        expected.extend([("short", 1, 3), ("held", 1, 6), ("tail", 1, 7),
                         ("ended", 1, 7), ("reader", 0, 0), ("retry", 0, 7)])
        assert data["cleared"] == ["closed", "closed", "closed", "revision"] and data["revisionMs"] > 0
    assert [(f["case"], f["clip"], f["index"]) for f in data["captures"]] == expected
    for shot in data["captures"]:
        assert PTS[shot["index"]] == shot["pts"] and shot["stream"] == 0
        start = PTS[3 if shot["case"] in ("short", "held") else
                    7 if shot["case"] in ("tail", "ended", "retry") else 0]
        stop = min(start + 600000, PTS[7] + 30000)
        assert 0 <= shot["ticks"] == 2 * (shot["pts"] - start) < 2 * (stop - start)
        assert shot["paused"] == (shot["case"] != "playing")
        assert 0 <= shot["preparingMs"] <= shot["readyMs"] <= shot["frameNoticeMs"]
        assert 0 < shot["responseMs"] <= shot["confirmedMs"]
        assert 0 <= shot["centerError"] <= 10 and 0 <= shot["markerError"] <= 28
    check_archive(work, before, clips, report)
    verify_bundle(package, meta)
    assert sources() == meta["sources"] and inputs() == report["inputs"]
    assert marker.read_text(encoding="ascii").strip() == key and sha(package / "bundle.json") == report["manifest"]


def desktop(base, package, exe, calibration, report, *args, transfer=False):
    env = {k: os.environ[k] for k in ("WINDIR", "SystemRoot")}
    env.update(TEMP=str(base), TMP=str(base), PATH=str(Path(env["WINDIR"]) / "System32"))
    proc = subprocess.run([exe, package / "RallyLens.exe", *args], input=calibration, cwd=base, env=env,
                          capture_output=True, timeout=135, creationflags=subprocess.CREATE_NO_WINDOW)
    report.update(exit=proc.returncode)
    if proc.returncode or proc.stderr:
        (base / "diagnostic.log").write_bytes(proc.stdout + proc.stderr)
        raise ValueError("desktop checks")
    report["live"] = data = json.loads(proc.stdout, object_pairs_hook=unique)
    assert data["passed"] and not data["failures"]
    assert data["responses"]
    assert data["requests"] and all(r["get"] and r["source"] == 1 and r["context"] == 4 for r in data["requests"])
    if transfer:
        # The renderer may suppress the event when the pending element is unloaded.
        # Independently require the host's actual denial and zero bytes in transfer.py.
        assert len(data["requests"]) == 3 and all(r["range"] for r in data["requests"])
        assert data["responses"] in ([206, 206], [206, 403, 206])
    else:
        assert all(code == (206 if r["range"] else 200)
                   for r, code in zip(data["requests"], data["responses"], strict=True))
    assert len(data["residual"]) == len(data["cleared"])
    assert all(len(row) == 5 and 0 <= row[0] < 9 and all(0 <= n <= 1 for n in row[1:])
               for row in data["residual"])


def main():
    if (sys.argv[1:] not in ([], ["--smoke"]) or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode
            or not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"]
            or sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error [--smoke]")
    rl_files.require_local(AREA)
    with ExitStack() as stack:
        for directory in (*reversed(AREA.parents), AREA):
            if directory == Path(AREA.anchor):
                continue
            if directory in (AREA.parent, AREA):
                directory.mkdir(exist_ok=True)
            stack.enter_context(rl_files.pin(directory))
        base = Path(tempfile.mkdtemp(dir=AREA, prefix="desktop-"))
        stack.enter_context(rl_files.pin(base))
        print(base.relative_to(ROOT), flush=True)
        report = dict(inputs=inputs(), tools=rl_media._SHA, synthetic=True, smoke=bool(sys.argv[1:]),
                      seed=[], passed=False)
        start = time.monotonic()
        try:
            run(base, report)
            report["passed"] = True
        finally:
            report["seconds"] = round(time.monotonic() - start, 3)
            result = base / "result.json"
            with result.open("x", encoding="ascii", newline="\n") as out:
                out.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
            print(sha(result))


if __name__ == "__main__":
    main()
