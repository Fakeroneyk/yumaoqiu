"""d08.7b. Run the real resource stream without a browser, core, media tools or files."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
AREA = ROOT / ".local/124-resource"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
SOURCES = [ROOT / "src/desktop" / name for name in ("SampleRange.cs", "SampleResource.cs")]
TEST = Path(__file__).resolve().with_name("ResourceTests.cs")
GROUPS = dict(authorization=103, ranges=88, limits=22, stream=29, revocation=38, concurrency=14)


def inputs():
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            for p in [Path(__file__).resolve(), TEST, *SOURCES]}


def check(run, mode, flags, report):
    results = report[mode] = {}
    exe = run / (mode + ".exe")
    for phase, args in (
            ("compile", [CSC, "/nologo", "/platform:x64", "/langversion:5", "/warnaserror",
                         "/codepage:65001", "/utf8output", *flags, "/out:" + exe.name, *SOURCES, TEST]),
            ("run", [exe])):
        proc = subprocess.run(args, capture_output=True, cwd=run, timeout=45, stdin=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        out = proc.stdout + proc.stderr
        (run / (mode + "-" + phase + ".log")).write_bytes(out)
        results[phase] = dict(exit=proc.returncode, digest=sha256(out).hexdigest())
        if proc.returncode or proc.stderr or (phase == "compile" and out):
            raise RuntimeError(mode + " " + phase)
    lines = [f"{name}={count}" for name, count in GROUPS.items()]
    lines.append(f"checks={sum(GROUPS.values())}")
    if proc.stdout.decode("ascii").splitlines() != lines:
        raise ValueError("incomplete resource tests")


def main():
    if (sys.argv[1:] or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode or
            not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"] or
            sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("fixed Python 3.12.14 x64 and -I -B -X utf8 -W error required")
    if any(p.is_symlink() or p.is_junction() for p in (AREA, AREA.parent)):
        raise ValueError("invalid local root")
    AREA.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=AREA, prefix="resource-"))
    print(run.name, flush=True)
    report = dict(inputs=inputs(), compiler=sha256(CSC.read_bytes()).hexdigest(), passed=False)
    try:
        check(run, "checked", ["/checked+"], report)
        check(run, "optimized", ["/optimize+", "/checked-"], report)
        if (inputs() != report["inputs"] or None in report["inputs"].values()
                or sha256(CSC.read_bytes()).hexdigest() != report["compiler"]):
            raise ValueError("resource test inputs or results changed")
        report.update(checks=GROUPS, total=sum(GROUPS.values()), passed=True)
        print("checks=" + str(report["total"]))
    finally:
        data = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("ascii")
        with (run / "result.json").open("xb") as out:
            out.write(data)
        print(sha256(data).hexdigest())


if __name__ == "__main__":
    main()
