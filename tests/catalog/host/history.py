"""Build the exact C#5 history reader and exercise list binding without a window."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
AREA = ROOT / ".local/152-host"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
HOST = [ROOT / "src/desktop" / (name + ".cs") for name in (
    "DesktopProtocol", "ImportProtocol", "ImportController", "HistoryProtocol", "HistoryController")]
SUITES = ("HistoryProtocolTests", "HistoryControllerTests")
CASES = ["commands", "binding", "paging", "inconsistent", "empty", "defer", "drain"]


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def inputs():
    return {f.relative_to(ROOT).as_posix(): sha(f) for f in
            [Path(__file__).resolve(), *HOST, *(HERE / (name + ".cs") for name in SUITES)]}


def main():
    if (sys.argv[1:] not in ([], ["--timeout"]) or not __debug__ or not sys.flags.isolated or
            not sys.flags.dont_write_bytecode or not sys.flags.utf8_mode or sys.warnoptions != ["error"]):
        raise ValueError("expected -I -B -X utf8 -W error and optionally --timeout")
    if any(p.is_symlink() or p.is_junction() for p in (AREA, AREA.parent)):
        raise ValueError("unsafe scratch directory")
    AREA.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=AREA))
    print(run.name, flush=True)
    report = dict(inputs=inputs(), compiler=sha(CSC), passed=False, timeout=bool(sys.argv[1:]))

    def exercise(tag, cmd):
        proc = subprocess.run(cmd, cwd=run, capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        log = run / (tag + ".log")
        with log.open("xb") as out:
            out.write(proc.stdout + proc.stderr)
        report[tag] = dict(exit=proc.returncode, sha256=sha(log))
        if proc.returncode or proc.stderr:
            raise RuntimeError(tag)
        return proc.stdout.decode("ascii").splitlines()

    try:
        for suite in SUITES:
            exe = run / (suite + ".exe")
            exercise(suite + "-compile", [CSC, "/nologo", "/platform:x64", "/langversion:5",
                     "/codepage:65001", "/warnaserror", "/utf8output", "/out:" + str(exe),
                     *HOST, HERE / (suite + ".cs")])
            if suite == SUITES[0]:
                text = exercise(suite, [exe])
                if not text or not re.fullmatch(r"checks=[1-9][0-9]*", text[-1]):
                    raise ValueError("missing protocol checks")
                report["protocol"] = int(text[-1][7:])
            else:
                text = exercise(suite, [exe, *sys.argv[1:]])
                if text != CASES + (["timeout"] if sys.argv[1:] else []):
                    raise ValueError("incomplete controller checks")
                report["controller"] = text
        if inputs() != report["inputs"]:
            raise ValueError("sources changed")
        report["passed"] = True
    finally:
        result = run / "result.json"
        with result.open("x", encoding="ascii", newline="\n") as out:
            out.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
        print(sha(result))


if __name__ == "__main__":
    main()
