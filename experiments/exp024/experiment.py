"""Run three independent stream sizes on pinned synthetic inputs, then unblind."""
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import re
import signal
from threading import Event
import subprocess
import sys
import tempfile
from time import perf_counter_ns

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pipeline as p
from pipeline import b, canonical, digest, files, flow, media, require, t


BASE = t.LAB / "exp024"
STAGES = ("block_worker.py", "detector.py")


def config():
    return dict(protocol="exp024a-v1", synthetic=True, predecessor=p.PIN, log=p.LOG,
                lengths=p.LENGTHS, capture=flow.arguments(media._INPUT), detector=t.detector.CONFIG,
                idle_seconds=120, maximum_seconds=21600, worker="RGB3",
                inputs={f.name: t.a.win.digest(f) for f in sorted(HERE.glob("*.py"))})


def check_counts(counts):
    require(canonical(dict(counts)) == canonical({"ffmpeg.exe": 15, "ffprobe.exe": 75, "detector": 15}),
            "unexpected process counts")


def audit(folder, counts):
    def hook(event, args):
        if event != "subprocess.Popen":
            return
        explicit, line, cwd, _ = args
        if (line == subprocess.list2cmdline(p.WORK) and Path(cwd) == folder
                and (explicit is None or Path(explicit) == Path(sys.executable))):
            counts["detector"] += 1
            return
        for name in media._SHA:
            exe = t.a.APP / "core/media" / name
            if (Path(cwd) == exe.parent and (explicit is None or Path(explicit) == exe)
                    and line.startswith(subprocess.list2cmdline([exe])+" ")):
                if name == "ffmpeg.exe":
                    require(line == subprocess.list2cmdline([exe, *flow.arguments(media._INPUT)]),
                            "decoder options")
                counts[name] += 1
                return
        raise ValueError("unexpected launch")
    sys.addaudithook(hook)


def check_blocks(length, axis, row, visible):
    packet = p.join(length, row["blocks"], visible)
    w, h = (180, 320) if axis["rotation"] == "90" else (320, 180)
    cfg = digest(canonical(t.detector.CONFIG))
    chain = hashlib.sha256(canonical(["RGB3", w, h, cfg]))
    total, received = 0, 12
    for n, message in enumerate([*row["blocks"], row["final"]], 1):
        end = n > len(row["blocks"])
        results = [] if end else message["results"]
        hashes = [] if end else message["hashes"]
        entries = iter(results)
        for sha in hashes:
            chain.update(canonical([sha, next(entries) if total else None]))
            total += 1
        peak = min(total, 2)
        expected = dict(version="RGB3", width=w, height=h, config=cfg, hashes=hashes, results=results,
                        total=total, block=n-int(end), comparisons=total-1, end=end, evidence=chain.hexdigest(),
                        peak_frames=peak, peak_bytes=peak*flow.BYTES)
        require(canonical(message) == canonical(expected), "receipt changed")
        received += len(canonical(message))
    sent = 25*len(row["blocks"]) + flow.BYTES*total + 57
    require(canonical([row["sent"], row["received"], row["parent_peak"]]) ==
            canonical([sent, received, 1+int(axis["rotation"] == "90")]), "byte or frame census")
    return packet


def review(book, length, rows):
    """Bind time, presentation, adjacent comparisons and the calibration checks."""
    normalized, permits, packets, evidence = {}, {}, {}, {}
    for name, row in rows.items():
        require(type(row) is dict and row.keys() == {"source", "frames", "blocks", "final",
                "sent", "received", "parent_peak"}, "clip envelope")
        axis, ledger = row["source"], row["frames"]
        p.verify_frames(book, name, axis, ledger)
        packet = check_blocks(length, axis, row, [entry[3] for entry in ledger])
        packets[name] = dict(source=axis, packets=[packet], frames=[[i, x[3]] for i, x in enumerate(ledger)])
        evidence[name] = row["final"]["evidence"]
        normalized[name] = p.sampling.normalize("full", [packet])
        permits[name] = b.blocked(t.timeline(book, name), normalized[name], int(axis["rotation"]))
    result = dict(normalized=normalized, permits=permits, metrics=b.scoring.score(book["samples"], normalized))
    return packets, evidence, result


def reference(book, prior):
    plan = digest(prior["plan.json"])
    rows = b.unpack(prior["full.json"], plan, "full")
    seal = json.loads(prior["seal.json"])
    scores = json.loads(prior["scored.json"])
    require(seal["plan"] == plan and seal["raw"]["full"] == digest(prior["full.json"])
            and scores["seal"] == digest(prior["seal.json"])
            and canonical(b.evaluate(book, "full", rows)) == canonical(scores["results"]["full"]),
            "reference evidence")
    return ({k: {field: v[field] for field in ("source", "packets", "frames")} for k, v in rows.items()},
            scores["results"]["full"])


def directory(name):
    require(type(name) is str and re.fullmatch(r"tmp[a-z0-9_]{8}", name), "experiment identifier")
    return BASE / name


def programs(plan):
    return [(HERE / STAGES[0], plan["inputs"][STAGES[0]]),
            (t.HERE / STAGES[1], b.config()["sources"]["experiments/exp023b/detector.py"])]


def stage(name, length):
    """One CPU Job Object and new tool locks per mode."""
    p.lengths(length)
    target = directory(name)
    folder = target / "worker"
    with t.a.lab_job() as job, ExitStack() as stack:
        started = perf_counter_ns()
        t.pin_dir(stack, folder)
        plan = config()
        pin = digest(canonical(plan))
        t.read_fixed(stack, target / "plan.json", pin)
        p.baseline(stack)
        for path, sha in programs(plan):
            t.read_fixed(stack, folder / path.name, sha)
        book = t.inputs(stack)
        counts = Counter()
        audit(folder, counts)
        media._BIN = t.a.APP / "core/media"
        rows, clocks, launches = {}, {}, {}
        cancel = p.watch.stopped
        with t.locked(cancel) as tools:
            for source in sorted(book["sources"]):
                before = counts.copy()
                rows[source], clocks[source] = p.session(book, source, length, folder, tools, cancel)
                launches[source] = dict(counts-before)
                require(launches[source] == {"detector": 1, "ffmpeg.exe": 1, "ffprobe.exe": 5},
                        "per-source launches")
        check_counts(counts)
        t.check_pin(book["pin"])
        require(digest(canonical(config())) == pin, "inputs changed")
        stats = b.usage(job, started, counts)
        stats.update(sessions=clocks, per_source=launches)
        media._stop(cancel)
        output = dict(plan=pin, length=length, clips=rows)
    sys.stdout.buffer.write(canonical(stats) + canonical(output))


def unpack(raw, pin, length):
    p.lengths(length)
    data = json.loads(raw)
    require(type(data) is dict and type(data.get("clips")) is dict
            and set(data["clips"]) == set(t.ref.CASES)
            and raw == canonical(dict(plan=pin, length=length, clips=data["clips"])), "mode envelope")
    return data["clips"]


def launch(stack, target, length, pin, cancel):
    child = p.watch.controlled([sys.executable, *t.FLAGS, str(HERE/"experiment.py"), target.name,
                                str(length)], t.ROOT, cancel)
    media._stop(cancel)
    require(child.returncode == 0, "stream stage failed")
    timing, raw = child.stdout.split(b"\n", 1)
    stats = json.loads(timing)
    require(canonical(stats) == timing+b"\n", "job metrics")
    check_counts(stats["launches"])
    rows = unpack(raw, pin, length)
    require(stats["sessions"].keys() == rows.keys(), "timing session set")
    for data in stats["sessions"].values():
        require(all(type(v) is int and v >= 0 for v in data.values())
                and 0 < data["compare_ns"] <= data["stream_ns"], "session timing")
    stamp = b.write(stack, target / f"block-{length}.json", raw)
    stats["raw_bytes"] = len(raw)
    print("block", length, stamp, flush=True)
    return stamp, stats


def produce(stack, cancel):
    media._stop(cancel)
    book = t.inputs(stack)
    prior = p.baseline(stack)
    BASE.mkdir(exist_ok=True)
    t.pin_dir(stack, BASE)
    target = Path(tempfile.mkdtemp(dir=BASE))
    require(target == directory(target.name), "batch location")
    stack.enter_context(files.pin(target))
    print(target.name, flush=True)
    folder = target / "worker"
    folder.mkdir()
    stack.enter_context(files.pin(folder))
    plan = config()
    pin = b.write(stack, target / "plan.json", canonical(plan))
    for path, sha in programs(plan):
        b.write(stack, folder / path.name, t.read_fixed(stack, path, sha))

    stamps, stats = {}, {}
    for length in p.LENGTHS:
        media._stop(cancel)
        stamps[str(length)], stats[str(length)] = launch(stack, target, length, pin, cancel)
    media._stop(cancel)
    seal = b.write(stack, target / "seal.json", canonical(dict(plan=pin, raw=stamps)))

    # Only now may we compare against previous candidates and labels.
    start = perf_counter_ns()
    packets, scores = reference(book, prior)
    reference_ns = perf_counter_ns() - start
    common = None
    for length in p.LENGTHS:
        media._stop(cancel)
        start = perf_counter_ns()
        raw = t.read_fixed(stack, target / f"block-{length}.json", stamps[str(length)])
        observed, evidence, result = review(book, length, unpack(raw, pin, length))
        require(canonical(observed) == canonical(packets), "pair or frame mismatch")
        require(canonical(result) == canonical(scores), "score or partition mismatch")
        require(common is None or evidence == common, "different frame chains")
        common = evidence
        stats[str(length)]["replay_ns"] = perf_counter_ns()-start
    b.write(stack, target / "metrics.json", canonical(dict(stages=stats, reference_ns=reference_ns)))
    require({x.name for x in target.iterdir()} == {"plan.json", "seal.json", "worker", "metrics.json",
            *(f"block-{n}.json" for n in p.LENGTHS)} and {x.name for x in folder.iterdir()} == set(STAGES),
            "unexpected outputs")
    t.check_pin(book["pin"])
    require(all(t.capture.file_digest(stream) == book["pin"]["assets"][key]["sha256"]
                for key, stream in book["sources"].items()), "source drift")
    require(digest(canonical(config())) == pin and p.baseline(stack) == prior, "version drift")
    media._stop(cancel)
    return b.write(stack, target / "verified.json",
                   canonical(dict(seal=seal, reference=p.PIN, chains=common, results=scores)))


def main():
    require(__debug__ and sys.flags.isolated and sys.dont_write_bytecode and Path.cwd() == t.ROOT,
            "experiment environment")
    if len(sys.argv) == 3:
        require(sys.argv[2] in tuple(map(str, p.LENGTHS)), "length")
        stage(sys.argv[1], int(sys.argv[2]))
        return
    require(len(sys.argv) == 1, "arguments")
    stop = Event()
    previous = signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        with ExitStack() as stack:
            stamp = produce(stack, stop.is_set)
        media._stop(stop.is_set)
        print("verified", stamp, flush=True)
    finally:
        signal.signal(signal.SIGINT, previous)


if __name__ == "__main__":
    main()
