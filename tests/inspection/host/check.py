"""TEST-109B3a. Run the C#5 wire and controller checks without UI or media."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "src/desktop"
HOST = [SOURCE / name for name in ("ImportController.cs", "DesktopProtocol.cs", "ImportProtocol.cs",
                                     "HistoryProtocol.cs", "HistoryController.cs")]
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def main():
    if sys.argv[1:] not in ([], ["--regression"]):
        raise ValueError("expected no options or --regression")
    suites = [(Path(__file__).with_name("InspectionTests.cs").resolve(), [])]
    if sys.argv[1:]:
        suites.extend([(ROOT / "tests/relink/host/SourceTests.cs", []),
                       (ROOT / "tests/catalog/host/CatalogTests.cs", ["--timeout"])])
    files = [Path(__file__).resolve(), *HOST, SOURCE / "StudioWindow.cs", *(s for s, _ in suites)]

    def inputs():
        return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in files}

    area = ROOT / ".local/109b3-host"
    if any(p.is_symlink() or p.is_junction() for p in (area.parent, area)):
        raise ValueError("unsafe scratch area")
    area.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=area))
    print(run.name, flush=True)
    report = dict(inputs=inputs(), passed=False)
    try:
        for suite, options in suites:
            name = suite.stem
            exe = name + ".exe"
            report[name] = dict(options=options)
            for phase, args in (
                ("compile", [CSC, "/nologo", "/platform:x64", "/codepage:65001", "/warnaserror",
                             "/utf8output", "/langversion:5", "/out:" + exe, *HOST, suite]),
                ("run", [run / exe, *options]),
            ):
                proc = subprocess.run(args, cwd=run, capture_output=True, timeout=65,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
                (run / (name + "-" + phase + ".log")).write_bytes(proc.stdout + proc.stderr)
                report[name][phase] = proc.returncode
                if proc.returncode or proc.stderr:
                    raise RuntimeError(name + " " + phase)
            checks = proc.stdout.decode("ascii").splitlines()
            if not checks or not checks[-1].startswith("checks="):
                raise ValueError("incomplete run")
            report[name]["checks"] = checks
            print(name, ", ".join(checks), flush=True)
        if inputs() != report["inputs"]:
            raise ValueError("inputs changed during test")
        window = " ".join((SOURCE / "StudioWindow.cs").read_text(encoding="utf8").split())
        gate = ("if (requestDeadline != 0 && (imports == null || !imports.Busy)) return; "
                "if (ready && imports != null && (requestDeadline == 0 || "
                "DesktopProtocol.AllowedDuringRequest(message, imports.SourceRunning))) imports.Handle(message);")
        if window.count(gate) != 1:
            raise ValueError("unexpected archive/selection request gate")
        report["window_gate_static"] = True
        report["passed"] = True
    finally:
        data = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        with (run / "report.json").open("xb") as f:
            f.write(data)
        print(sha256(data).hexdigest())


if __name__ == "__main__":
    main()
