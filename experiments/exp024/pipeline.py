"""EXP-024. A pinned source, one decoder, one incremental worker per session."""
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "exp023b")]

import run as b
import trial as t
from trial import canonical, digest, require, sampling, media, files
import block_worker
import flow
import watch


LENGTHS = (1, 7, 8)
PUBLIC = ROOT / "docs/07-算法实验/EXP-023B.json"
PIN = "e0ff8d853e05449f1d89072946157670618b14404b7a77012e5dd3b7a02581ce"
LOG = "e086db06373a8a512f0f3e712d350849bf9455318886eeb9943117bfab5dd22e"
PREVIOUS = t.BASE / "tmpsbfrz8yl"
WORK = [sys.executable, *t.FLAGS, "block_worker.py"]


def baseline(stack):
    t.pin_dir(stack, PREVIOUS)
    t.pin_dir(stack, t.LAB / "200-work")
    t.pin_dir(stack, PUBLIC.parent)
    pin = json.loads(t.read_fixed(stack, PUBLIC, PIN))
    require(canonical(pin["plan"]) == canonical(b.config()), "frozen detector or tests changed")
    log = t.read_fixed(stack, t.LAB / "200-work/integration01.log", LOG).decode("ascii").splitlines()
    hashes = pin["files"]
    require(log[0] == PREVIOUS.name and log[-1] == "scored " + hashes["scored.json"]
            and log[1] == "full " + hashes["full.json"] + " 360", "reference completion")
    # Only verify bytes here. The controller will parse candidates after sealing.
    return {name: t.read_fixed(stack, PREVIOUS / name, hashes[name])
            for name in ("full.json", "plan.json", "scored.json", "seal.json")}


def lengths(length):
    require(type(length) is int and length in LENGTHS, "block size")
    n = t.ref.COUNT
    return [min(length, n-i) for i in range(0, n, length)]


def verify_frames(book, name, axis, records):
    t.check_source(book, name, axis)
    obs = book["observed"][name]
    keys = axis["pts"]
    expected = [[p, q-p, raw, display] for p, q, raw, display in zip(
        keys, keys[1:]+[axis["stop"]], obs["raw"], obs["display"], strict=True)]
    require(canonical(records) == canonical(expected), "decode or presentation mismatch")


def join(length, blocks, visible):
    """Recover each right ordinal in source order, including the seam."""
    sizes = lengths(length)
    require(type(blocks) is list and len(blocks) == len(sizes) and len(visible) == t.ref.COUNT,
            "block sequence")
    pairs, begin = [], 0
    for number, (count, block) in enumerate(zip(sizes, blocks, strict=True), 1):
        stop = begin+count
        require(type(block) is dict and type(block.get("results")) is list, "block record")
        for key, expected in (("block", number), ("total", stop), ("comparisons", stop-1),
                              ("hashes", visible[begin:stop])):
            require(canonical(block.get(key)) == canonical(expected), "block seam")
        indices = range(max(begin, 1), stop)
        require(len(block["results"]) == len(indices), "missing seam")
        pairs.extend([i-1, i, obs] for i, obs in zip(indices, block["results"], strict=True))
        begin = stop
    result = dict(delivered=list(range(begin)), comparisons=pairs)
    sampling.validate(result, sampling.initial("full"))
    return result


def _worker(folder):
    return subprocess.Popen(WORK, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=folder,
                            env={"SystemRoot": os.environ["SystemRoot"], "OPENBLAS_NUM_THREADS": "1"},
                            close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)


def _decoder(exe, source):
    source.seek(0)
    return subprocess.Popen([exe, *flow.arguments(media._INPUT)], stdin=source,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=media._BIN,
                            close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW,
                            env={"SystemRoot": os.environ["SystemRoot"]})


def transfer(children, axis, length, deadline, cancel):
    decoder, detector = children
    # Do not mix the buffered and raw paths. A short read into the very
    # end of a frame must not prefetch any bytes from the next one.
    rgb = decoder.stdout.raw
    angle = axis["rotation"]
    width, height = (180, 320) if angle == "90" else (320, 180)
    client = block_worker.Client(width, height, t.detector.CONFIG)
    peak = flow.Peak()
    ticks = axis["pts"]+[axis["stop"]]
    blocks, records = [], []
    flow.header(decoder.stderr)
    for count in lengths(length):
        client.begin(detector.stdin, count)
        for _ in range(count):
            watch.poll(deadline, cancel)
            i = len(records)
            shown, row = flow.read_frame(rgb, decoder.stderr, ticks[i], ticks[i+1]-ticks[i],
                                         angle, deadline, peak)
            require(client.send(detector.stdin, shown) == row[3], "wrong forwarded pixels")
            del shown
            records.append(row)
        blocks.append(client.receive(detector.stdout))
    flow.finish(rgb, decoder.stderr)
    client.finish(detector.stdin, t.ref.COUNT)
    detector.stdin.close()
    final = client.complete(detector.stdout)
    require(peak.retained() == 0 and peak.frames == 1 + (angle == "90"), "retained parent frame")
    receipt = dict(source=axis, frames=records, blocks=blocks, final=final, sent=client.sent_bytes,
                   received=client.received_bytes, parent_peak=peak.frames)
    timing = dict(read_ns=peak.read_ns, display_ns=peak.transform_ns, hash_ns=peak.verify_ns,
                  compare_ns=client.compare_ns)
    return receipt, timing


def session(book, name, length, folder, tools, cancel):
    source = book["sources"][name]
    fingerprint = book["pin"]["assets"][name]["sha256"]
    start = perf_counter_ns()
    with t.capture.opened(name, source, fingerprint, tools, cancel) as (video, info):
        axis = t.identity(video.index, info["rotation"])
        t.check_source(book, name, axis)
        with tools.tool("ffmpeg.exe", cancel) as exe:
            ready = perf_counter_ns()
            deadline = flow.Deadline()
            with watch.managed(lambda: _decoder(exe, source), lambda: _worker(folder),
                               deadline, cancel) as children:
                row, timing = transfer(children, axis, length, deadline, cancel)
            watch.poll(deadline, cancel)
            ended = perf_counter_ns()
    verify_frames(book, name, axis, row["frames"])
    join(length, row["blocks"], [frame[3] for frame in row["frames"]])
    timing.update(setup_ns=ready-start, stream_ns=ended-ready, verify_ns=perf_counter_ns()-ended)
    return row, timing
