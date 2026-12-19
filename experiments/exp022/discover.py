"""EXP-022. Establish identities for a fixed set of freshly generated silent inputs."""
from contextlib import ExitStack, contextmanager
import hashlib
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from experiments.exp021 import run as previous
from experiments.exp021.run import h, require, same, suite
from experiments.exp022 import source


REFERENCE = ROOT / "docs/07-算法实验/EXP-021.json"
PIN = "e8e97734918a830324df998aad75a36cc21f18731f34a8a655678e6e9804955c"
CASES = ("closed", "open", "offset", "variable")


def config():
    require(suite.digest(REFERENCE) == PIN and source.CASES == CASES, "reference")
    record = previous.config()
    require(same(record, suite.load(REFERENCE)["config"]), "021 setup")
    for path in (REFERENCE, *sorted(HERE.glob("*.py"))):
        record["inputs"][path.relative_to(ROOT).as_posix()] = suite.digest(path)
    record.update(task="017L-silent-equivalence", cases=list(CASES))
    return record


@contextmanager
def locked(retain):
    with ExitStack() as stack:
        for parent in (HERE.parent, HERE):
            stack.enter_context(h.files.pin(parent))
        for file in (REFERENCE, *sorted(HERE.glob("*.py"))):
            stack.enter_context(h.files._file(file))
        before = config()
        yield before
        require(same(before, config()), "changed configuration")
        retain.enter_context(stack.pop_all())


def signature(plan):
    stable = previous.discover.stable(plan)
    return dict(sha256=plan["sha256"], bytes=plan["bytes"], probe_sha256=plan["probe_sha256"],
                plan_sha256=hashlib.sha256(suite.encoded(stable)).hexdigest())


def confirm(stream, plan):
    require(not stream.writable() and os.fstat(stream.fileno()).st_size == plan["bytes"]
            and 0 < plan["bytes"] <= 128 << 20 and suite.sha(stream) == plan["sha256"], "source changed")
    stream.seek(0)


@contextmanager
def generated(case, setup, hold=None):
    require(case in CASES, "unknown case")
    with ExitStack() as stack:
        folder = stack.enter_context(suite.workspace())
        print(case, folder.name, flush=True)
        phase = "create"
        try:
            a = suite.publish(folder / "start.json", dict(config=setup, case=case, utc=suite.stamp()))
            plan = source.create(folder, case)
            b = suite.publish(folder / "plan.json", plan)
            phase = "check"
            require({p.name for p in folder.iterdir()} == suite.FILES, "source residue")
            held = {p: stack.enter_context(h.files._file(folder / p)) for p in suite.FILES}
            stream = held["input.mp4"]
            confirm(stream, plan)
            require(suite.sha(held["start.json"]) == a and suite.sha(held["plan.json"]) == b
                    and same(source.arguments(case), plan["args"]) and case == plan["case"], "plan")
            phase = "comparison"
            yield folder, stream, plan
            confirm(stream, plan)
            require({p.name for p in folder.iterdir()} == suite.FILES, "workspace residue")
            if hold is not None:
                hold.enter_context(stack.pop_all())
        except Exception as exc:
            suite.publish(folder / "failure.json", dict(phase=phase, case=case, error=type(exc).__name__))
            raise


def main():
    with suite.workspace() as ledger, ExitStack() as held, ExitStack() as gate:
        setup = gate.enter_context(locked(held))
        print("discovery", ledger.name, flush=True)
        suite.publish(ledger / "start.json", dict(config=setup, utc=suite.stamp()))
        outputs = {}
        for case in CASES:
            with generated(case, setup) as (folder, _, plan):
                item = signature(plan)
                outputs[case] = dict(source=folder.name, identity=item)
                print(case, item, flush=True)
        gate.close()  # final configuration verification while all source files remain pinned
        print("identities", suite.publish(ledger / "identities.json", outputs))


if __name__ == "__main__":
    require(len(sys.argv) == 1, "no arguments")
    main()
