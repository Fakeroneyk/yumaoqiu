"""Exercise the packaged C# CoreClient in a read-only archive, with no bundle copy."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wire import (ROOT, Pipe, _encode, inputs as wire_inputs, probe, rl_files, rl_media,
                  sha, snapshot, sources, verify_bundle)

AREA = ROOT / ".local/121-client"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
TEST = Path(__file__).with_name("ClientTests.cs")


def inputs():
    return wire_inputs() | {p.relative_to(ROOT).as_posix(): sha(p) for p in (Path(__file__), TEST)}


def invoke(run, stage, command, expected, data=None):
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR")}
    env.update(TEMP=str(run), TMP=str(run), PATH=str(Path(env["WINDIR"]) / "System32"))
    result = subprocess.run(command, cwd=run, env=env, input=data or b"", capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=85)
    if result.returncode or result.stderr or result.stdout != expected:
        evidence = run.parent if stage == "client" else run
        (evidence / (stage + ".log")).write_bytes(result.stdout + result.stderr)
        raise RuntimeError(stage)


def run(base, report):
    apps = ROOT / "out/app"
    key = (apps / "current").read_text(encoding="ascii").strip()
    assert re.fullmatch("[0-9a-f]{12}", key)
    package = apps / key
    meta = verify_bundle(package)
    report.update(build=key, manifest=sha(package / "bundle.json"))
    if meta["sources"] != sources() or "src/desktop/SampleClient.cs" not in meta["sources"]:
        raise ValueError("stale or incomplete desktop sample bundle")
    assert meta["compiler"] == sha(CSC)
    exe = base / "ClientTests.exe"
    invoke(base, "compile", [CSC, "/nologo", "/platform:x64", "/codepage:65001", "/warnaserror",
                             "/utf8output", "/langversion:5", "/checked+", "/out:" + exe.name, TEST], b"")
    report.update(compiler=sha(CSC), harness=sha(exe))
    rl_media._BIN = package / "core/media"
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        folder = Path(tmp)
        work = folder / "work"
        work.mkdir()
        source = folder / "private.mp4"
        with rl_media._tool("ffmpeg.exe", lambda: False) as ffmpeg:
            _encode(ffmpeg, folder, "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=12",
                    "-c:v", "libx264", "-threads", "2", "-bf", "0", "-video_track_timescale", "60000", source)
        report["source"] = sha(source)
        with Pipe([package / "core/RallyCore.exe"], work, report["seed"]) as writer:
            status = writer.call("archive.status", {})
            assert status["rev"] == 0 and not status["result"]["readOnly"]
            writer.add(source, "reference", "added")
            before = snapshot(work)
            invoke(folder, "client", [exe, package / "RallyLens.exe"], b"ok\r\n",
                   (report["source"] + "\n").encode("ascii"))
            assert before == snapshot(work) and writer.call("archive.status", {})["rev"] == 1
        assert before == snapshot(work) and sha(source) == report["source"]
        source.rename(folder / "released.mp4").rename(source)
        out = folder / "sample.mp4"
        with rl_media._tool("ffprobe.exe", lambda: False) as tool, out.open("rb") as stream:
            decoded = probe(tool, stream)
        track, = decoded["streams"]
        assert (track["codec_name"], track["time_base"], track["start_pts"], track["duration_ts"],
                track["disposition"]["attached_pic"]) == ("h264", "1/120000", 0, 1200000, 0)
        frames = [(f["pts"], f["duration"]) for f in decoded["frames"]]
        assert frames == [(i * 4000, 4000) for i in range(300)]
        report.update(size=out.stat().st_size, output=sha(out), frames=len(frames), windows=2,
                      lookups=5, cross_block=True, expired=2, unchanged=True)
    verify_bundle(package, meta)
    assert meta["sources"] == sources() and report["manifest"] == sha(package / "bundle.json")
    assert (apps / "current").read_text(encoding="ascii").strip() == key and inputs() == report["inputs"]


def main():
    if sys.argv[1:]:
        raise SystemExit("no arguments")
    rl_files.require_local(AREA)
    with ExitStack() as stack:
        for directory in (*reversed(AREA.parents), AREA):
            if directory == Path(AREA.anchor):
                continue
            if directory in (AREA.parent, AREA):
                directory.mkdir(exist_ok=True)
            stack.enter_context(rl_files.pin(directory))
        base = Path(tempfile.mkdtemp(dir=AREA, prefix="client-"))
        stack.enter_context(rl_files.pin(base))
        print(base.relative_to(ROOT), flush=True)
        report = dict(inputs=inputs(), synthetic=True, passed=False, tools=rl_media._SHA, seed=[])
        start = time.monotonic()
        try:
            run(base, report)
            report["passed"] = True
        finally:
            report["seconds"] = round(time.monotonic() - start, 3)
            path = base / "result.json"
            with path.open("x", encoding="ascii", newline="\n") as handle:
                handle.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
            print(sha(path))


if __name__ == "__main__":
    main()
