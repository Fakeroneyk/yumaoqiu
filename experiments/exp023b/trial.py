"""Controller-side media and anonymous RPC. Labels never enter the worker."""
from contextlib import contextmanager
from threading import Timer
import re
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "exp023")]

import generate as a
import capture
import reference as ref
import rl_files as files
import rl_media as media
from rl_session.tools import locked
from rl_timeline.index import Timeline
import detector
import sampling
from sampling import require
import worker
from worker import canonical, digest


PIN = "8ab5c989b8cf3e300e5266485109320b12bba24c8cc6a71e02a73e6c2ed8efd6"
LOG = "7bedd210d91363d863db8534ae80ec4fae53df54a63192b4dbdb8bffd70c0e53"
LAB = ROOT / ".local"
SOURCE = LAB / "exp023/tmppt9cc_ra"
PUBLIC = ROOT / "docs/07-算法实验/EXP-023.json"
BASE = LAB / "exp023b"
FLAGS = ["-I", "-B", "-X", "utf8", "-W", "error"]
WORK = [sys.executable, *FLAGS, "worker.py"]


def pin_dir(stack, path):
    files.require_local(path)
    for directory in (*reversed(path.parents), path):
        if directory != Path(path.anchor):
            stack.enter_context(files.pin(directory))


def read_fixed(stack, path, sha):
    fp = stack.enter_context(files._file(path))
    data = fp.read(2_000_001)
    require(len(data) <= 2_000_000 and digest(data) == sha, "signed input changed")
    return data


def check_pin(pin):
    require(pin["build"] == a.BUILD and pin["manifest"] == a.MANIFEST and pin["tools"] == media._SHA
            and pin["verified"] == "2145bdc4c76ddd1b755c3cb16e85dd169740e9f58c287ca4337ab71d234dd584"
            and pin["runtime"] == a.protocol()["runtime"] and pin["inputs"] == a.inputs(), "input version")


def inputs(stack):
    pin_dir(stack, SOURCE)
    pin_dir(stack, LAB / "197-work")
    pin_dir(stack, PUBLIC.parent)
    pin = json.loads(read_fixed(stack, PUBLIC, PIN))
    check_pin(pin)
    log = read_fixed(stack, LAB / "197-work/integration01.log", LOG).decode("ascii").splitlines()
    require(log[0] == SOURCE.name and log[-1] == "verified " + pin["verified"], "success record")
    records = {k: json.loads(read_fixed(stack, SOURCE / (k+".json"), pin[k]))
               for k in ("plan", "verified", "truth")}
    rows = records["verified"]
    samples = records["plan"]["protocol"]["samples"]
    names = {a.asset_name(name) for name in a.NAMES}
    require({p.name for p in SOURCE.iterdir()} == names | {"plan.json", "verified.json",
            "truth.json", "metrics.json"} and set(samples) == set(ref.CASES)
            and rows["truth"] == pin["truth"] and rows["plan"] == pin["plan"]
            and records["plan"]["inputs"] == pin["inputs"], "batch contents")
    read_fixed(stack, SOURCE / "metrics.json",
               "ca07bb8de9a740cd62f4d0299782a32cb032346905d3b2eae44b755945c3e760")
    sources = {}
    for name in a.NAMES:
        meta = pin["assets"][name]
        stream = stack.enter_context(files._file(SOURCE / a.asset_name(name)))
        require(os.fstat(stream.fileno()).st_size == meta["bytes"]
                and capture.file_digest(stream) == meta["sha256"]
                and meta["control"] == (name not in samples), "asset")
        if not meta["control"]:
            sources[name] = stream
    return dict(pin=pin, samples=samples, sources=sources, observed=rows["observations"])


def timeline(book, name):
    require(type(name) is str and name in ref.CASES, "source identity")
    table = book["samples"][name]
    pts = table["pts"]
    end = table["stop"]
    return Timeline(book["pin"]["assets"][name]["sha256"], 0, Fraction(1, 60000),
                    [(p, True, q-p) for p, q in zip(pts, pts[1:]+[end], strict=True)])


def identity(video, rotation):
    tick = video.time_base
    end = video.key_at(0).pts + video.duration / tick
    require(end.denominator == 1, "end tick")
    return dict(fingerprint=video.fingerprint, stream=video.stream, rotation=rotation,
                time_base=[tick.numerator, tick.denominator], stop=int(end),
                pts=[video.key_at(i).pts for i in range(len(video))])


def check_source(book, name, row):
    expected = identity(timeline(book, name), book["samples"][name]["rotation"])
    require(canonical(row) == canonical(expected), "source mismatch")


def present(pic, key, rotation, raw_sha, shown_sha):
    ref.check_picture(pic, key, pic.rgb24)
    require(digest(pic.rgb24) == raw_sha, "raw pixels")
    shown = ref.display(pic.rgb24, rotation)[2]
    require(digest(shown) == shown_sha, "display pixels")
    return shown


@contextmanager
def session(folder):
    """Retain coarse frames in one child. The timer bounds pipe and exit waits."""
    proc = subprocess.Popen(WORK, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=folder,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            env={"SystemRoot": os.environ["SystemRoot"], "OPENBLAS_NUM_THREADS": "1"})
    with proc:
        timer = Timer(60, proc.kill)
        timer.start()
        try:
            yield proc
            proc.stdin.close()
            require(not proc.stdout.read(1) and proc.wait() == 0, "detector process")
        finally:
            timer.cancel()
            timer.join()
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def layout(pairs, prior):
    ids = sampling.requested(pairs)
    local = {v: k for k, v in enumerate(ids)}
    held = {v: k for k, v in enumerate(prior)}
    return ids, [(local[a], local[b]) for a, b in pairs], [held.get(i, 255) for i in ids]


def transmit(proc, width, height, pixels, pairs, prior):
    ids, local, refs = layout(pairs, prior)
    request = worker.encode(width, height, [pixels[i] for i in ids], local, refs)
    proc.stdin.write(len(request).to_bytes(4, "big") + request)
    proc.stdin.flush()
    reply = proc.stdout.readline(512*1024)
    stored = [a.numpy.frombuffer(pixels[i], a.numpy.uint8).reshape(height, width, 3) for i in prior]
    replies = worker.receive(reply, request, detector.CONFIG, stored)
    return replies, dict(request=digest(request), response=digest(reply), size=len(request))


def proof(packet, prior, observed, request):
    pairs = [(a, b) for a, b, _ in packet["comparisons"]]
    ids, local, refs = layout(pairs, prior)
    require(type(request) is str and re.fullmatch("[0-9a-f]{64}", request), "request digest")
    response = dict(request=request, version="RGB2", config=digest(canonical(detector.CONFIG)),
                    hashes=[observed[i] for i in ids], pairs=local,
                    results=[obs for _, _, obs in packet["comparisons"]])
    size = 10 + 2*len(local) + len(ids) + refs.count(255)*ref.SIZE
    return dict(request=request, response=digest(canonical(response)), size=size)


def one_clip(book, name, tools, mode, folder, cancel):
    expected = book["pin"]["assets"][name]["sha256"]
    control = book["observed"][name]
    pixels = {}
    packets, wire = [], []
    with capture.opened(name, book["sources"][name], expected, tools, cancel) as (video, info):
        rotation = info["rotation"]
        axis = identity(video.index, rotation)
        check_source(book, name, axis)
        width, height = (320, 180) if rotation == "0" else (180, 320)

        def compare(pairs):
            ids = sampling.requested(pairs)
            for i in ids:
                media._stop(cancel)
                if i not in pixels:
                    key = video.index.key_at(i)
                    pixels[i] = present(video.read(key), key, rotation,
                                        control["raw"][i], control["display"][i])
            prior = packets[0]["delivered"] if packets else []
            media._stop(cancel)
            replies, receipt = transmit(proc, width, height, pixels, pairs, prior)
            media._stop(cancel)
            packet = dict(delivered=[i for i in ids if i not in prior],
                          comparisons=[[a, b, obs] for (a, b), obs in zip(pairs, replies, strict=True)])
            sampling.validate(packet, pairs, prior)
            packets.append(packet)
            wire.append(receipt)

        with session(folder) as proc:
            compare(sampling.initial(mode))
            if mode == "adaptive" and (supplement := sampling.refinement(packets[0])):
                compare(supplement)
    return dict(source=axis, packets=packets, wire=wire,
                frames=[[i, digest(pixels[i])] for i in sorted(pixels)])


def scan(book, mode, folder, cancel):
    media._stop(cancel)
    require(mode in sampling.MODES, "mode")
    media._BIN = a.APP / "core/media"
    with locked(cancel) as tools:
        rows = {name: one_clip(book, name, tools, mode, folder, cancel)
                for name in sorted(book["sources"])}
    media._stop(cancel)
    return rows


def normalize(book, mode, rows):
    require(type(rows) is dict and rows.keys() == book["samples"].keys(), "sample set")
    result = {}
    for name, row in rows.items():
        require(type(row) is dict and row.keys() == {"source", "packets", "frames", "wire"}, "clip record")
        check_source(book, name, row["source"])
        entry = sampling.normalize(mode, row["packets"])
        observed = book["observed"][name]["display"]
        expected = [[i, observed[i]] for i in entry["visited"]]
        require(canonical(row["frames"]) == canonical(expected), "visited frame hashes")
        require(type(row["wire"]) is list and len(row["wire"]) == len(row["packets"]), "receipts")
        prior = []
        for packet, wire in zip(row["packets"], row["wire"], strict=True):
            require(type(wire) is dict and canonical(wire) == canonical(proof(
                    packet, prior, observed, wire.get("request"))), "receipt mismatch")
            prior = packet["delivered"]
        result[name] = entry
    return result
