"""EXP-020. One private synthetic job for first delivery and paired opening costs."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from experiments.exp019 import run as decoding
from experiments.exp019.run import h, require, measure, suite, fixture, observe, comparison
from experiments.exp018 import run as holding
from experiments.exp017 import run as metadata


TASK = "017L-combined"
WORKER = HERE / "chain.py"
PINS = {
    16: "b18d56580ed1533d7b70b07fb910b636ece3e301230a9fe941a408942eb0651a",
    17: "cac1d31cd1c9b32e91d19e380b7a0e1088693d1a42ce7e32316364ad2c5382e7",
    18: "f40c5b2cd7433d88b10c5f9d35080a6a3ada3726bead689e564b1ad61be482c0",
    19: "fbc469ff0a84d1dd7ac81a1f070b9fe24efa027c5c235551509ddbd7293080e7",
}


def scripts():
    return tuple(sorted(HERE.glob("*.py")))


def config():
    # config() also resolves the registered tool directory. Call only outside
    # session lifetimes. No loaded executable or cached verification crosses runs.
    inputs = {}
    for number, source in ((16, comparison), (17, metadata), (18, holding), (19, decoding)):
        path = ROOT / f"docs/07-算法实验/EXP-{number:03}.json"
        require(suite.digest(path) == PINS[number], "diagnostic reference")
        archived = suite.load(path)
        previous = archived["run"]["config"] if number == 18 else archived["config"]
        record = source.config()
        require(suite.encoded(record) == suite.encoded(previous), "diagnostic setup")
        for name, digest in record["inputs"].items():
            require(inputs.setdefault(name, digest) == digest, "dependency mismatch")
        inputs[path.relative_to(ROOT).as_posix()] = PINS[number]
    for path in scripts():
        inputs[path.relative_to(ROOT).as_posix()] = suite.digest(path)
    record.update(task=TASK, inputs=inputs, synthetic=suite.SYNTHETIC)
    return record


def _job(folder):
    require(folder.parent == suite.AREA and re.fullmatch(r"tmp[a-z0-9_]{8}", folder.name), "workspace")
    require({p.name for p in folder.iterdir()} == suite.FILES, "job inputs")
    command = [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(WORKER), folder.name]
    with (folder / "samples.json").open("xb") as output:
        with observe.offline.lifetime_job() as job:
            with observe.offline.guarded_child(job, command, ROOT, folder) as (proc, thread):
                data = comparison._track(job, proc, thread)
        raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("ascii")
        require(output.write(raw) == len(raw), "sample write")
        output.flush()
        os.fsync(output.fileno())
    return dict(data["summary"], samples_sha256=hashlib.sha256(raw).hexdigest())


def run():
    with suite.workspace() as folder, ExitStack() as stack:
        print(folder.name, flush=True)
        failure = dict(task=TASK, passed=False)
        phase = "config"
        try:
            for parent in (HERE.parent, HERE):
                stack.enter_context(h.files.pin(parent))
            for path in scripts():
                stack.enter_context(h.files._file(path))
            start = dict(config=config(), utc=suite.stamp())
            suite.publish(folder / "start.json", start)
            phase = "fixture"
            plan = fixture.create(folder)
            suite.publish(folder / "plan.json", plan)
            measure.verify_plan(plan, measure.baseline()["fixture"])
            print("input", plan["bytes"], plan["sha256"], flush=True)
            inputs = {f: stack.enter_context(h.files._file(folder / f)) for f in suite.FILES}
            suite.confirm(inputs["input.mp4"], plan)
            phase = "observation"
            observation = _job(folder)
            suite.publish(folder / "observer.json", observation)
            failure["observer"] = observation
            require(comparison._within_limit(observation["peak_working_set_bytes"]), "working set")
            roles = measure.verify_resources(folder, observation)
            suite.confirm(inputs["input.mp4"], plan)
            phase = "verification"
            from experiments.exp020 import chain as worker
            require(Path(worker.__file__).resolve() == WORKER, "worker origin")
            data = suite.load(folder / "worker.json")
            summary = worker.verify(data, plan, observation["wall_ns"])
            require(type(summary) is dict and summary, "empty result")
            require(suite.encoded(config()) == suite.encoded(start["config"]), "config changed")
            records = comparison._records(folder, start, plan, observation, data)
            report = dict(task=TASK, passed=True, synthetic=True, stable=True, baseline=PINS[19],
                          summary=summary, observer=observation, roles=roles, records=records,
                          sample_under_1536_mib=True, utc=suite.stamp())
            phase = "publication"
            print("result", suite.publish(folder / "result.json", report), flush=True)
        except Exception as error:
            failure.update(phase=phase, error=type(error).__name__, utc=suite.stamp())
            suite.publish(folder / "run_failure.json", failure)
            raise


if __name__ == "__main__":
    require(len(sys.argv) == 1, "no arguments")
    run()
