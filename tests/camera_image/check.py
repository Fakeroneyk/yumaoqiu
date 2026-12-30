"""TEST-242. Build the Windows bitmap path and compare with fresh synthetic recordings."""
from contextlib import ExitStack
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent/"camera_desktop"), str(HERE)]
import host
from host import ROOT, build, entry, execute, require, sha

SOURCE = ROOT/"src/desktop/CameraFrameImage.cs"
CHECKS = [HERE/"FrameChecks.cs", HERE/"PixelChecks.cs"]


def inputs():
    paths = [SOURCE, *CHECKS, HERE/"check.py", HERE/"fixtures_rgb.py", Path(host.__file__)]
    paths.extend((ROOT/"components/rl_timeline").glob("*.py"))
    paths.extend((ROOT/"src/core").glob("*.py"))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in paths}


def samples(run):
    from fixtures_rgb import create
    records = create(run)
    require(len(records) == 16, "fixture count")
    seen, rows = set(), []
    for sample in records:
        name = sample["id"]
        w, h, a = (sample[k] for k in ("width", "height", "rotation"))
        require(re.fullmatch("[a-z0-9_]+", name) and name not in seen, "fixture id")
        seen.add(name)
        for suffix, key in ((".rgb", "sha256"), (".expected", "expected_sha256")):
            path = run/(name+suffix)
            require(path.stat().st_size == w*h*3 and sha(path) == sample[key], "fixture digest")
        rows.append(f"{name} {w} {h} {a} {sample['sha256']}")
    require(sorted(x["rotation"] for x in records) == sorted([0, 90, 180, 270]*4),
            "angles")
    with (run/"images.txt").open("x", encoding="ascii") as stream:
        stream.writelines(row+"\n" for row in rows)
    return records


def main():
    entry()
    require(len(sys.argv) == 1, "arguments")
    host.AREA = ROOT/".local/242-image"
    with ExitStack() as pins:
        run = host.fresh(pins)
        start = inputs()
        app = build(run, "FrameChecks", ["/optimize+", "/checked+", "/r:System.Drawing.dll", SOURCE, *CHECKS])
        records = samples(run)
        results = {}
        for test in ("small", "large"):
            lines = execute(run, test, [app, test], timeout=90)
            require(lines and lines[-1] == "PASS "+test, test)
            results[test] = lines
            print(*lines, sep="\n", flush=True)
        require(inputs() == start, "code changed")
        report = dict(compiler=sha(host.CSC), program=sha(app), inputs=start,
                      logs={p.name: sha(p) for p in run.glob("*.log")},
                      fixtures=records, results=results)
        with (run/"passed.json").open("xb") as output:
            output.write(json.dumps(report, sort_keys=True, separators=(",", ":")).encode())
        print("OK", sha(run/"passed.json"), flush=True)


if __name__ == "__main__":
    main()
