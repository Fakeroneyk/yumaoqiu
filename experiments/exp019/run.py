"""EXP-019. Observe input decoder options inside an isolated 4K synthetic job."""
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
from experiments.exp015 import fixture, observe, run as suite
from experiments.exp015.run import h, require
from experiments.exp016 import run as comparison
from experiments.exp016 import test_scans


measure = comparison.measure
TASK = "017L-input-decoder"
WORKER = HERE / "worker.py"
REFERENCE = ROOT / "docs/07-算法实验/EXP-016.json"
PIN = "b18d56580ed1533d7b70b07fb910b636ece3e301230a9fe941a408942eb0651a"


def scripts():
    return tuple(sorted(HERE.glob("*.py")))


def config():
    record = comparison.config()
    require(suite.digest(REFERENCE) == PIN
            and suite.encoded(suite.load(REFERENCE)["config"]) == suite.encoded(record), "016 setup")
    for path in (REFERENCE, *scripts()):
        record["inputs"][path.relative_to(ROOT).as_posix()] = suite.digest(path)
    record["task"] = TASK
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
            from experiments.exp019 import worker
            require(Path(worker.__file__).resolve() == WORKER, "worker origin")
            data = suite.load(folder / "worker.json")
            summary = worker.verify(data, plan, observation["wall_ns"])
            require(type(summary) is dict and summary, "empty result")
            require(suite.encoded(config()) == suite.encoded(start["config"]), "config changed")
            records = comparison._records(folder, start, plan, observation, data)
            report = dict(task=TASK, passed=True, synthetic=True, stable=True, baseline=PIN,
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
