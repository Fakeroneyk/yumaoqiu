"""TEST-109B3d. Compile production C# and run checks against private scratch space."""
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
AREA = ROOT / ".local/157-host"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
PROTOCOL = ("DesktopProtocol", "ImportProtocol", "HistoryProtocol", "QualityProtocol")
SUITES = {
    "QualityProtocolTests": PROTOCOL,
    "QualityPendingTests": ("QualityPending",),
    "QualityDialogTests": (*PROTOCOL, "SampleProtocol", "SampleRange", "SampleResource", "SamplePlayback",
                           "QualityPending", "CoreClient", "QualitySession", "QualityDialog"),
    "QualityReviewTests": (*PROTOCOL, "SampleProtocol", "SampleRange", "SampleResource", "SamplePlayback",
                           "QualityPending", "CoreClient", "QualitySession", "QualityReview"),
    "QualitySessionTests": (*PROTOCOL, "SampleProtocol", "SampleRange", "SampleResource", "SamplePlayback",
                            "QualityPending", "CoreClient", "QualitySession"),
}
GROUPS = ["gates", "comparison", "restore", "cancel", "before-send", "refresh-bounds", "restart", "absent", "late", "handoff", "receipt-boundary", "joined", "restore-transfer"]


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def files(name):
    base_dir = ROOT / "tests/sample_window" if name == "QualityDialogTests" else HERE
    return [*(ROOT / "src/desktop" / (base + ".cs") for base in SUITES[name]), base_dir / (name + ".cs")]


def inputs():
    paths = {p for name in SUITES for p in files(name)}
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in [Path(__file__).resolve(), *sorted(paths)]}


def check_dir(path):
    if path.is_symlink() or path.is_junction() or path.resolve() != path:
        raise ValueError("unexpected scratch directory")


def main():
    if (sys.argv[1:] not in ([], ["--links"]) or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode
            or not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"]):
        raise ValueError("expected -I -B -X utf8 -W error")
    check_dir(AREA.parent)
    check_dir(AREA)
    AREA.mkdir(exist_ok=True)
    check_dir(AREA)
    run = Path(tempfile.mkdtemp(dir=AREA))
    check_dir(run)
    print(run.name, flush=True)
    report = dict(inputs=inputs(), compiler=sha(CSC), passed=False, links=bool(sys.argv[1:]), suites={})

    def exercise(folder, tag, cmd):
        env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR")}
        env.update(TEMP=str(folder), TMP=str(folder), PATH=str(Path(env["WINDIR"]) / "System32"))
        proc = subprocess.run(cmd, cwd=folder, env=env, timeout=100, capture_output=True,
                              stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        log = run / (tag + ".log")
        with log.open("xb") as out:
            out.write(proc.stdout + proc.stderr)
        report[tag] = dict(exit=proc.returncode, sha256=sha(log))
        if proc.returncode or proc.stderr:
            raise RuntimeError(tag)
        return proc.stdout.decode("ascii").splitlines()

    try:
        for suite in SUITES:
            folder = run / suite
            folder.mkdir()
            check_dir(folder)
            exe = run / (suite + ".exe")
            refs = ["/r:System.Windows.Forms.dll", "/r:System.Drawing.dll"] if suite == "QualityDialogTests" else []
            diagnostics = exercise(folder, suite + "-compile", [
                CSC, "/nologo", "/platform:x64", "/langversion:5", "/codepage:65001", "/checked+",
                "/warnaserror", "/utf8output", "/out:" + str(exe), *refs, *files(suite)])
            if diagnostics:
                raise ValueError("compiler diagnostics")
            options = sys.argv[1:] if suite == "QualityPendingTests" else []
            lines = exercise(folder, suite, [exe, *options])
            groups = GROUPS if suite == "QualitySessionTests" else []
            if suite == "QualityDialogTests":
                groups = ["comparison", "ticks", "receipts", "gestures"]
            if (not lines or lines[:-1] != groups or not re.fullmatch(r"checks=[1-9][0-9]*", lines[-1])):
                raise ValueError("missing checks")
            report["suites"][suite] = dict(checks=int(lines[-1][7:]), groups=groups)
        if inputs() != report["inputs"] or sha(CSC) != report["compiler"]:
            raise ValueError("inputs changed")
        report["passed"] = True
    finally:
        result = run / "result.json"
        with result.open("x", encoding="ascii", newline="\n") as out:
            out.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
        print(sha(result))


if __name__ == "__main__":
    main()
