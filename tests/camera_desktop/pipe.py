"""Real C# host + current source. Each small archive is fresh. No real media."""
from contextlib import ExitStack, chdir, closing
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from host import ROOT, HERE, SOURCES, CSC, bridge, build, entry, execute, files, fresh, require, sha
import legacy_check
from seed import seed, detached
from rl_archive import Archive
from rl_library import digest, write_new


def inputs():
    paths = [*SOURCES, HERE/"ClientTests.cs", HERE/"SourceLauncher.cs", HERE/"pipe.py", HERE/"host.py",
             ROOT/"tests/camera_host/seed.py", ROOT/"tests/camera_archive/fixtures.py",
             ROOT/"tests/camera_history_compat/legacy_check.py"]
    for folder in ("src/core", "components/rl_camera", "components/rl_camera_history",
                   "components/rl_camera_store", "components/rl_timeline"):
        paths.extend((ROOT/folder).glob("*.py"))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in paths}


def blank(work, enabled):
    src = work.parent/(work.name+".mp4")
    write_new(src, legacy_check.PAYLOAD)
    with chdir(work), closing(Archive(create_camera=enabled)) as db:
        archive = db.status()[1]["archive"]
        item = dict(fingerprint=legacy_check.FP, name=src.name, source=str(src), size=src.stat().st_size,
                    mode="reference", staged=None)
        op = legacy_check.token()
        db.library_commit(archive, 0, op, digest(op.encode()), item, lambda: False)


def small(pins, run, exe):
    def folder(name):
        work = run/name
        work.mkdir()
        pins.enter_context(files.pin(work))
        return work

    source = folder("live")
    _, rev, first, second = seed(source)
    require(rev == 16, "sequence")
    for case in ("offline", "broken", "advance", "unsupported", "empty"):
        work = folder(case)
        if case in ("empty", "unsupported"):
            blank(work, case == "empty")
            fp = legacy_check.FP
        else:
            detached(source, work)
            fp = first
        if case == "broken":
            folder_path = work/"archive"/"videos"/fp/"camera"
            name, = [s for s in os.listdir(files.native(folder_path)) if s.endswith(".axis")]
            with files.native(folder_path/name).open("r+b") as stream:
                require(stream.read(8) == b"RLAXIS01", "fixture axis")
                stream.seek(0)
                stream.write(b"S")
        before = legacy_check.snapshot(work)
        output = execute(run, case, [exe, case, work, fp, second])
        require(output == [{"offline":"offline 11 2 10 3 7","advance":"stale 16 17"}.get(case, case)], case)
        after = legacy_check.snapshot(work)
        if case == "advance":
            require(len(after) == len(before)+3 and before.items() <= after.items(), "one new label")
        else:
            require(before == after, "unchanged")
        print(*output, flush=True)


def maximum(pins, run, exe):
    # Only the already attested artificial TEST-218A clock. Pin its entire
    # immutable archive through the run so the initial status cannot repair it.
    work = ROOT/".local"/"218-archive"/"tmpxrxd5yw0"/"max"
    for p in (work.parent.parent, work.parent, work):
        pins.enter_context(files.pin(p))
    archive = work/"archive"
    evidence = json.loads((ROOT/"docs/06-测试与验收/M1-机位历史分页.json").read_bytes())["maximum"]
    paths = {}

    def lock(p):
        pins.enter_context(files.pin(p))
        for name in os.listdir(files.native(p)):
            sub = p/name
            if files.native(sub).is_dir():
                lock(sub)
            elif sub != archive/"writer.lock":
                handle = pins.enter_context(files._file(sub))
                paths[sub.relative_to(archive).as_posix()] = file_digest(handle, "sha256").hexdigest()

    lock(archive)
    fp = digest(b"TEST-218A synthetic timeline only")
    require(len(paths) == 10 and paths["commits/000000000002.json"] == evidence["head"]
            and paths["videos/"+fp+"/camera/"+evidence["axis"]+".axis"] == evidence["axis"], "clock")
    for n in range(3):
        name = f"{n:012}.json"
        receipt = json.loads(files.read(archive/"receipts"/name, 1024))
        require(receipt["sha256"] == paths["commits/"+name], "receipt")
    lines = execute(run, "max", [exe, "max", work, fp], timeout=170)
    require(len(lines) == 2 and lines[1] == "closed", "EOF")
    values = lines[0].split()
    require(values[:2] == ["max","cancel/cold/child/next_ms"] and len(values) == 6, "timing")
    cancel, cold, child, warm = map(int, values[2:])
    require(cold > 0 and cancel >= 0 and child >= 0 and warm >= 0, "elapsed")
    for rel, expected in paths.items():
        with files._file(archive/rel) as handle:
            require(file_digest(handle, "sha256").hexdigest() == expected, "clock changed")
    print(*lines, flush=True)


def main():
    entry()
    require(sys.argv[1:] in ([], ["--max"]), "arguments")
    with ExitStack() as pins:
        run = fresh(pins)
        start = inputs()
        launcher = bridge(run)
        exe = build(run, "ClientTests", [*SOURCES, HERE/"ClientTests.cs"])
        if sys.argv[1:]:
            maximum(pins, run, exe)
        else:
            small(pins, run, exe)
        require(inputs() == start, "code changed")
        report = dict(compiler=sha(CSC), launcher=sha(launcher), client=sha(exe), inputs=start,
                      logs={p.name:sha(p) for p in run.glob("*.log")}, maximum=bool(sys.argv[1:]))
        encoded = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
        write_new(run/"passed.json", encoded)
        print("OK", sha256(encoded).hexdigest(), flush=True)


if __name__ == "__main__":
    main()
