"""Build the real desktop sources and run d09.9 gate cases without a GUI."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
AREA = ROOT / ".local/142-exit"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
SDK = ROOT / ".local/deps/microsoft.web.webview2.1.0.4402.50.nupkg"
PIN = "ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b"
TEST = Path(__file__).resolve().with_name("QualityExitTests.cs")


def sources():
    return sorted((ROOT / "src/desktop").glob("*.cs")) + [ROOT / "src/launcher/Program.cs"]


def inputs():
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in [Path(__file__).resolve(), TEST, *sources()]}


def main():
    if (sys.argv[1:] or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode or
            not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"] or
            sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error")
    if any(p.is_symlink() or p.is_junction() for p in (AREA, AREA.parent)):
        raise ValueError("invalid local root")
    AREA.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=AREA, prefix="exit-"))
    print(run.name, flush=True)
    report = dict(inputs=inputs(), compiler=sha256(CSC.read_bytes()).hexdigest(), sdk=PIN, passed=False)
    try:
        refs = ["/r:System.Drawing.dll", "/r:System.Windows.Forms.dll"]
        with SDK.open("rb") as stream:
            assert sha256(stream.read()).hexdigest() == PIN
            with zipfile.ZipFile(stream) as package:
                for lib in ("Core", "WinForms"):
                    name = "Microsoft.Web.WebView2." + lib + ".dll"
                    (run / name).write_bytes(package.read("lib/net462/" + name))
                    refs.append("/r:" + name)
        exe = run / "QualityExitTests.exe"
        for phase, cmd in [
                ("compile", [CSC, "/nologo", "/platform:x64", "/langversion:5", "/warnaserror",
                             "/codepage:65001", "/utf8output", "/checked+", "/main:QualityExitTests",
                             "/out:" + exe.name, *refs, *sources(), TEST]),
                ("run", [exe])]:
            proc = subprocess.run(cmd, capture_output=True, cwd=run, timeout=40, stdin=subprocess.DEVNULL,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            out = proc.stdout + proc.stderr
            (run / (phase + ".log")).write_bytes(out)
            report[phase] = dict(exit=proc.returncode, digest=sha256(out).hexdigest())
            if proc.returncode or proc.stderr:
                raise RuntimeError(phase)
        cases = proc.stdout.decode("ascii").splitlines()
        assert cases == ["states", "unknown", "reentry", "shutdown", "late", "stalled", "checks=136"]
        assert inputs() == report["inputs"]
        report.update(cases=cases[:-1], checks=int(cases[-1][7:]), passed=True)
    finally:
        result = run / "result.json"
        with result.open("x", encoding="ascii", newline="\n") as f:
            f.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
        print(sha256(result.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
