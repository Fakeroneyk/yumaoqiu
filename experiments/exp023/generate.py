"""EXP-023A. Build and verify a new, private batch of synthetic camera controls."""
import _winapi
from collections import Counter
from contextlib import ExitStack, contextmanager
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(x) for x in (HERE, ROOT / "components", ROOT / "src/core", ROOT / "tools")]

import numpy
import PIL
import bundle_check
import measure_startup as win
import observe_offline as jobs
import rl_media as media
from rl_session.tools import locked
import capture
import job as observer
import evidence
import reference as ref
from reference import digest, require
import scene


BUILD = "ddadca0cf491"
MANIFEST = "f51a7ec48257d490a4d9ba73eceab1a9871947480c721f70e386c6082da7309a"
APP = ROOT / "out/app" / BUILD
NAMES = ref.CASES + ref.CONTROLS
BATCH = "exp023a-v1"


def protocol():
    return dict(batch=BATCH, synthetic=True, time_base=[1, 60000], stream=0, width=320, height=180,
                samples={k: ref.plan(k) for k in ref.CASES},
                controls={k: ref.plan(k) for k in ref.CONTROLS},
                encoding={k: capture.encoding(k) for k in NAMES if k not in ref.REMUX},
                remux=ref.REMUX, build=BUILD, manifest=MANIFEST, tools=media._SHA,
                runtime=dict(python=sys.version.split()[0], numpy=numpy.__version__, pillow=PIL.__version__))


def asset_name(name):
    require(type(name) is str and name in NAMES, "unexpected asset")
    return name + ".mp4"


def inputs():
    require((APP.parent / "current").read_text(encoding="ascii").strip() == BUILD
            and win.digest(APP / "bundle.json") == MANIFEST, "bundle marker")
    meta = bundle_check.verify_bundle(APP)
    require(all(meta["files"]["core/media/" + key] == sha for key, sha in media._SHA.items()),
            "media tools")
    require(all(win.digest(ROOT / path) == sha for path, sha in meta["sources"].items()),
            "production inputs changed")
    paths = [*HERE.glob("*.py"), *(ROOT / "tools" / (key + ".py") for key in
             ("bundle_check", "measure_startup", "observe_offline"))]
    return {p.relative_to(ROOT).as_posix(): win.digest(p) for p in sorted(paths)}


def check_counts(counts):
    # Per clip: encode, 2 inspection probes, 1 stream layout, 2 index probes,
    # 1 sequential control and 24 source-key reads. Plus 2 autorotation checks.
    require(counts == {"ffmpeg.exe": 444, "ffprobe.exe": 85}
            and all(type(n) is int for n in counts.values()), "tool launch count")


def check_copy(name, hashes, originals):
    if name in ref.REMUX or name == "vfr":
        require(hashes == originals[ref.plan(name)["source"]], "copy changed decoded pixels")


def count_launches(counter):
    def audit(event, args):
        if event == "subprocess.Popen":
            # Windows often supplies no separate executable. Compare the
            # complete first argument using the launcher's own quoting.
            explicit, command, cwd, _ = args
            folder = APP / "core/media"
            for name in media._SHA:
                exe = folder / name
                prefix = subprocess.list2cmdline([exe]) + " "
                if (command.startswith(prefix) and (explicit is None or Path(explicit) == exe)
                        and Path(cwd) == folder):
                    counter[name] += 1
                    return
            raise ValueError("unexpected child")

    sys.addaudithook(audit)


@contextmanager
def lab_job():
    # This command is a one-shot process. Only it and its descendants join.
    job = win.create(None, None)
    require(job, "measurement job")
    try:
        require(win.assign(job, _winapi.GetCurrentProcess()), "measurement membership")
        yield job
    finally:
        _winapi.CloseHandle(job)


def resources(job, counts, start, seen):
    totals, limits = jobs.Accounting(), jobs.JobLimits()
    for kind, record in ((1, totals), (jobs.JOB_EXTENDED_LIMIT, limits)):
        require(win.query(job, kind, ctypes.byref(record), ctypes.sizeof(record), None), "measurement")
    require(totals.active == 1 and totals.total >= sum(counts.values()) + 1
            and limits.memory[3] > 0, "unfinished media process")
    membership = observer.account(counts, seen, totals.total)
    return dict(membership=membership, wall_ns=time.perf_counter_ns()-start, cpu_100ns=sum(totals.times[:2]),
                peak_job_commit_bytes=limits.memory[3], processes=totals.total,
                active=totals.active, launches=dict(counts), logical_cpus=os.cpu_count(),
                cpu=os.environ.get("PROCESSOR_IDENTIFIER", "unknown"), gpu=False, model=None)


def produce(stack, target, pinned, counts, job, cancel):
    media._stop(cancel)
    start = time.perf_counter_ns()
    plan = capture.record(stack, target, "plan.json", dict(protocol=protocol(), inputs=pinned))
    raw = {}
    truth = {}
    for name in NAMES:
        media._stop(cancel)
        source = ref.plan(name)["source"]
        if source not in raw:
            raw[source] = tuple(ref.markers() if source == "marks" else scene.render(source, i)
                                for i in range(ref.COUNT))
        truth[name] = [digest(frame) for frame in raw[source]]
    truth_sha = capture.record(stack, target, "truth.json", dict(plan=plan, rgb24=truth))
    files, sources, controls, rows, timing = {}, {}, {}, {}, {}
    with observer.watch(job, media._BIN) as seen, locked(cancel) as tools:
        for name in NAMES:
            media._stop(cancel)
            original = raw[ref.plan(name)["source"]]
            began = time.perf_counter_ns()
            src, fp, size = capture.encode(stack, target, tools, name, original, files, cancel)
            files[name] = src
            sources[name] = dict(sha256=fp, bytes=size)
            encoded = time.perf_counter_ns()
            pictures, info, auto = capture.decode(name, src, fp, tools, cancel)
            decoded = time.perf_counter_ns()
            metrics = evidence.verify(name, original, pictures, raw["play"])
            hashes = [digest(frame) for frame in pictures]
            check_copy(name, hashes, controls)
            if name in ("flash", "marks"):
                controls[name] = hashes
            displayed = [digest(evidence.shown(name, frame, None if auto is None else auto[i]))
                         for i, frame in enumerate(pictures)]
            rows[name] = dict(info=info, raw=hashes, display=displayed, evidence=metrics)
            timing[name] = [encoded - began, decoded - encoded, time.perf_counter_ns() - decoded]
            print("checked", name, size, max(r["mae_milli"] for r in metrics),
                  max(r["peak_tile_sum"] for r in metrics), flush=True)
    check_counts(dict(counts))
    require(len(set(s["sha256"] for s in sources.values())) == len(NAMES), "duplicate clip")
    require(all(capture.file_digest(src) == sources[name]["sha256"] for name, src in files.items()),
            "final source check")
    require(inputs() == pinned, "experiment inputs changed")
    media._stop(cancel)
    stats = resources(job, counts, start, seen)
    stats.update(encode_decode_verify_ns=timing, media_bytes=sum(s["bytes"] for s in sources.values()))
    capture.record(stack, target, "metrics.json", stats)
    require({p.name for p in target.iterdir()} ==
            {"plan.json", "truth.json", "metrics.json", *(asset_name(k) for k in NAMES)}, "output set")
    media._stop(cancel)
    return capture.record(stack, target, "verified.json", dict(batch=BATCH, plan=plan, truth=truth_sha,
                          sources=sources, observations=rows, launches=dict(counts)))


def main():
    require(__debug__ and sys.flags.isolated and sys.dont_write_bytecode and len(sys.argv) == 1
            and Path.cwd() == ROOT and sys.version_info[:3] == (3, 12, 14)
            and numpy.__version__ == "2.3.5" and PIL.__version__ == "12.3.0", "experiment environment")
    pinned = inputs()
    media._BIN = APP / "core/media"
    counts = Counter()
    count_launches(counts)
    with lab_job() as job, ExitStack() as stack:
        target = capture.workspace(stack)
        print(target.name, flush=True)
        result = produce(stack, target, pinned, counts, job, lambda: False)
    print("verified", result, flush=True)


if __name__ == "__main__":
    main()
