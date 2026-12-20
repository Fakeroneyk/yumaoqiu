"""TEST-216. Pinned synthetic sources, independent of the current production inventory."""
from contextlib import ExitStack
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src/core"), str(ROOT / "components")]
import rl_files as files
from rl_timeline import index


_SNAPSHOT = ROOT / "docs/06-测试与验收/M1-第37包生产输入快照.json"
_SNAPSHOT_SHA = "c6abf2d8ca800ea70fa47b2740608f7978ff31734272bc21d81cb0dc54eb559d"
_PUBLIC = ROOT / "docs/07-算法实验/EXP-025.json"
_PUBLIC_SHA = "8834a200951a7fe7a451a396e46b257b133d184c021d2b7bfa6a038454433248"
_LOG = ROOT / ".local/025-work/integration01.log"
_BATCH = ROOT / ".local/exp025/tmpqeflaxso"
_NAMES = ("cross-gop", "flash-intra")
_TIME_BASE = Fraction(1, 60000)
_N = 41


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)+"\n").encode()


def _read(stack, path, digest, limit=1048576, *, size=None):
    handle = stack.enter_context(files._file(path))
    length = os.fstat(handle.fileno()).st_size
    _require(0 < length <= limit and (size is None or size == length), "fixture length")
    raw = handle.read(length+1)
    _require(len(raw) == length and sha256(raw).hexdigest() == digest, "fixture digest")
    return raw


def _check_blobs(raw, expected):
    stream = BytesIO(raw)
    for digest in expected.values():
        header = re.fullmatch(rb"[0-9a-f]{40} blob ([0-9]+)\n", stream.readline())
        _require(header is not None, "missing Git blob")
        blob = stream.read(int(header[1]))
        _require(sha256(blob).hexdigest() == digest and stream.read(1) == b"\n", "Git blob digest")
    _require(not stream.read(1), "unexpected Git response")


def _check_snapshot(snapshot):
    old, history = snapshot["sources"], snapshot["history_inputs"]
    combined = old | history
    _require(len(old) == 70 and len(history) == 24 and len(combined) == 88
             and old.items() <= combined.items()
             and history[_PUBLIC.relative_to(ROOT).as_posix()] == _PUBLIC_SHA, "source inventory")
    # Query the historical commit rather than HEAD or checkout bytes. Neither
    # replacement refs nor a missing-object network fetch may supply the inputs.
    batch = "".join(f"{snapshot['commit']}:{name}\n" for name in combined).encode()
    response = subprocess.run(
        ["git", "--no-replace-objects", "--no-lazy-fetch", "cat-file", "--batch"],
        cwd=ROOT, input=batch, capture_output=True, timeout=30, check=True)
    _check_blobs(response.stdout, combined)


def _proof(stack):
    snapshot = json.loads(_read(stack, _SNAPSHOT, _SNAPSHOT_SHA))
    _check_snapshot(snapshot)
    seal = json.loads(_read(stack, _PUBLIC, _PUBLIC_SHA))
    trial = seal["trials"]["integration"]
    log = _read(stack, _LOG, trial["log"]).decode("utf-8-sig").splitlines()
    eligible = seal["eligible"]
    _require(log == [_BATCH.name, *("checking "+k for k in (*eligible, "tail")),
                     f"verified {seal['verified']} {trial['metrics']}"], "integration completion")
    metrics = _read(stack, _BATCH/"metrics.json", trial["metrics"])
    _require(metrics == _canonical(trial["measurements"]), "measurement binding")
    plan, truth, report = (json.loads(_read(stack, _BATCH/(name+".json"), seal[name]))
                           for name in ("plan", "truth", "verified"))
    _require(plan["protocol"] == "exp025a-v1" and plan["synthetic"] is True
             and plan["build"] == snapshot["build"] and plan["manifest"] == snapshot["bundle_sha256"]
             and {k: v for k, v in plan.items() if k != "scenes"} == seal["config"]
             and plan["time_base"] == [1, 60000] and plan["stream"] == 0
             and plan["frames"] == _N and plan["expected_stop"] == 214000, "source protocol")
    _require(truth["plan"] == report["plan"] == seal["plan"] and report["truth"] == seal["truth"]
             and report["eligible"] == eligible and len(eligible) == 12
             and set(eligible) == set(seal["assets"]) - {"tail"}
             and report["media"].keys() == seal["assets"].keys() == plan["sources"].keys(),
             "report identity")
    return seal, plan, truth, report


def _timeline(name, row, axis):
    """Display intervals use adjacent PTS. Packet durations follow decode order."""
    gop = name == "cross-gop"
    numbers = list(range(_N))
    pts = [9000+5000*i+1000*(min(i, 36) % 2) for i in numbers]
    display = [6000, 4000]*18 + [5000]*5
    anchors = [0, 16, 32] if gop else numbers
    seeks = [i-i % 16 for i in numbers] if gop else numbers
    _require(name in _NAMES and axis["eligible"] is True and axis["pts"] == pts
             and axis["display"] == display and axis["stop"] == 214000
             and axis["anchors"] == anchors and row["seek_from"] == seeks, "presentation axis")
    dts = [3000]+pts[:-1] if gop else pts
    order = axis["order"]
    _require(axis["dts"] == dts and sorted(order) == numbers and (order != numbers) == gop
             and [i for i, kind in enumerate(axis["types"]) if kind == "I"] == anchors
             and len(axis["offsets"]) == len(axis["types"]) == len(axis["transport"]) == _N,
             "coded picture order")
    end = 0
    for j, i in enumerate(order):
        pos, size = axis["offsets"][j]
        duration = dts[j+1]-dts[j] if j+1 < _N else 5000
        _require(end <= pos and size > 0 and pos+size <= row["bytes"]
                 and axis["transport"][i] == duration, "packet duration or extent")
        end = pos+size
    video = index.Timeline(row["sha256"], row["details"]["stream"], _TIME_BASE, (
        (point, i in axis["anchors"], axis["display"][i]) for i, point in enumerate(axis["pts"])))
    _require(video.duration == 205000*_TIME_BASE, "source duration")
    for i, anchor in enumerate(seeks):
        pair = video.key_at(anchor), video.key_at(i)
        start = (pts[i]-pts[0])*_TIME_BASE
        _require(video.seek(start) == pair == video.seek(start+(display[i]-1)*_TIME_BASE),
                 "display or seek mismatch")
    _require(video.seek(video.duration) == pair, "exclusive end")
    return video


def _source(stack, name, seal, plan, truth, report):
    scene, codec = name.split("-")
    asset, row = seal["assets"][name], report["media"][name]
    axis = row["axis"]
    _require(name in seal["eligible"] and asset["eligible"] is True
             and plan["sources"][name] == [scene, codec] and axis["pts"] == plan["ticks"][codec]
             and asset["sha256"] == row["sha256"] and asset["bytes"] == row["bytes"]
             and axis["types"] == asset["types"] and axis["stop"] == asset["stop"]
             and asset["durationMs"] == 3416
             and sum(i != j for i, j in enumerate(row["seek_from"])) == asset["anchor_prerolls"]
             and sum(a != b for a, b in zip(axis["display"], axis["transport"], strict=True))
             == asset["differing_durations"]
             and row["details"] == dict(width=320, height=180, stream=0, frames=_N,
                                        codec="h264", rotation="0", durationMs=3416),
             "selected stream")
    _require(sha256(_canonical(axis)).hexdigest() == asset["order_sha"]
             and sha256(_canonical(row["decoded"])).hexdigest() == asset["decoded_sha"]
             and len(row["decoded"]) == len(truth["rgb24"][scene]) == len(row["evidence"]) == _N
             and all(e["matches"] == [i] and e["dx"] == plan["scenes"][scene]["views"][i]["dx"]
                     for i, e in enumerate(row["evidence"])), "frame evidence")
    video = _timeline(name, row, axis)
    path = _BATCH/(name+".mp4")
    _read(stack, path, video.fingerprint, 8388608, size=asset["bytes"])
    return path, video


def sources(stack):
    """Return two (path, Timeline) pairs. Keep the supplied ExitStack open during use."""
    _require(Path(files.__file__) == ROOT/"src/core/rl_files.py"
             and Path(index.__file__) == ROOT/"components/rl_timeline/index.py", "component origin")
    files.require_local(ROOT)
    folders = set()
    for leaf in (_SNAPSHOT.parent, _PUBLIC.parent, _LOG.parent, _BATCH):
        for directory in (*reversed(leaf.parents), leaf):
            if directory != Path(leaf.anchor) and directory not in folders:
                stack.enter_context(files.pin(directory))
                folders.add(directory)
    proof = _proof(stack)
    return tuple(_source(stack, name, *proof) for name in _NAMES)


def _negative_tests(stack):
    rejected = 0

    def reject(fn, *args):
        nonlocal rejected
        try:
            fn(*args)
        except ValueError:
            rejected += 1
            return
        raise AssertionError("bad fixture accepted")

    reject(_check_blobs, b"0"*40+b" blob 1\nx\n", {"fixture": "0"*64})
    seal = json.loads(_read(stack, _PUBLIC, _PUBLIC_SHA))
    report = json.loads(_read(stack, _BATCH/"verified.json", seal["verified"]))
    reject(_read, stack, _BATCH/"verified.json", seal["truth"])
    reject(_read, stack, _BATCH/"cross-gop.mp4", seal["assets"]["flash-intra"]["sha256"])
    row = report["media"][_NAMES[0]]
    for field, i in (("anchors", 1), ("pts", 12), ("order", 1), ("transport", 3), ("display", -1)):
        axis = deepcopy(row["axis"])
        axis[field][i] += 1
        reject(_timeline, _NAMES[0], row, axis)
    reject(_timeline, "tail", report["media"]["tail"], report["media"]["tail"]["axis"])
    return rejected


if __name__ == "__main__":
    _require(Path.cwd() == ROOT and sys.flags.isolated and sys.dont_write_bytecode
             and len(sys.argv) == 1, "fixture launcher")
    with ExitStack() as handles:
        pairs = sources(handles)
        rejected = _negative_tests(handles)
        summary = [dict(name=path.stem, sha256=video.fingerprint, frames=len(video),
                        ticks=int(video.duration/video.time_base)) for path, video in pairs]
    print(json.dumps(dict(sources=summary, git_paths=88, negative=rejected), sort_keys=True))
