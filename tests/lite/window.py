"""TEST-257. Compile a nonactivating test entry with the production lite window."""
from hashlib import sha256
from pathlib import Path
import json
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SDK = ROOT / "out/app/ddadca0cf491"
TESTS = ROOT / "tests/lite"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
ASSETS = {"index.html": "羽迹简版.html", "ledger.js": "components/rl_lite/ledger.js",
          **{name: "components/rl_lite/" + name for name in
             ("lite.css", "motion.js", "digits.js", "score.js", "lite.js")}}
SOURCES = ["components/rl_lite/Window.cs", "components/rl_lite/Preview.cs", "tests/lite/WindowChecks.cs"]
DLLS = {
    "Microsoft.Web.WebView2.Core.dll": "e0d7ce1a7cd11f5ba3ca15986eef8fee405b40b72aa69d0fa98030baa910b9e7",
    "Microsoft.Web.WebView2.WinForms.dll": "8427511721a4cb7ada8d0e4466a46ef34106a20f9dfdf51f3ff0b12d969ec494",
    "WebView2Loader.dll": "aab9cedc175f7c4173a864e4d8b5708ccde7a2bd5fd07ea7365e85944e6aaff3",
}


def source_hashes():
    return {k: sha256((ROOT / k).read_bytes()).hexdigest() for k in [*SOURCES, *ASSETS.values()]}


def verify_inputs(exe, inputs):
    assert inputs == source_hashes(), "window inputs changed"
    binary = exe.read_bytes()
    for name in ASSETS.values():
        assert binary.count((ROOT / name).read_bytes()) == 1, name


def check():
    area = ROOT / ".local/257-windows"
    area.mkdir(exist_ok=True)
    assert area.resolve() == area
    run = Path(tempfile.mkdtemp(dir=area))
    print("batch", run.name, flush=True)
    refs = ["System.Web.Extensions.dll", "System.Drawing.dll", "System.Windows.Forms.dll"]
    for name, expected in DLLS.items():
        raw = (SDK / name).read_bytes()
        assert sha256(raw).hexdigest() == expected
        (run / name).write_bytes(raw)
        if name.startswith("Microsoft"):
            refs.append(name)
    exe = run / "TestWindow.exe"
    inputs = source_hashes()
    subprocess.run([CSC, "/nologo", "/warnaserror+", "/platform:x64", "/codepage:65001",
                    "/main:LiteWindowTests", "/out:" + str(exe), *("/r:" + s for s in refs),
                    *("/resource:" + str(ROOT / v) + "," + k for k, v in ASSETS.items()),
                    *(ROOT / p for p in SOURCES)], cwd=run, check=True)
    verify_inputs(exe, inputs)
    ffmpeg = SDK / "core/media/ffmpeg.exe"
    assert sha256(ffmpeg.read_bytes()).hexdigest() == "0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c"
    for name, size, codec in (
            ("direct", "480x270", ["-c:v", "libx264", "-pix_fmt", "yuv420p"]),
            ("单局 & 4K", "3840x2160", ["-c:v", "libx265", "-pix_fmt", "yuv420p10le",
                                    "-x265-params", "log-level=error:pools=3", "-tag:v", "hvc1"])):
        subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
                        "testsrc2=size=" + size + ":rate=24:duration=4",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=4.8",
                        *codec, "-preset", "ultrafast", "-c:a", "aac", name + ".mp4"],
                       check=True, cwd=run, timeout=90)
    # Audio begins at zero. Video begins at one and ends at five seconds.
    subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-n", "-itsoffset", "1",
                    "-f", "lavfi", "-i", "testsrc2=size=480x270:rate=24:duration=4",
                    "-f", "lavfi", "-i", "sine=frequency=330:duration=5.5", "-fps_mode", "passthrough",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "offset.mp4"],
                   cwd=run, check=True, timeout=30)
    (run / "broken.mp4").write_bytes(b"not a recording")
    for name, kind in (("score", "game"), ("pair", "pair"), ("flash", "flash"), ("single", "single")):
        folder = run / name
        subprocess.run(["node", "-e", "require('./tests/lite/score_fixture.cjs')(process.argv[1],process.argv[2])",
                        folder, kind], cwd=ROOT, check=True, timeout=60)
        fixture, = folder.glob("score-*/fixture.mp4")
        (run / (name + ".mp4")).write_bytes(fixture.read_bytes())
    for name, kind in (("seam", "continuous"), ("full", "short"), ("court", "mixed"), ("walk", "bridge"),
                       ("replay", "exact"), ("gap", "still"), ("slow", "slow"), ("break", "multi"),
                       ("valley", "break"), ("sideline", "pause"), ("opening", "opening")):
        module = {"slow": "gap", "break": "full", "opening": "full"}.get(name, name)
        with (run / (name + ".mp4")).open("xb") as output:
            subprocess.run(["node", "-e", "process.stdout.write(require(process.argv[1]).sample(process.argv[2]))",
                            "./tests/lite/" + module + "_fixture.cjs", kind],
                           cwd=ROOT, stdout=output, check=True, timeout=30)
    snapshot = lambda: {p.name: sha256(p.read_bytes()).hexdigest() for p in run.glob("*.mp4")}
    before = snapshot()
    trial = subprocess.run([exe, ROOT], cwd=run, timeout=150, capture_output=True)
    (run / "window.log").write_bytes(trial.stdout + trial.stderr)
    print(trial.stdout.decode("utf8", "replace")[-1200:])
    assert not trial.stderr and trial.returncode == 0 and before == snapshot()
    verify_inputs(exe, inputs)
    print("PASS unchanged", len(before))
    print(sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest())


if __name__ == "__main__":
    check()
