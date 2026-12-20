"""EXP-023B. One new, private three-mode experiment per invocation."""
from collections import Counter
from contextlib import ExitStack
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import trial as t
from trial import a, canonical, digest, files, media, require, sampling
from guard import blocked
import scoring


WORKER = ("worker.py", "detector.py")


def directory(name):
    require(type(name) is str and re.fullmatch(r"tmp[a-z0-9_]{8}", name), "batch directory")
    return t.BASE / name


def config():
    sources = [*HERE.glob("*.py"), *(t.ROOT / "components/rl_camera").glob("*.py")]
    return dict(protocol="exp023b-v1", synthetic=True, upstream=t.PIN, success=t.LOG,
                sources={p.relative_to(t.ROOT).as_posix(): a.win.digest(p) for p in sorted(sources)},
                detector=t.detector.CONFIG, modes=list(sampling.MODES), step=3, halo=3,
                confidence="uncalibrated", cpu_only=True, comparison="RGB2")


def write(stack, path, content):
    """Create once. Hold the independently reopened file through publication."""
    with t.capture.ingest._private(path, True) as sink:
        t.capture.ingest._write(sink, content)
        os.fsync(sink.fileno())
    sha = digest(content)
    require(t.read_fixed(stack, path, sha) == content, "written evidence")
    return sha


def command_audit(folder, counts):
    def hook(event, args):
        if event != "subprocess.Popen":
            return
        explicit, command, cwd, _ = args
        if (command == subprocess.list2cmdline(t.WORK) and Path(cwd) == folder
                and (explicit is None or Path(explicit) == Path(sys.executable))):
            counts["detector"] += 1
            return
        for name in media._SHA:
            exe = a.APP / "core/media" / name
            if (command.startswith(subprocess.list2cmdline([exe]) + " ") and Path(cwd) == exe.parent
                    and (explicit is None or Path(explicit) == exe)):
                counts[name] += 1
                return
        raise ValueError("unexpected subprocess")
    sys.addaudithook(hook)


def census(counts, rows):
    expected = {"ffprobe.exe": 5 * len(rows),
                "ffmpeg.exe": sum(len(row["frames"]) for row in rows.values()),
                "detector": len(rows)}
    require(canonical(dict(counts)) == canonical(expected), "tool launches")


def usage(job, start, counts):
    totals, limits = a.jobs.Accounting(), a.jobs.JobLimits()
    for kind, data in ((1, totals), (a.jobs.JOB_EXTENDED_LIMIT, limits)):
        require(a.win.query(job, kind, ctypes.byref(data), ctypes.sizeof(data), None), "job accounting")
    require(totals.active == 1 and totals.total >= 1+sum(counts.values())
            and limits.memory[3] > 0, "unfinished child")
    return dict(wall_ns=time.perf_counter_ns()-start, cpu_100ns=sum(totals.times[:2]),
                peak_job_commit_bytes=limits.memory[3], members=totals.total, active=totals.active,
                other_members=totals.total-1-sum(counts.values()), launches=dict(counts),
                logical_cpus=os.cpu_count(), cpu=os.environ.get("PROCESSOR_IDENTIFIER", "unknown"))


def run_mode(name, mode):
    """Runs in a separate process and Job Object, without the other modes' state."""
    target = directory(name)
    folder = target / "worker"
    require(mode in sampling.MODES, "unknown mode")
    with a.lab_job() as job, ExitStack() as stack:
        start = time.perf_counter_ns()
        t.pin_dir(stack, folder)
        plan = config()
        sha = digest(canonical(plan))
        t.read_fixed(stack, target / "plan.json", sha)
        for item in WORKER:
            t.read_fixed(stack, folder / item, plan["sources"]["experiments/exp023b/" + item])
        book = t.inputs(stack)
        counts = Counter()
        command_audit(folder, counts)
        rows = t.scan(book, mode, folder, lambda: False)
        census(counts, rows)
        t.check_pin(book["pin"])
        require(digest(canonical(config())) == sha, "configuration changed")
        stats = usage(job, start, counts)
        raw = dict(mode=mode, plan=sha, clips=rows)
    sys.stdout.buffer.write(canonical(stats) + canonical(raw))


def unpack(data, plan, mode):
    raw = json.loads(data)
    require(type(raw) is dict and type(raw.get("clips")) is dict and mode in sampling.MODES
            and data == canonical(dict(plan=plan, mode=mode, clips=raw["clips"])), "raw envelope")
    return raw["clips"]


def execute(stack, target, mode, sha):
    runner = [sys.executable, *t.FLAGS, str(HERE / "run.py"), target.name, mode]
    # Bounded packet size and media-tool timeouts. Ctrl+C remains available.
    child = subprocess.run(runner, cwd=t.ROOT, stdout=subprocess.PIPE)
    require(child.returncode == 0, "mode failed")
    timing, payload = child.stdout.split(b"\n", 1)
    stats = json.loads(timing)
    require(timing+b"\n" == canonical(stats), "metrics")
    rows = unpack(payload, sha, mode)
    census(stats["launches"], rows)
    raw_sha = write(stack, target / (mode+".json"), payload)
    stats["raw_bytes"] = len(payload)
    print(mode, raw_sha, stats["launches"]["ffmpeg.exe"], flush=True)
    return raw_sha, stats


def evaluate(book, mode, rows):
    normalized = t.normalize(book, mode, rows)
    permits = {k: blocked(t.timeline(book, k), result, int(rows[k]["source"]["rotation"]))
               for k, result in normalized.items()}
    metrics = scoring.score(book["samples"], normalized)
    for k, values in permits.items():
        require(metrics["samples"][k]["visited_ticks"] == values["scanned_ticks"], "scan mismatch")
    return dict(normalized=normalized, permits=permits, metrics=metrics)


def produce(stack, cancel):
    media._stop(cancel)
    book = t.inputs(stack)
    t.BASE.mkdir(exist_ok=True)
    t.pin_dir(stack, t.BASE)
    target = Path(tempfile.mkdtemp(dir=t.BASE))
    require(directory(target.name) == target, "temporary directory")
    print(target.name, flush=True)
    stack.enter_context(files.pin(target))
    folder = target / "worker"
    folder.mkdir()
    stack.enter_context(files.pin(folder))
    plan = config()
    sha = write(stack, target / "plan.json", canonical(plan))
    for item in WORKER:
        copy = t.read_fixed(stack, HERE / item, plan["sources"]["experiments/exp023b/" + item])
        write(stack, folder / item, copy)
    hashes, timings = {}, {}
    for mode in sampling.MODES:
        media._stop(cancel)
        hashes[mode], timings[mode] = execute(stack, target, mode, sha)

    # No scoring until the complete raw set has been frozen and reopened.
    media._stop(cancel)
    seal = write(stack, target / "seal.json", canonical(dict(plan=sha, raw=hashes)))
    write(stack, target / "metrics.json", canonical(timings))
    scores = {}
    for mode in sampling.MODES:
        data = t.read_fixed(stack, target / (mode+".json"), hashes[mode])
        media._stop(cancel)
        scores[mode] = evaluate(book, mode, unpack(data, sha, mode))
    require(set(p.name for p in target.iterdir()) == {"plan.json", "seal.json", "metrics.json",
            "worker", *(m+".json" for m in sampling.MODES)}
            and {p.name for p in folder.iterdir()} == set(WORKER), "batch layout")
    require(digest(canonical(config())) == sha, "input drift")
    t.check_pin(book["pin"])
    require(all(t.capture.file_digest(src) == book["pin"]["assets"][k]["sha256"]
                for k, src in book["sources"].items()), "source drift")
    media._stop(cancel)
    return write(stack, target / "scored.json", canonical(dict(seal=seal, results=scores)))


def main():
    require(__debug__ and sys.flags.isolated and sys.dont_write_bytecode and Path.cwd() == t.ROOT,
            "experiment environment")
    if len(sys.argv) == 3:
        run_mode(*sys.argv[1:])
        return
    require(len(sys.argv) == 1, "arguments")
    with ExitStack() as stack:
        outcome = produce(stack, lambda: False)
    print("scored", outcome, flush=True)


if __name__ == "__main__":
    main()
