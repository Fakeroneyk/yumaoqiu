"""EXP-021. Three preverified synthetic sources and three rotated Windows jobs."""
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
from time import perf_counter_ns as now

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from experiments.exp020.run import comparison, h, require, measure, observe, suite
from experiments.exp021 import discover, source


TASK = "017L-duration"
WORKER = HERE / "session_batch.py"
ANCHORS = HERE / "anchors.json"
PIN = "50644ef6659a1e6060d66ed97d4d3ca84f9a1e9869bd7bfaeab3c773c7c4bae5"
LENGTHS = (240, 720, 1440)
ORDERS = tuple(LENGTHS[i:] + LENGTHS[:i] for i in range(3))


def files():
    return (*sorted(HERE.glob("*.py")), ANCHORS)


def anchors():
    require(suite.digest(ANCHORS) == PIN, "fixture reference")
    return suite.load(ANCHORS)


def config():
    record = discover.setup()
    require(suite.digest(ANCHORS) == PIN, "reference")
    for path in files():
        record["inputs"][path.relative_to(ROOT).as_posix()] = suite.digest(path)
    record.update(task=TASK, orders=[list(t) for t in ORDERS], reference=PIN)
    return record


def same(left, right):
    return suite.encoded(left) == suite.encoded(right)


def verify_plan(n, plan, refs):
    require(type(n) is int and n in LENGTHS and type(plan) is dict, "duration")
    require(same(discover.stable(plan), refs[str(n)]["expected"])
            and same(plan["args"], source.arguments(n)), "synthetic plan")


def confirm(stream, n, refs):
    expected = refs[str(n)]["expected"]
    require(not stream.writable() and os.fstat(stream.fileno()).st_size == expected["bytes"]
            and suite.sha(stream) == expected["sha256"], "synthetic identity")
    stream.seek(0)


def _inputs(stack, before, refs):
    index = []
    for n in LENGTHS:
        folder = stack.enter_context(suite.workspace())
        print("source", n, folder.name, flush=True)
        try:
            start = dict(config=before, frames=n, utc=suite.stamp())
            a = suite.publish(folder / "start.json", start)
            plan = source.create(folder, n)
            b = suite.publish(folder / "plan.json", plan)
            verify_plan(n, plan, refs)
            require({p.name for p in folder.iterdir()} == suite.FILES, "source workspace")
            held = {p: stack.enter_context(h.files._file(folder / p)) for p in suite.FILES}
            confirm(held["input.mp4"], n, refs)
            require(suite.sha(held["start.json"]) == a and suite.sha(held["plan.json"]) == b,
                    "source metadata")
            index.append(dict(folder=folder.name, frames=n, start=a, plan=b))
        except Exception as error:
            suite.publish(folder / "failure.json", dict(frames=n, error=type(error).__name__))
            raise
    return index


@contextmanager
def opened(index, before, refs):
    require(type(index) is list and len(index) == len(LENGTHS), "source list")
    with ExitStack() as stack:
        streams = {}
        for n, row in zip(LENGTHS, index, strict=True):
            require(type(row) is dict and set(row) == {"folder", "frames", "start", "plan"}
                    and type(row["frames"]) is int and row["frames"] == n
                    and type(row["folder"]) is str, "source record")
            folder = stack.enter_context(suite.workspace(row["folder"]))
            require({p.name for p in folder.iterdir()} == suite.FILES, "source residue")
            for kind in ("start", "plan"):
                path = folder / (kind + ".json")
                stream = stack.enter_context(h.files._file(path))
                require(suite.sha(stream) == row[kind], "source record digest")
            start = suite.load(folder / "start.json")
            require(same(before, start["config"]) and type(start["frames"]) is int
                    and start["frames"] == n, "source configuration")
            verify_plan(n, suite.load(folder / "plan.json"), refs)
            streams[n] = stack.enter_context(h.files._file(folder / "input.mp4"))
            confirm(streams[n], n, refs)
        yield streams
        for n in LENGTHS:
            confirm(streams[n], n, refs)


def _job(folder):
    require({p.name for p in folder.iterdir()} == {"start.json"}, "job inputs")
    command = [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(WORKER), folder.name]
    with (folder / "samples.json").open("xb") as output:
        with observe.offline.lifetime_job() as job:
            with observe.offline.guarded_child(job, command, ROOT, folder) as (proc, thread):
                began = now()
                data = comparison._track(job, proc, thread)
                ended = now()
        raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("ascii")
        require(output.write(raw) == len(raw), "sample write")
        output.flush()
        os.fsync(output.fileno())
    return dict(data["summary"], samples_sha256=hashlib.sha256(raw).hexdigest()), [began, ended]


def _hold(stack, folder, name, digest):
    stream = stack.enter_context(h.files._file(folder / name))
    require(suite.sha(stream) == digest, "locked record mismatch")


def _records(folder, expected):
    require({p.name for p in folder.iterdir()} == set(expected)
            and all(suite.digest(folder / p) == v for p, v in expected.items()), "changed records")


def _round(stack, folder, before, index, turn, refs):
    from experiments.exp021 import verify
    start = dict(config=before, index=index, turn=turn, utc=suite.stamp())
    records = {"start.json": suite.publish(folder / "start.json", start)}
    _hold(stack, folder, 'start.json', records['start.json'])
    obs, bounds = _job(folder)
    records["observer.json"] = suite.publish(folder / "observer.json", obs)
    records["samples.json"] = obs["samples_sha256"]
    for name in ("observer.json", "samples.json"):
        _hold(stack, folder, name, records[name])
    require(comparison._within_limit(obs["peak_working_set_bytes"]), "working set")
    roles = measure.verify_resources(folder, obs)
    stack.enter_context(h.files._file(folder / "worker.json"))
    data = suite.load(folder / "worker.json")
    verify.observed(data, records['start.json'], bounds, obs['wall_ns'])
    summary = verify.batch(data, refs, turn, obs["wall_ns"])
    rejected = verify.controls(data, refs, turn, obs["wall_ns"])
    records["worker.json"] = hashlib.sha256(suite.encoded(data)).hexdigest()
    _records(folder, records)
    require(same(config(), before), "config changed")
    return dict(folder=folder.name, turn=turn, bounds=bounds, records=records, observer=obs, roles=roles,
                summary=summary, rejected=rejected), data


def run():
    from experiments.exp021 import verify
    with suite.workspace() as folder, ExitStack() as stack:
        print("series", folder.name, flush=True)
        phase = "config"
        report = dict(task=TASK, synthetic=True, rounds=[])
        try:
            for p in (HERE.parent, HERE):
                stack.enter_context(h.files.pin(p))
            for path in files():
                stack.enter_context(h.files._file(path))
            before, refs = config(), anchors()
            report["start"] = suite.publish(folder / "start.json", dict(config=before, utc=suite.stamp()))
            _hold(stack, folder, 'start.json', report['start'])
            phase = "sources"
            index = report["index"] = _inputs(stack, before, refs)
            report["sources"] = suite.publish(folder / "sources.json", index)
            _hold(stack, folder, "sources.json", report["sources"])
            batches, jobs = [], []
            with opened(index, before, refs):
                for turn in range(3):
                    phase = "round_" + str(turn)
                    job = stack.enter_context(suite.workspace())
                    report["active"] = job.name
                    jobs.append(job)
                    print("round", turn, job.name, flush=True)
                    result, data = _round(stack, job, before, index, turn, refs)
                    report["rounds"].append(result)
                    batches.append(data)
                    del report["active"]
                    print("complete", turn, result["records"]["worker.json"], flush=True)
            phase = "series"
            report["summary"] = verify.series(batches, report["rounds"], refs)
            require(same(config(), before), "series changed")
            for job, record in zip(jobs, report["rounds"], strict=True):
                _records(job, record["records"])
            for source_row in index:
                require({p.name for p in (suite.AREA / source_row["folder"]).iterdir()} == suite.FILES,
                        "source residue")
            _records(folder, {"start.json": report["start"], "sources.json": report["sources"]})
            report.update(passed=True, utc=suite.stamp())
            print("result", suite.publish(folder / "result.json", report), flush=True)
        except Exception as error:
            report.update(phase=phase, error=type(error).__name__, passed=False, utc=suite.stamp())
            suite.publish(folder / "run_failure.json", report)
            raise


if __name__ == "__main__":
    require(len(sys.argv) == 1, "no arguments")
    run()
