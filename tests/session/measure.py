"""TEST-017K k06. One pinned synthetic input, one session and one private job."""
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from experiments.exp015 import run as suite
from experiments.exp015.run import h, require, encoded, timing

BASELINE = ROOT / "docs/06-测试与验收/M1-预览性能集成.json"
PIN = "0d2acf01767f35b1e39f2ee052aba185641ddce594c552f150749e4278d50c11"
CHANGED = {"components/rl_clip/" + name + ".py" for name in ("preview", "writer", "sound")}
CHANGED.add("components/rl_timeline/reader.py")
LIMIT = 2_000_000_000
TIMEOUT = 600_000_000_000


def baseline():
    raw = h.files.read(BASELINE, 1 << 20)
    require(hashlib.sha256(raw).hexdigest() == PIN, "017J integration")
    signed = json.loads(raw, object_pairs_hook=suite.unique)
    suite.validate(signed["calls"], signed["fixture"])
    return signed


def config(signed):
    current = suite.config()
    reference = signed["inputs"]
    for key in ("build", "manifest", "tools", "order", "windows", "python_sha", "source_limit"):
        require(encoded(current[key]) == encoded(reference[key]), "017J setup")
    inputs = current["inputs"]
    for name, expected in reference["inputs"].items():
        if name not in CHANGED:
            require(inputs[name] == expected, "017J dependency")
    for path in (*sorted(HERE.glob("*.py")), BASELINE):
        inputs[path.relative_to(ROOT).as_posix()] = suite.digest(path)
    require(inputs[BASELINE.relative_to(ROOT).as_posix()] == PIN, "baseline changed")
    current["task"] = "017K-k06"
    return current


def verify_plan(plan, expected):
    timings = ("encode_ns", "probe_ns")
    timing([plan[k] for k in timings], 2, 0)
    require(encoded({k: v for k, v in plan.items() if k not in timings}) ==
            encoded({k: v for k, v in expected.items() if k not in timings}), "017J fixture")


def _match(row, ref, fields):
    require(encoded([row[k] for k in fields]) == encoded([ref[k] for k in fields]), "017J mismatch")


def _check_reads(row, ref, limit):
    # The signed run has its own index_ns. Session preparation and window
    # creation already cover indexing here, so there is no extra index call.
    _match(row, ref, ("order", "size", "sha256", "reference"))
    require(len(row["rounds"]) == len(ref["rounds"]), "round count")
    timing([row["reference_ns"]], 1, 0)
    cost = row["reference_ns"]
    for measured, original in zip(row["rounds"], ref["rounds"], strict=True):
        require(measured["rgb"] == original["rgb"] ==
                [row["reference"][str(n)] for n in row["order"]], "frame digest")
        stats = timing(measured["ns"], len(ref["order"]), limit)
        if limit:
            require(encoded(measured["summary"]) == encoded(stats), "read statistics")
        else:
            require("summary" not in measured, "edge statistics")
        cost += sum(measured["ns"])
    return cost


def validate(result, plan, signed, wall_ns=None):
    verify_plan(plan, signed["fixture"])
    ref = signed["calls"]
    _match(result, ref, ("sha256", "residue"))
    require(len(result["clips"]) == 4, "window count")
    opening = result["session_ns"]
    first = result["first_delivery_ns"]
    elapsed = result["elapsed_ns"]
    timing([opening, first, result["session_cleanup_ns"], elapsed], 4, 0)
    accounted = opening + result["session_cleanup_ns"]
    ns = []
    for clip, original in zip(result["clips"], ref["clips"], strict=True):
        _match(clip, original, ("first", "sha256", "bytes", "mapped", "audio"))
        costs = [clip[k] for k in ("ready_ns", "validation_ns", "cleanup_ns")]
        timing(costs, 3, 0)
        ns.append(clip["ready_ns"])
        accounted += sum(costs) + _check_reads(clip["reads"], original["reads"],
                                               150 if clip["first"] == 60 else 0)
    accounted += _check_reads(result["source"], ref["source"], 750)
    accounted += _check_reads(result["edges"], ref["edges"], 0)
    require(first == opening + ns[0] and accounted <= elapsed < TIMEOUT, "timing overlap")
    if wall_ns is not None:
        require(type(wall_ns) is int and elapsed <= wall_ns < TIMEOUT, "worker duration")
    return dict(session_ns=opening, first_delivery_ns=first, first_delivery_ok=first <= LIMIT,
                generation_ns=ns, generation_ok=[value <= LIMIT for value in ns],
                preview=[r["summary"] for r in result["clips"][1]["reads"]["rounds"]],
                source=[r["summary"] for r in result["source"]["rounds"]],
                max_preview_bytes=max(c["bytes"] for c in result["clips"]),
                accounted_ns=accounted, elapsed_ns=elapsed)


def negative_controls(result, plan, signed, wall_ns):
    def swap_identity(row):
        clip = row["clips"][2]
        clip["sha256"] = clip["reads"]["sha256"] = row["sha256"]

    changes = {
        "missing_open": lambda r: r.update(first_delivery_ns=r["clips"][0]["ready_ns"]),
        "invalid_open": lambda r: r.update(session_ns=True),
        "overlap": lambda r: r.update(elapsed_ns=r["first_delivery_ns"]),
        "wrong_identity": swap_identity,
        "boolean_frame": lambda r: r["clips"][0].update(first=False),
        "audio": lambda r: r["clips"][2]["audio"].pop(),
        "repeat": lambda r: r["clips"][3].update(bytes=1),
        "order": lambda r: r["source"]["order"].reverse(),
        "missing_sample": lambda r: r["source"]["rounds"][1]["ns"].pop(),
        "wrong_stat": lambda r: r["source"]["rounds"][0]["summary"].update(p95_ns=0),
        "edge": lambda r: r["edges"]["rounds"][0]["rgb"].reverse(),
        "pixel": lambda r: r["clips"][1]["reads"]["rounds"][1]["rgb"].reverse(),
    }
    for name, change in changes.items():
        damaged = deepcopy(result)
        change(damaged)
        try:
            validate(damaged, plan, signed, wall_ns)
        except ValueError:
            continue
        raise ValueError(name)
    validate(result, plan, signed, wall_ns)
    return list(changes)


def _job(folder):
    from experiments.exp015 import observe

    require(folder.parent == suite.AREA and re.fullmatch(r"tmp[a-z0-9_]{8}", folder.name),
            "worker directory")
    script = HERE / "worker.py"
    command = [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(script), folder.name]
    with ExitStack() as stack:
        stack.enter_context(suite.workspace(folder.name))
        for parent in (HERE.parent, HERE):
            stack.enter_context(h.files.pin(parent))
        require({p.name for p in folder.iterdir()} == suite.FILES, "worker inputs")
        for path in (script, HERE / "measure.py", *(folder / n for n in suite.FILES)):
            stack.enter_context(h.files._file(path))
        with (folder / "samples.json").open("xb") as output:
            with observe.offline.lifetime_job() as job:
                with observe.offline.guarded_child(job, command, ROOT, folder) as (proc, thread):
                    data = observe._track(job, proc, thread, TIMEOUT)
            raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("ascii")
            require(output.write(raw) == len(raw), "sample write")
            output.flush()
            os.fsync(output.fileno())
    return dict(data["summary"], samples_sha256=hashlib.sha256(raw).hexdigest())


def verify_resources(folder, observation):
    suite.verify_observation(observation)
    raw = h.files.read(folder / "samples.json", 64 << 20)
    require(hashlib.sha256(raw).hexdigest() == observation["samples_sha256"], "sample digest")
    data = json.loads(raw, object_pairs_hook=suite.unique)
    stats = data["summary"]
    require(encoded(stats) == encoded({k: v for k, v in observation.items() if k != "samples_sha256"}),
            "resource summary")
    return _resource_roles(stats, data["rows"])


def _resource_roles(stats, rows):
    # Match the pinned Windows observer. Equality alone also accepts True,
    # 1.0 and other values the native integer counters could never produce.
    counters = ("sample_count", "period_ms", "total", "observed", "unseen", "missed",
                "max_gap_ns", "wall_ns", "peak_working_set_bytes", "peak_private_bytes",
                "peak_job_commit_bytes", "cpu_user_100ns", "cpu_kernel_100ns")
    require(all(type(stats[k]) is int and stats[k] >= 0 for k in counters), "job counters")
    require(type(rows) is list and len(rows) == stats["sample_count"] > 0
            and stats["period_ms"] == 20, "samples")
    require(0 < stats["observed"] <= stats["total"] < 2**32
            and stats["total"] - stats["observed"] == stats["unseen"], "job totals")
    user, kernel = stats["cpu_user_100ns"], stats["cpu_kernel_100ns"]
    require(max(user, kernel) < 2**63 and type(stats["cpu_seconds"]) is float
            and stats["cpu_seconds"] == (user + kernel) / 10_000_000 > 0
            and 0 < stats["peak_job_commit_bytes"] < 2**64, "job accounting")
    roles = {}
    missed = gap = previous = 0
    peaks = {"working_set_bytes": 0, "private_bytes": 0}
    for row in rows:
        tick = row["at_ns"]
        require(type(tick) is int and previous <= tick <= stats["wall_ns"], "sample time")
        gap, previous = max(gap, tick - previous), tick
        items = row["members"]
        # snapshot() only returns a complete PID list of at most 128 entries
        # on one of three attempts. Reading an individual member can still fail.
        require(type(items) is list and type(row["active"]) is int
                and len(items) <= row["active"] <= min(stats["total"], 128)
                and type(row["retries"]) is int and 0 <= row["retries"] < 3
                and type(row["missed"]) is int and row["missed"] == row["active"] - len(items),
                "job sample")
        seen = set()
        for item in items:
            key = item["member"]
            require(type(key) is int and 0 < key <= len(roles) + 1 and key not in seen
                    and item["role"] in ("python", "console", "other", "unknown")
                    and roles.setdefault(key, item["role"]) == item["role"], "job member")
            seen.add(key)
        missed += row["missed"]
        for k in peaks:
            require(all(type(item[k]) is int and 0 <= item[k] < 2**64 for item in items), "memory")
            peaks[k] = max(peaks[k], sum(item[k] for item in items))
    require(max(gap, stats["wall_ns"] - previous) == stats["max_gap_ns"] and
            all(0 < v == stats["peak_" + k] for k, v in peaks.items()), "resource peaks")
    require(len(roles) == stats["observed"] and missed == stats["missed"], "job coverage")
    return {role: list(roles.values()).count(role) for role in sorted(set(roles.values()))}


def run():
    from experiments.exp015 import fixture

    with suite.workspace() as folder:
        print(folder.name, flush=True)
        phase = "config"
        try:
            signed = baseline()
            before = config(signed)
            start = dict(config=before, utc=suite.stamp())
            suite.publish(folder / "start.json", start)
            phase = "fixture"
            plan = fixture.create(folder)
            suite.publish(folder / "plan.json", plan)
            verify_plan(plan, signed["fixture"])
            print("input", plan["bytes"], plan["sha256"], flush=True)
            phase = "observation"
            with h.files._file(folder / "input.mp4") as source:
                suite.confirm(source, plan)
                observation = _job(folder)
                suite.publish(folder / "observer.json", observation)
                roles = verify_resources(folder, observation)
                suite.confirm(source, plan)
            phase = "verification"
            result = suite.load(folder / "worker.json")
            wall = observation["wall_ns"]
            report = validate(result, plan, signed, wall)
            report["rejected"] = negative_controls(result, plan, signed, wall)
            require(encoded(suite.load(folder / "plan.json")) == encoded(plan)
                    and encoded(suite.load(folder / "start.json")) == encoded(start)
                    and before == config(signed), "input changed")
            expected = suite.FILES | {"worker.json", "observer.json", "samples.json"}
            require({p.name for p in folder.iterdir()} == expected, "residue")
            records = {name: suite.digest(folder / name) for name in expected}
            require(records["input.mp4"] == suite.SYNTHETIC and
                    records["samples.json"] == observation["samples_sha256"], "records")
            report.update(records=records, utc=suite.stamp(), stable=True, baseline=PIN,
                          observer=observation, roles=roles,
                          sample_under_1536_mib=observation["peak_working_set_bytes"] <= 1536 << 20)
            digest = suite.publish(folder / "result.json", report)
            for key in ("session_ns", "first_delivery_ns", "generation_ns"):
                print(key, report[key])
            for key in ("preview", "source"):
                print(key, [r["p95_ns"] for r in report[key]])
            print("result", digest)
        except Exception as exc:
            suite.publish(folder / "run_failure.json",
                          dict(phase=phase, error=type(exc).__name__, utc=suite.stamp()))
            raise


def _resource_controls():
    """In-memory counter checks only. Include a missed reading and an unseen job member."""
    stats = dict(total=2, observed=1, unseen=1, missed=1, period_ms=20, sample_count=1,
                 wall_ns=20_000_000, max_gap_ns=19_000_000, peak_working_set_bytes=8192,
                 peak_private_bytes=4096, peak_job_commit_bytes=8192,
                 cpu_kernel_100ns=0, cpu_user_100ns=100_000, cpu_seconds=0.01)
    item = dict(member=1, role="unknown", working_set_bytes=8192, private_bytes=4096)
    rows = [dict(at_ns=1_000_000, members=[item], active=2, missed=1, retries=2)]
    changes = (
        (dict(missed=2), dict(active=3, missed=2), {}),
        (dict(cpu_kernel_100ns=-1, cpu_user_100ns=100_001), {}, {}),
        (dict(cpu_kernel_100ns=100_001, cpu_user_100ns=-1), {}, {}),
        ({}, {}, dict(role="invalid")),
        (dict(missed=1.0), dict(missed=1.0), {}),
        ({}, dict(retries=-1), {}),
        ({}, dict(retries=3), {}),
        (dict(peak_job_commit_bytes=True), {}, {}),
        (dict(total=2.0), {}, {}),
        (dict(observed=True), {}, {}),
        (dict(sample_count=True), {}, {}),
        (dict(unseen=False), {}, {}),
        ({}, dict(active=2.0), {}),
        ({}, {}, dict(member=True)),
        (dict(total=129, unseen=128, missed=128), dict(active=129, missed=128), {}),
    )
    for summary, row, member in changes:
        altered = deepcopy(rows)
        altered[0].update(row)
        altered[0]["members"][0].update(member)
        try:
            _resource_roles(stats | summary, altered)
        except ValueError:
            continue
        raise ValueError("inconsistent sample accepted")
    require(_resource_roles(stats, rows) == {"unknown": 1}, "valid partial coverage")
    return len(changes)


def self_check():
    """Statistics only. Reuse signed 017J values in memory, publish no session evidence."""
    signed = baseline()
    result = deepcopy(signed["calls"])
    plan = signed["fixture"]
    result.update(session_ns=1, session_cleanup_ns=1, elapsed_ns=TIMEOUT - 2)
    wall = TIMEOUT - 1
    for delta in (-1, 0, 1):
        result["clips"][0]["ready_ns"] = LIMIT + delta
        result["first_delivery_ns"] = LIMIT + delta + 1
        summary = validate(result, plan, signed, wall)
        require(summary["generation_ok"][0] == (delta <= 0)
                and summary["first_delivery_ok"] == (delta < 0), "generation threshold")
        for limit in (150, 750):
            values = [1] * 28 + [limit * suite.NS + delta, 2 * limit * suite.NS]
            require(timing(values, 30, limit)["within_p95"] == (delta <= 0), "P95 threshold")
    print("statistics only", len(negative_controls(result, plan, signed, wall)), "controls rejected")
    print("resource counters", _resource_controls(), "controls rejected")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-check"]:
        self_check()
    else:
        require(len(sys.argv) == 1, "arguments")
        run()
