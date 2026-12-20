"""EXP-026. Versioned comparison of two frame domains and paired controls."""
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import re
import signal
import sys
import tempfile
from threading import Event
from time import perf_counter_ns

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import receipts as wire
import pairs
import references as refs
from receipts import LENGTHS, NAMES, a, b, canonical, digest, e, files, media, model, p, require, s, t


BASE = t.LAB/"exp026"
PROGRAMS = {"block_worker.py": HERE/"rgb26.py", "protocol.py": e.HERE/"block_worker.py",
            "photometry.py": HERE/"photometry.py", "detector.py": t.HERE/"detector.py"}


def directory(name):
    require(type(name) is str and re.fullmatch(r"tmp[a-z0-9_]{8}", name), "batch directory")
    return BASE / name


SINGLE = {"ffmpeg.exe": 1, "ffprobe.exe": 5, "detector": 1}
COUNTS = {k: v*len(NAMES) for k, v in SINGLE.items()}


def config():
    return dict(protocol="exp026-v1", synthetic=True, baselines=refs.PINS, detector=model.CONFIG,
                inputs={f.name: a.lab.win.digest(f) for f in HERE.glob("*.py")},
                lengths=LENGTHS, worker="RGB3", time_base=[1, 60000],
                programs={name: a.lab.win.digest(f) for name, f in PROGRAMS.items()},
                development=pairs.CENSUS, holdout=pairs.HOLDOUT, hidden_policy="unobservable", cpu_only=True)


def check_counts(counts):
    require(canonical(dict(counts)) == canonical(COUNTS), "stage launches")


def check_stats(stats):
    check_counts(stats["launches"])
    require(all(type(stats[k]) is int and stats[k] > 0 for k in
                ("active", "members", "peak_job_commit_bytes", "wall_ns", "cpu_100ns", "logical_cpus"))
            and stats["active"] == 1 and type(stats["other_members"]) is int
            and stats["members"]-1-sum(COUNTS.values()) == stats["other_members"] >= 0
            and stats["sessions"].keys() == stats["per_source"].keys() == set(NAMES), "job accounting")
    elapsed = 0
    for name, timing in stats["sessions"].items():
        require(canonical(stats["per_source"][name]) == canonical(SINGLE), "per-clip tools")
        require(timing.keys() == {"setup_ns", "stream_ns", "read_ns", "hash_ns",
                                  "display_ns", "compare_ns", "verify_ns"}
                and all(type(v) is int and v >= 0 for v in timing.values())
                and timing["read_ns"]+timing["hash_ns"]+timing["display_ns"] <= timing["stream_ns"]
                and all(0 < timing[k] <= timing["stream_ns"] for k in ("compare_ns", "read_ns", "hash_ns")),
                "session timing")
        elapsed += timing["setup_ns"]+timing["stream_ns"]+timing["verify_ns"]
    require(elapsed <= stats["wall_ns"], "elapsed time")


def stage(name, length):
    wire.chunks(41, length)
    target = directory(name)
    folder = target/"worker"
    cancel = p.watch.stopped
    with t.a.lab_job() as job, ExitStack() as stack:
        started = perf_counter_ns()
        t.pin_dir(stack, folder)
        media._stop(cancel)
        books, frozen = refs.inputs(stack)
        plan = config()
        pin = digest(canonical(plan))
        t.read_fixed(stack, target/"plan.json", pin)
        for filename, sha in plan["programs"].items():
            t.read_fixed(stack, folder/filename, sha)
        counts, rows, timings, runs = Counter(), {}, {}, {}
        e.audit(folder, counts)
        media._BIN = t.a.APP/"core/media"
        with t.locked(cancel) as tools:
            for key in NAMES:
                before = counts.copy()
                rows[key], timings[key] = wire.session(books, key, length, folder, tools, cancel)
                runs[key] = dict(counts-before)
                require(runs[key] == SINGLE, "session launches")
        refs.check(books)
        require(canonical(config()) == canonical(plan), "stage version changed")
        stats = b.usage(job, started, counts)
        stats.update(sessions=timings, per_source=runs)
        check_stats(stats)
        media._stop(cancel)
        raw = canonical(dict(plan=pin, length=length, clips=rows))
    sys.stdout.buffer.write(canonical(stats)+raw)


def unpack(raw, pin, length):
    wire.chunks(41, length)
    batch = json.loads(raw)
    require(type(batch) is dict and type(batch.get("clips")) is dict and batch["clips"].keys() == set(NAMES)
            and raw == canonical(dict(plan=pin, length=length, clips=batch["clips"])), "raw report")
    return batch["clips"]


def launch(stack, target, length, pin, cancel):
    command = [sys.executable, *t.FLAGS, str(HERE/"scan.py"), target.name, str(length)]
    process = p.watch.controlled(command, s.ROOT, cancel)
    media._stop(cancel)
    require(process.returncode == 0, "failed detection stage")
    header, raw = process.stdout.split(b"\n", 1)
    stats = json.loads(header)
    require(type(stats) is dict and header+b"\n" == canonical(stats)
            and "launches" in stats, "metrics header")
    check_stats(stats)
    unpack(raw, pin, length)
    stamp = b.write(stack, target/f"block-{length}.json", raw)
    stats["raw_bytes"] = len(raw)
    print("block", length, stamp, flush=True)
    return stamp, stats


def reopen(stack, target, pin, stamps, seal):
    require(stamps.keys() == set(map(str, LENGTHS)) and len(set(stamps.values())) == len(LENGTHS)
            and all(type(h) is str and re.fullmatch("[0-9a-f]{64}", h) for h in stamps.values()),
            "incomplete seal")
    doc = canonical(dict(plan=pin, raw=stamps))
    require(digest(doc) == seal and t.read_fixed(stack, target/"seal.json", seal) == doc, "broken seal")
    clips = {}
    for length in LENGTHS:
        sha = stamps[str(length)]
        raw = t.read_fixed(stack, target/f"block-{length}.json", sha)
        require(digest(raw) == sha, "substituted raw report")
        clips[length] = unpack(raw, pin, length)
    return clips


def assess(stack, books, frozen, target, pin, stamps, seal, control, cancel):
    rows = reopen(stack, target, pin, stamps, seal)
    reports = pairs.unblind(stack, target, control)
    reference = None
    for length in LENGTHS:
        media._stop(cancel)
        packets = {k: wire.replay(wire.profile(books, k), rows[length][k], length) for k in NAMES}
        require(reference is None or canonical(reference) == canonical(packets), "block-dependent observations")
        reference = packets
    scores = refs.assess(stack, books, reference, frozen, cancel)
    return dict(seal=seal, control=control, pairs=reports, **scores)


def produce(stack, cancel):
    media._stop(cancel)
    books, frozen = refs.inputs(stack)
    BASE.mkdir(exist_ok=True)
    t.pin_dir(stack, BASE)
    target = Path(tempfile.mkdtemp(dir=BASE))
    require(target == directory(target.name), "target")
    stack.enter_context(files.pin(target))
    print(target.name, flush=True)
    folder = target/"worker"
    folder.mkdir()
    stack.enter_context(files.pin(folder))
    plan = config()
    pin = b.write(stack, target/"plan.json", canonical(plan))
    print("plan", pin, flush=True)
    for filename, path in PROGRAMS.items():
        b.write(stack, folder/filename, t.read_fixed(stack, path, plan["programs"][filename]))
    control, resources = pairs.trial(stack, target, cancel)
    print("pairs", control["truth"], control["output"], flush=True)
    stamps, metrics = {}, {}
    for length in LENGTHS:
        media._stop(cancel)
        stamps[str(length)], metrics[str(length)] = launch(stack, target, length, pin, cancel)
    media._stop(cancel)
    seal = b.write(stack, target/"seal.json", canonical(dict(plan=pin, raw=stamps)))
    then = perf_counter_ns()
    verified = assess(stack, books, frozen, target, pin, stamps, seal, control, cancel)
    stats = dict(pairs=resources, stages=metrics, verification_ns=perf_counter_ns()-then)
    measurement = b.write(stack, target/"metrics.json", canonical(stats))
    expected = {"worker", "controls.json", "pairs.jsonl", "plan.json", "seal.json",
                "metrics.json", *(f"block-{n}.json" for n in LENGTHS)}
    require({x.name for x in target.iterdir()} == expected
            and {x.name for x in folder.iterdir()} == set(PROGRAMS), "unexpected files")
    refs.check(books)
    require(digest(canonical(config())) == pin, "experiment changed")
    media._stop(cancel)
    return b.write(stack, target/"verified.json", canonical(verified)), measurement


def main():
    require(__debug__ and sys.flags.isolated and sys.dont_write_bytecode and Path.cwd() == s.ROOT,
            "experiment environment")
    if len(sys.argv) == 3:
        require(sys.argv[2] in tuple(map(str, LENGTHS)), "experiment length")
        stage(sys.argv[1], int(sys.argv[2]))
        return
    require(len(sys.argv) == 1, "arguments")
    stop = Event()
    before = signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        with ExitStack() as stack:
            stamp, metrics = produce(stack, stop.is_set)
        media._stop(stop.is_set)
        print("verified", stamp, metrics, flush=True)
    finally:
        signal.signal(signal.SIGINT, before)


if __name__ == "__main__":
    main()
