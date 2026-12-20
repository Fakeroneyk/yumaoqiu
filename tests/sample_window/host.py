"""Compile and replay the actual playback controller with deterministic pipe replies."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
AREA = ROOT / ".local/124"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
SOURCES = [ROOT / "src/desktop" / (name + ".cs") for name in
           ("DesktopProtocol", "ImportProtocol", "ImportController", "HistoryProtocol",
            "HistoryController", "SampleProtocol",
            "SampleRange", "SampleResource", "SamplePlayback")]
TEST = Path(__file__).resolve().with_name("PlaybackTests.cs")


def inputs():
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in [Path(__file__).resolve(), TEST, *SOURCES] if p.is_file()}


def main():
    if (sys.argv[1:] or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode or
            not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"] or
            sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("fixed Python 3.12.14 x64 and -I -B -X utf8 -W error required")
    if any(p.is_symlink() or p.is_junction() for p in (AREA, AREA.parent)):
        raise ValueError("invalid local root")
    AREA.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=AREA, prefix="host-"))
    print(run.name, flush=True)
    report = dict(inputs=inputs(), compiler=sha256(CSC.read_bytes()).hexdigest(), passed=False)
    try:
        exe = run / "PlaybackTests.exe"
        for phase, cmd in [
                ("compile", [CSC, "/nologo", "/platform:x64", "/langversion:5", "/warnaserror",
                             "/codepage:65001", "/utf8output", "/checked+", "/out:" + exe.name, *SOURCES, TEST]),
                ("run", [exe])]:
            proc = subprocess.run(cmd, capture_output=True, cwd=run, timeout=45, stdin=subprocess.DEVNULL,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            out = proc.stdout + proc.stderr
            (run / (phase + ".log")).write_bytes(out)
            report[phase] = dict(exit=proc.returncode, digest=sha256(out).hexdigest())
            if proc.returncode or proc.stderr:
                raise RuntimeError(phase)
        cases = proc.stdout.decode("ascii").splitlines()
        if cases != ["commands", "binding", "playing", "revoke", "limits", "failures"] or inputs() != report["inputs"]:
            raise ValueError("incomplete checks")
        report.update(cases=cases, passed=True)
    finally:
        result = run / "result.json"
        with result.open("x", encoding="ascii", newline="\n") as f:
            f.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
        print(sha256(result.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
