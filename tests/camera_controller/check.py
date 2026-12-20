"""TEST-222A. Real pipe with a controllable UI-continuation queue, synthetic only."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "camera_desktop"))
from host import ROOT, SOURCES, CSC, bridge, build, entry, execute, files, sha, require
from seed import seed, detached
from legacy_check import snapshot
from rl_library import write_new

AREA = ROOT / ".local/222-controller"
EXTRA = [ROOT / "src/desktop" / (name + ".cs") for name in
         ("HistoryController", "ImportController", "CameraController", "CameraNotice")]


def run_folder(pins, area=AREA):
    for p in (ROOT, area.parent, area):
        if p == area:
            p.mkdir(exist_ok=True)
        pins.enter_context(files.pin(p))
    run = Path(tempfile.mkdtemp(dir=area))
    pins.enter_context(files.pin(run))
    print(run.name, flush=True)
    return run


def main():
    entry()
    require(len(sys.argv) == 1, "arguments")
    with ExitStack() as pins:
        run = run_folder(pins)
        launcher = bridge(run)
        src = [*SOURCES, *EXTRA, HERE / "ControllerTests.cs"]
        inputs = {p.relative_to(ROOT).as_posix(): sha(p) for p in src}
        exe = build(run, "ControllerTests", src)
        live, offline = run / "live", run / "offline"
        for p in (live, offline):
            p.mkdir()
            pins.enter_context(files.pin(p))
        _, revision, first, second = seed(live)
        require(revision == 16 and first != second, "fixture")
        detached(live, offline)
        before = snapshot(offline)
        result = execute(run, "controller", [exe, offline, first], timeout=80)
        require(result == ["syntax binding paging return cancellation late exit"], "controller")
        require(len(before) == 54 and snapshot(offline) == before, "archive")
        require(inputs == {p.relative_to(ROOT).as_posix(): sha(p) for p in src}, "inputs")
        proof = dict(inputs=inputs, compiler=sha(CSC), test=sha(exe), bridge=sha(launcher), scenarios=result)
        write_new(run / "passed.json", json.dumps(proof, sort_keys=True).encode())
        print("passed", *result, sha(run / "passed.json"))


if __name__ == "__main__":
    main()
