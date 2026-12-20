"""Produce a new Windows-only EXP-025A batch. No access to end-user sources."""
from collections import Counter
from contextlib import ExitStack
import json
import re
from pathlib import Path
import signal
import sys
import tempfile
from threading import Event
from time import perf_counter_ns


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent/"exp024"), str(HERE.parent/"exp023")]

import generate as lab
from generate import capture as c, digest, media, require
import clocks
import flow
import landmarks
import rig
import views


BASE = ROOT/".local/exp025"
PINS = {"023": "8ab5c989b8cf3e300e5266485109320b12bba24c8cc6a71e02a73e6c2ed8efd6",
        "024": "f3bce6f7807f17c4f6982156c705ee9e1a8f6c67234bff3e1591b976bd516fcc"}


def prior(number):
    data = (ROOT/f"docs/07-算法实验/EXP-{number}.json").read_bytes()
    require(digest(data) == PINS[number], "earlier record changed")
    return json.loads(data)


def config():
    source = prior("023")
    require(source["inputs"] == lab.inputs() and source["build"] == lab.BUILD
            and source["manifest"] == lab.MANIFEST and source["tools"] == media._SHA
            and source["runtime"] == lab.protocol()["runtime"], "locked inputs")
    previous = prior("024")["plan"]["inputs"]
    require(previous == {f.name: lab.win.digest(f) for f in (HERE.parent/"exp024").glob("*.py")},
            "streaming helper changed")
    return dict(protocol="exp025a-v1", synthetic=True, build=lab.BUILD, manifest=lab.MANIFEST,
                predecessors=PINS, runtime=source["runtime"], tools=media._SHA,
                inputs={f.name: lab.win.digest(f) for f in HERE.glob("*.py")},
                sources=rig.CASES, scenes=landmarks.schedule(), width=320, height=180, stream=0,
                frames=clocks.N, time_base=[1, 60000], expected_stop=214000,
                ticks={mode: clocks.clock(mode) for mode in clocks.MODES}, probe=clocks.ENTRIES,
                encoding={mode: rig.encoding(mode) for mode in clocks.MODES},
                continuous=flow.arguments(media._INPUT))


def workspace(stack):
    c.files.require_local(BASE)
    for p in (*reversed(BASE.parents), BASE):
        if p != Path(p.anchor):
            if p == BASE:
                p.mkdir(exist_ok=True)
            stack.enter_context(c.files.pin(p))
    target = Path(tempfile.mkdtemp(dir=BASE))
    stack.enter_context(c.files.pin(target))
    return target


def admit(results, handles):
    require(results.keys() == handles.keys() == rig.CASES.keys(), "incomplete film set")
    require(len({r["sha256"] for r in results.values()}) == len(rig.CASES), "duplicate media")
    masked = set()
    for key, row in results.items():
        decoded = row["decoded"]
        covered = rig.CASES[key][0] in ("hidden", "restore")
        require(type(decoded) is list and len(decoded) == clocks.N and
                all(type(h) is str and re.fullmatch(r"[0-9a-f]{64}", h) for h in decoded)
                and len(set(decoded)) == (35 if covered else clocks.N), "decoded repetitions")
        if covered:
            masked.update(decoded[13:20])
        require(row["axis"]["eligible"] is (key != "tail")
                and c.file_digest(handles[key]) == row["sha256"], "unexpected control or changed film")
    require(len(masked) == 1, "inconsistent full occlusion")
    return [k for k in rig.CASES if results[k]["axis"]["eligible"]]


def produce(stack, target, plan, counts, job, cancel):
    began = perf_counter_ns()
    plan_sha = c.record(stack, target, "plan.json", plan)
    raw, marks = {}, {}
    for name in landmarks.NAMES:
        media._stop(cancel)
        raw[name] = tuple(views.render(name, i) for i in range(clocks.N))
        marks[name] = landmarks.originals(name, raw[name])
    truth = c.record(stack, target, "truth.json", dict(plan=plan_sha, rgb24=marks))
    handles, assets, times = {}, {}, {}
    with lab.observer.watch(job, media._BIN) as seen, lab.locked(cancel) as tools:
        for key, (name, _) in rig.CASES.items():
            media._stop(cancel)
            print("checking", key, flush=True)
            handles[key], assets[key], times[key] = rig.check(stack, target, key, tools, raw[name], cancel)
    rig.census(counts)
    eligible = admit(assets, handles)
    require(c.canonical(config()) == c.canonical(plan), "inputs changed")
    media._stop(cancel)
    stats = lab.resources(job, counts, began, seen)
    stats.update(stage_ns=times, media_bytes=sum(item["bytes"] for item in assets.values()))
    metrics = c.record(stack, target, "metrics.json", stats)
    expected = {"plan.json", "truth.json", "metrics.json", *(rig.path(k) for k in rig.CASES)}
    require({p.name for p in target.iterdir()} == expected, "unexpected output")
    media._stop(cancel)
    stamp = c.record(stack, target, "verified.json", dict(plan=plan_sha, truth=truth,
                     media=assets, eligible=eligible, launches=dict(counts)))
    return stamp, metrics


def main():
    require(__debug__ and sys.flags.isolated and sys.dont_write_bytecode
            and Path.cwd() == ROOT and len(sys.argv) == 1, "environment or arguments")
    plan = config()
    media._BIN = lab.APP/"core/media"
    counts = Counter()
    lab.count_launches(counts)
    stop = Event()
    before = signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        with lab.lab_job() as job, ExitStack() as stack:
            target = workspace(stack)
            print(target.name, flush=True)
            stamp, metrics = produce(stack, target, plan, counts, job, stop.is_set)
        media._stop(stop.is_set)
        print("verified", stamp, metrics, flush=True)
    finally:
        signal.signal(signal.SIGINT, before)


if __name__ == "__main__":
    main()
