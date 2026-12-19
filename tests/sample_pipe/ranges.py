"""TEST-109B3b d08.7. Compile and check the host's byte ranges without media or UI."""
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src/desktop/SampleRange.cs"
SUITE = Path(__file__).resolve().with_name("RangeTests.cs")
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
SEED = 109307
FIXED, RANDOM = 67, 4096
MAX = (1 << 63) - 1


def vectors():
    """Bound a Python slice with arbitrary-precision integers, then make the HTTP form."""
    rng = random.Random(SEED)
    for _ in range(RANDOM):
        size = rng.choice([1, 262145, 5000000001, MAX, rng.randint(1, MAX)])
        points = [0, 1, size - 1, size, size + 1, MAX, MAX + 1,
                  rng.randrange(size), rng.randrange(size), rng.getrandbits(64)]
        start, end = rng.choices(points, k=2)
        kind = rng.randrange(3)
        if kind == 0:
            text = f"{start}-{end}"
            span, valid = slice(start, end + 1), start <= MAX and end <= MAX
        elif kind == 1:
            text = f"{start}-"
            span, valid = slice(start, None), start <= MAX
        else:
            text = f"-{end}"
            span, valid = slice(-end, None), 0 < end <= MAX
        first, stop, _ = span.indices(size)
        expected = f"206\t{first}\t{stop - 1}" if valid and first < stop else "416\t0\t-1"
        yield f"{size}\tbytes={text}\t{expected}\n"


def inputs():
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            for p in (Path(__file__).resolve(), SOURCE, SUITE)}


def main():
    if sys.argv[1:] or sys.version_info[:3] != (3, 12, 14) or sys.maxsize != MAX:
        raise SystemExit("Run with Python 3.12.14 x64 and no arguments")
    area = ROOT / ".local/121-range"
    if any(p.is_symlink() or p.is_junction() for p in (area.parent, area)):
        raise ValueError("unsafe scratch area")
    area.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=area))
    print(run.name, flush=True)
    data = "".join(vectors()).encode("ascii")
    report = dict(inputs=inputs(), python=sys.version.split()[0], passed=False,
                  seed=SEED, vectors=sha256(data).hexdigest())
    try:
        report["compiler"] = sha256(CSC.read_bytes()).hexdigest()
        exe = "RangeTests.exe"
        for phase, args, stdin in (
            ("compile", [CSC, "/nologo", "/platform:x64", "/warnaserror", "/checked+",
                         "/codepage:65001", "/utf8output", "/langversion:5", "/out:" + exe,
                         SOURCE, SUITE], b""),
            ("run", [run / exe], data),
        ):
            proc = subprocess.run(args, input=stdin, capture_output=True, cwd=run, timeout=30,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            report[phase] = proc.returncode
            # Diagnostics may contain absolute paths. Keep only compiler codes or a case number.
            if proc.returncode or proc.stderr:
                codes = re.findall(rb"CS[0-9]{4}|failed=[0-9]+", proc.stdout + proc.stderr)
                report["errors"] = [code.decode("ascii") for code in codes]
                raise RuntimeError(phase, report["errors"])
        if proc.stdout.splitlines() != [f"fixed={FIXED} random={RANDOM}".encode("ascii")]:
            raise ValueError("incomplete range checks")
        if inputs() != report["inputs"]:
            raise ValueError("inputs changed during test")
        report.update(fixed=FIXED, random=RANDOM, checks=FIXED + RANDOM, passed=True)
        print(proc.stdout.decode("ascii").strip())
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report["failure"] = type(exc).__name__
        raise SystemExit(f"range checks failed {report.get('errors', [])}") from None
    finally:
        output = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        with (run / "report.json").open("xb") as f:
            f.write(output)
        print(sha256(output).hexdigest())


if __name__ == "__main__":
    main()
