"""TEST-017L l01–02. Measure a fixed synthetic scan comparison in a private job."""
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
from experiments.exp016 import test_scans
from experiments.exp015 import fixture, observe, run as suite
from experiments.exp015.run import h, require

measure = test_scans.measure
TASK = "017L-thread"
WORKER = HERE / "worker.py"
SCRIPTS = (HERE / "test_scans.py", HERE / "run.py", WORKER)
LIMIT = 1536 << 20


def config():
    # Includes the signed 017K setup, its pinned 017J fixture and the l02 controls.
    current = test_scans.config()
    for path in SCRIPTS:
        key = path.relative_to(ROOT).as_posix()
        digest = suite.digest(path)
        require(current["inputs"].setdefault(key, digest) == digest, "script changed")
    current.update(task=TASK, working_set_limit_bytes=LIMIT)
    return current


def _within_limit(peak):
    require(type(peak) is int and peak > 0, "working set")
    return peak <= LIMIT


def _track(job, process, thread):
    # Only this single-purpose observer process is instrumented. Keep each
    # original sample, including the one that triggers a private-job stop.
    sample = observe._sample
    stopped = False

    def bounded(group, began, identities):
        nonlocal stopped
        row = sample(group, began, identities)
        if not stopped and sum(item["working_set_bytes"] for item in row["members"]) > LIMIT:
            require(observe.offline.terminate_group(job, 5), "working set stop")
            stopped = True
        return row

    observe._sample = bounded
    try:
        return observe._track(job, process, thread, measure.TIMEOUT)
    finally:
        observe._sample = sample


def _job(folder):
    require(folder.parent == suite.AREA and re.fullmatch(r"tmp[a-z0-9_]{8}", folder.name),
            "worker directory")
    require({p.name for p in folder.iterdir()} == suite.FILES, "worker inputs")
    command = [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(WORKER), folder.name]
    with (folder / "samples.json").open("xb") as output:
        with observe.offline.lifetime_job() as job:
            with observe.offline.guarded_child(job, command, ROOT, folder) as (proc, thread):
                data = _track(job, proc, thread)
        raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("ascii")
        require(output.write(raw) == len(raw), "sample write")
        output.flush()
        os.fsync(output.fileno())
    return dict(data["summary"], samples_sha256=hashlib.sha256(raw).hexdigest())


def _records(folder, start, plan, observation, data):
    files = {"start.json": start, "plan.json": plan, "observer.json": observation, "worker.json": data}
    expected = {k: hashlib.sha256(suite.encoded(v)).hexdigest() for k, v in files.items()}
    expected.update({"input.mp4": suite.SYNTHETIC, "samples.json": observation["samples_sha256"]})
    require({p.name for p in folder.iterdir()} == set(expected), "residue")
    require(all(suite.digest(folder / name) == digest for name, digest in expected.items()),
            "changed records")
    return expected


def run():
    # EXP-015 creates an exclusive new input and rejects every other directory.
    with suite.workspace() as folder, ExitStack() as stack:
        print(folder.name, flush=True)
        phase = "config"
        failure = dict(task=TASK, passed=False)
        try:
            for parent in (HERE.parent, HERE):
                stack.enter_context(h.files.pin(parent))
            for script in SCRIPTS:
                stack.enter_context(h.files._file(script))
            start = dict(config=config(), utc=suite.stamp())
            suite.publish(folder / "start.json", start)
            phase = "fixture"
            plan = fixture.create(folder)
            suite.publish(folder / "plan.json", plan)
            measure.verify_plan(plan, measure.baseline()["fixture"])
            print("input", plan["bytes"], plan["sha256"], flush=True)

            handles = {name: stack.enter_context(h.files._file(folder / name)) for name in suite.FILES}
            suite.confirm(handles["input.mp4"], plan)
            phase = "observation"
            observation = _job(folder)
            suite.publish(folder / "observer.json", observation)
            failure["observer"] = observation
            within = _within_limit(observation["peak_working_set_bytes"])
            failure["sample_under_1536_mib"] = within
            require(within, "working set exceeded")
            roles = measure.verify_resources(folder, observation)
            suite.confirm(handles["input.mp4"], plan)

            phase = "verification"
            from experiments.exp016 import worker
            require(Path(worker.__file__).resolve() == WORKER, "worker origin")
            data = suite.load(folder / "worker.json")
            summary = worker.verify(data, plan, observation["wall_ns"])
            require(type(summary) is dict and summary, "empty comparison")
            require(suite.encoded(config()) == suite.encoded(start["config"]), "changed inputs")
            records = _records(folder, start, plan, observation, data)
            report = dict(task=TASK, passed=True, stable=True, baseline=test_scans.PIN,
                          summary=summary, observer=observation, roles=roles, records=records,
                          sample_under_1536_mib=within, utc=suite.stamp())
            phase = "publication"
            digest = suite.publish(folder / "result.json", report)
        except Exception as exc:
            failure.update(phase=phase, error=type(exc).__name__, utc=suite.stamp())
            suite.publish(folder / "run_failure.json", failure)
            raise
        print("result", digest, flush=True)


if __name__ == "__main__":
    require(len(sys.argv) == 1, "no arguments")
    run()
