"""EXP-015. One local synthetic source, one measured worker, no path arguments."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp012 import run as h
from bundle_check import unique
from test_m0 import sources

AREA = ROOT / ".local/exp015"
BUILD = "3899847a1add"
MANIFEST = "247cd7de11a5004fb7043009f14df342c8d1515cbf9704e36ed3d50595d4fde7"
SYNTHETIC = "398eb165ed83f5869610bef9993b941390cf9886b7cc1efc103c7737b5e5a2fb"
ORDER = (89, 82, 86, 60, 25, 47, 51, 8, 29, 108, 102, 95, 64, 69, 115,
         59, 119, 17, 73, 4, 55, 12, 0, 43, 78, 39, 35, 90, 30, 21)
WINDOWS = (0, 60, 120, 0)
NS = 1_000_000
FILES = {"start.json", "input.mp4", "plan.json"}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha(stream):
    stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(path):
    with h.files._file(path) as stream:
        return sha(stream)


def encoded(record):
    return (json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       indent=2) + "\n").encode("utf-8")


def publish(path, record):
    payload = encoded(record)
    pending = path.with_suffix(".pending")
    with pending.open("xb") as output:
        require(output.write(payload) == len(payload), "short write")
        output.flush()
        os.fsync(output.fileno())
    pending.rename(path)  # Windows refuses an existing destination.
    return hashlib.sha256(payload).hexdigest()


def load(path):
    return json.loads(h.files.read(path, 1 << 20), object_pairs_hook=unique)


def config():
    require(__debug__ and ROOT == Path.cwd() and sys.platform == "win32"
            and sys.version_info[:3] == (3, 12, 14) and sys.maxsize > 2**32
            and sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode, "runtime")
    package = h.fixture.checked_bundle(h.fixture.current())
    manifest = package / "bundle.json"
    require(package.name == BUILD and digest(manifest) == MANIFEST
            and load(manifest)["sources"] == sources() and h.media._SHA == h.fixture.PINS, "package")
    h.media._BIN = package / "core/media"
    names = ["tools/bundle_check.py", "tools/test_m0.py", "tools/observe_offline.py",
             "tools/measure_startup.py", "experiments/exp012/run.py"]
    for sub in ("components", "tests/timeline", "experiments/exp015"):
        names.extend(p.relative_to(ROOT).as_posix() for p in sorted((ROOT / sub).rglob("*.py")))
    inputs = sources() | {item: digest(ROOT / item) for item in names}
    return dict(build=BUILD, manifest=MANIFEST, tools=h.media._SHA.copy(), inputs=inputs,
                source_limit=128 << 20, python=sys.version.split()[0], python_sha=digest(Path(sys.executable)),
                windows_build=sys.getwindowsversion().build, logical_cpus=os.cpu_count(),
                order=list(ORDER), windows=list(WINDOWS))


@contextmanager
def workspace(name=None):
    h.files.require_local(AREA)
    with ExitStack() as stack:
        for parent in (*reversed(AREA.parents), AREA):
            if parent == Path(AREA.anchor):
                continue
            if parent == AREA and name is None:
                parent.mkdir(exist_ok=True)
            stack.enter_context(h.files.pin(parent))
        if name is None:
            name = Path(tempfile.mkdtemp(dir=AREA)).name
        require(re.fullmatch(r"tmp[a-z0-9_]{8}", name), "run name")
        folder = AREA / name
        stack.enter_context(h.files.pin(folder))
        yield folder


def confirm(stream, plan):
    size = os.fstat(stream.fileno()).st_size
    require(type(plan["bytes"]) is int and size == plan["bytes"] and 0 < size <= 128 << 20,
            "source size")
    require(plan["sha256"] == SYNTHETIC and sha(stream) == SYNTHETIC, "source digest")
    stream.seek(0)


def timing(times, expected, limit_ms):
    require(type(times) is list and len(times) == expected > 0 and
            all(type(n) is int and 0 < n <= 600_000_000_000 for n in times), "samples")
    seq = sorted(times)
    middle = (seq[(expected - 1) // 2] + seq[expected // 2]) / 2
    p95 = seq[(95 * expected - 1) // 100]
    return dict(count=expected, first_ns=times[0], median_ns=middle, p95_ns=p95,
                max_ns=seq[-1], limit_ns=limit_ms * NS, within_p95=p95 <= limit_ms * NS)


def check_sha(text):
    require(type(text) is str and re.fullmatch("[0-9a-f]{64}", text), "hash")


def validate_reads(row, order, size, limit):
    require(encoded(row["size"]) == encoded(list(size)) and row["order"] == list(order)
            and all(type(k) is int for k in row["order"]), "sequence")
    require(len(row["rounds"]) == (2 if limit else 1), "rounds")
    require(set(row["reference"]) == set(str(k) for k in order), "reference coverage")
    expected = [row["reference"][str(k)] for k in order]
    require(len(set(expected)) == len(order), "repeated reference")
    for value in expected:
        check_sha(value)
    for item in row["rounds"]:
        require(item["rgb"] == expected, "image mismatch")
        if limit:
            require(encoded(item["summary"]) == encoded(timing(item["ns"], 30, limit)), "statistics")
        else:
            timing(item["ns"], len(order), 0)
    timing([row["index_ns"], row["reference_ns"]], 2, 0)


def validate(result, plan):
    require(result["sha256"] == plan["sha256"] == SYNTHETIC, "fixture")
    check_sha(result["sha256"])
    clips = result["clips"]
    require(len(clips) == 4, "windows")
    for first, clip in zip(WINDOWS, clips, strict=True):
        require(type(clip["first"]) is int and clip["first"] == first
                and type(clip["mapped"]) is int and clip["mapped"] == 120
                and encoded(clip["audio"]) == encoded([first * 8008 // 10, 96096])
                and type(clip["bytes"]) is int and 0 < clip["bytes"] <= 64 << 20, "window")
        check_sha(clip["sha256"])
        require(clip["reads"]["sha256"] == clip["sha256"] != result["sha256"], "preview")
        validate_reads(clip["reads"], ORDER if first == 60 else (0, 119),
                       (1280, 720), 150 if first == 60 else None)
        timing([clip["cleanup_ns"], clip["validation_ns"]], 2, 0)
    require(len({c["sha256"] for c in clips}) == 3 and clips[0]["sha256"] == clips[3]["sha256"]
            and clips[0]["bytes"] == clips[3]["bytes"]
            and clips[0]["reads"]["reference"] == clips[3]["reads"]["reference"], "repeat")
    source = result["source"]
    require(source["sha256"] == result["sha256"], "original")
    validate_reads(source, [60 + k for k in ORDER], (3840, 2160), 750)
    validate_reads(result["edges"], (0, 119, 120, 239), (3840, 2160), None)
    require(result["edges"]["sha256"] == result["sha256"], "edge source")
    for k in ("119", "120"):
        require(source["reference"][k] == result["edges"]["reference"][k], "overlap")
    trace = result["trace"]
    require(trace["sha256"] == clips[1]["sha256"], "diagnostic window")
    events = trace["events"]
    checks = trace["tool_checks_ns"]
    require(len(checks) == 12 and len(events) == 17 and
            [e["step"] for e in events] == [
                "source_digest", "source_probe", "source_frames", "source_probe",
                "source_probe", "source_frames", "encode", "preview_digest",
                "preview_digest", "preview_probe", "preview_frames", "preview_probe",
                "preview_probe", "preview_frames", "preview_pcm", "source_digest", "preview_digest"],
            "diagnostics")
    timing(checks, 12, 0)
    timing([e["ns"] for e in events] + [trace["ready_ns"]], 18, 0)
    exclusive = sum(e["ns"] for e in events)
    for stage, opening in zip((e for e in events if not e["step"].endswith("_digest")),
                              checks, strict=True):
        if stage["step"] == "encode":
            # The writer opens its tool before calling the timed encoder.
            exclusive += opening
        else:
            require(opening <= stage["ns"], "nested tool duration")
    require(exclusive <= trace["ready_ns"], "trace timing")
    require(result["negative"] == ["fingerprint", "time_base", "out_of_range"], "negative cases")
    require(type(result["residue"]) is int and result["residue"] == 0, "scratch")
    ns = [clip["ready_ns"] for clip in clips]
    timing(ns, 4, 0)
    return dict(generation_ns=ns, generation_ok=[n <= 2000 * NS for n in ns],
                preview=[r["summary"] for r in clips[1]["reads"]["rounds"]],
                source=[r["summary"] for r in source["rounds"]],
                max_preview_bytes=max(c["bytes"] for c in clips))


def negative_controls(result, plan):
    """Exercise reporting on the measured series, outside every timing boundary."""
    def wrong_source(row):
        clip = row["clips"][2]
        clip["sha256"] = clip["reads"]["sha256"] = row["sha256"]

    def wrong_cost(row):
        trace = row["trace"]
        trace["tool_checks_ns"][0] = trace["events"][1]["ns"] + 1

    def encoding_overlap(row):
        trace = row["trace"]
        trace["ready_ns"] = sum(e["ns"] for e in trace["events"]) + trace["tool_checks_ns"][5] - 1

    changes = {
        "source_as_preview": wrong_source,
        "different_size": lambda r: r["clips"][3].update(bytes=r["clips"][0]["bytes"] + 1),
        "boolean_ordinal": lambda r: r["clips"][0].update(first=False),
        "nested_cost": wrong_cost,
        "encoder_cost": encoding_overlap,
        "wrong_pixel": lambda r: r["source"]["rounds"][0]["rgb"].reverse(),
        "lost_sample": lambda r: r["source"]["rounds"][1]["ns"].pop(),
        "wrong_stat": lambda r: r["source"]["rounds"][1]["summary"].update(median_ns=0),
    }
    baseline = validate(result, plan)
    for name, mutate in changes.items():
        altered = deepcopy(result)
        mutate(altered)
        try:
            validate(altered, plan)
        except ValueError:
            require(validate(result, plan) == baseline, "invalid control")
        else:
            raise ValueError(name)
    return list(changes)


def verify_observation(observation):
    require(observation["ok"] is True and type(observation["exit"]) is int
            and observation["exit"] == 0 and observation["timed_out"] is False
            and observation["forced"] is False and type(observation["remaining"]) is int
            and observation["remaining"] == 0 and type(observation["wall_ns"]) is int
            and 0 < observation["wall_ns"] < 600_000_000_000, "worker")


def run():
    from experiments.exp015 import fixture, observe
    require(len(sys.argv) == 1, "arguments")
    with workspace() as folder:
        print(folder.name, flush=True)
        phase = "config"
        try:
            before = config()
            publish(folder / "start.json", dict(config=before, utc=stamp()))
            phase = "fixture"
            plan = fixture.create(folder)
            publish(folder / "plan.json", plan)
            require({p.name for p in folder.iterdir()} == FILES, "extra file")
            print("input", plan["bytes"], plan["sha256"], flush=True)
            phase = "observation"
            with h.files._file(folder / "input.mp4") as stream:
                confirm(stream, plan)
                observation = observe.measure(folder)
                publish(folder / "observer.json", observation)
                verify_observation(observation)
                require(digest(folder / "samples.json") == observation["samples_sha256"], "samples")
                confirm(stream, plan)
            phase = "verification"
            result = load(folder / "worker.json")
            report = validate(result, plan)
            report["rejected"] = negative_controls(result, plan)
            require(load(folder / "plan.json") == plan and before == config()
                    and load(folder / "start.json")["config"] == before, "input changed")
            expected = FILES | {"worker.json", "observer.json", "samples.json"}
            require({p.name for p in folder.iterdir()} == expected, "residue")
            records = {name: digest(folder / name) for name in expected}
            report.update(records=records, utc=stamp(), stable=True,
                          sample_under_1536_mib=observation["peak_working_set_bytes"] <= 1536 << 20)
            checksum = publish(folder / "result.json", report)
            print("generation_ns", report["generation_ns"])
            for key in ("preview", "source"):
                print(key, [r["p95_ns"] for r in report[key]])
            print("result", checksum)
        except Exception as exc:
            publish(folder / "run_failure.json", dict(phase=phase, error=type(exc).__name__, utc=stamp()))
            raise


if __name__ == "__main__":
    run()
