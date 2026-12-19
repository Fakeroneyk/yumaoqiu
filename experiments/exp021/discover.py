"""EXP-021. Create candidate identities for three new synthetic fixtures. No path input."""
from contextlib import ExitStack
from pathlib import Path
import sys
from time import perf_counter_ns as now

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from experiments.exp020 import run as previous
from experiments.exp020.run import h, require, suite, measure
from experiments.exp021 import source


REFERENCE = ROOT / "docs/07-算法实验/EXP-020.json"
PIN = "5666ff3835d8cf4dc89d68698e75bb4402a60badc627b983fdda6ca7c92d07a4"


def setup():
    require(suite.digest(REFERENCE) == PIN, "020 reference")
    record = previous.config()
    require(suite.encoded(record) == suite.encoded(suite.load(REFERENCE)["config"]), "020 setup")
    require(source.LENGTHS == (240, 720, 1440)
            and all(type(n) is int for n in source.LENGTHS), "durations")
    for path in (HERE / "discover.py", HERE / "source.py", REFERENCE):
        record["inputs"][path.relative_to(ROOT).as_posix()] = suite.digest(path)
    record.update(task="017L-duration-fixtures", lengths=list(source.LENGTHS))
    return record


def windows(n):
    require(type(n) is int and n in source.LENGTHS, "duration")
    return 0, (n - 120) // 2, n - 120, 0


def positions(n):
    _, middle, last, _ = windows(n)
    return [middle + i for i in suite.ORDER], [0, 119, last, n - 1]


def stable(plan):
    suite.timing([plan["encode_ns"], plan["probe_ns"]], 2, 0)
    return {k: v for k, v in plan.items() if k not in ("encode_ns", "probe_ns")}


def reference(stream, n):
    main, edges = positions(n)
    requested = sorted(set(main + edges))
    start = now()
    hashes = source.reference(stream, requested, n)
    elapsed = now() - start
    require(list(hashes) == requested, "source reference order")
    for value in hashes.values():
        suite.check_sha(value)
    return {str(i): hashes[i] for i in requested}, elapsed


def discover():
    # Only fresh, exclusive outputs generated in this process may supply
    # candidate fingerprints. No previous fixture can become an input here.
    with ExitStack() as stack:
        for parent in (HERE.parent, HERE):
            stack.enter_context(h.files.pin(parent))
        for script in ("discover.py", "source.py"):
            stack.enter_context(h.files._file(HERE / script))
        before = setup()
        signed = measure.baseline()
        for n in source.LENGTHS:
            with suite.workspace() as folder:
                print("fixture", n, folder.name, flush=True)
                phase = "start"
                try:
                    suite.publish(folder / "start.json", dict(config=before, frames=n, utc=suite.stamp()))
                    phase = "create"
                    plan = source.create(folder, n)
                    suite.publish(folder / "plan.json", plan)
                    phase = "sequential"
                    if n == 240:
                        measure.verify_plan(plan, signed["fixture"])
                    require({p.name for p in folder.iterdir()} == suite.FILES, "workspace")
                    with h.files._file(folder / "input.mp4") as stream:
                        require(suite.sha(stream) == plan["sha256"], "changed fixture")
                        hashes, elapsed = reference(stream, n)
                        require(suite.sha(stream) == plan["sha256"], "changed source")
                    if n == 240:
                        calls = signed["calls"]
                        require(hashes == calls["source"]["reference"] | calls["edges"]["reference"],
                                "017J image mismatch")
                    phase = "record"
                    require(suite.encoded(before) == suite.encoded(setup()), "inputs changed")
                    record = dict(frames=n, expected=stable(plan), rgb=hashes, reference_ns=elapsed,
                                  start=suite.digest(folder / "start.json"),
                                  plan=suite.digest(folder / "plan.json"))
                    print("candidate", n, plan["bytes"], plan["sha256"],
                          suite.publish(folder / "candidate.json", record), flush=True)
                except Exception as error:
                    suite.publish(folder / "failure.json",
                                  dict(phase=phase, frames=n, error=type(error).__name__, utc=suite.stamp()))
                    raise


if __name__ == "__main__":
    require(len(sys.argv) == 1, "no arguments")
    discover()
