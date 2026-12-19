"""TEST-109B3 d08.7a. Compile and check the actual host protocol without UI or media."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
HOST = [ROOT / "src/desktop" / name for name in (
    "DesktopProtocol.cs", "ImportProtocol.cs", "SampleProtocol.cs", "SampleClient.cs")]
TEST = Path(__file__).resolve().with_name("ProtocolTests.cs")
GROUPS = ("requests", "states", "ready", "blocks", "frames", "errors", "framing")


def inputs():
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in [*HOST, TEST, Path(__file__).resolve()]}


def main():
    if (sys.argv[1:] or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode
            or not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"]
            or sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error")
    area = ROOT / ".local/121-csharp"
    if any(p.is_symlink() or p.is_junction() for p in (area.parent, area)):
        raise ValueError("unsafe scratch area")
    area.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=area, prefix="protocol-"))
    print(run.name, flush=True)
    report = dict(inputs=inputs(), passed=False)
    try:
        exe = run / "ProtocolTests.exe"
        for phase, args in (
            ("compile", [CSC, "/nologo", "/platform:x64", "/codepage:65001", "/warnaserror",
                         "/utf8output", "/langversion:5", "/checked+", "/out:" + exe.name, *HOST, TEST]),
            ("run", [exe]),
        ):
            proc = subprocess.run(args, cwd=run, capture_output=True, timeout=45,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            output = proc.stdout + proc.stderr
            report[phase] = dict(exit=proc.returncode, digest=sha256(output).hexdigest())
            if proc.returncode or proc.stderr or (phase == "compile" and output):
                # Retain diagnostics locally only. No raw exception text in the receipt.
                (run / (phase + ".log")).write_bytes(output)
                raise RuntimeError(phase)
        lines = proc.stdout.decode("ascii").splitlines()
        if len(lines) != len(GROUPS) + 1:
            raise ValueError("incomplete run")
        checks = {}
        for name, line in zip(GROUPS, lines):
            if not re.fullmatch(name + r"=[1-9][0-9]*", line):
                raise ValueError("unexpected test result")
            checks[name] = int(line.split("=")[1])
        if lines[-1] != f"checks={sum(checks.values())}" or inputs() != report["inputs"]:
            raise ValueError("counts or inputs changed")
        report.update(passed=True, checks=checks, total=sum(checks.values()))
        print(", ".join(lines), flush=True)
    finally:
        data = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("ascii")
        with (run / "report.json").open("xb") as out:
            out.write(data)
        print(sha256(data).hexdigest())


if __name__ == "__main__":
    main()
