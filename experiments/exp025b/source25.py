"""Only the fixed EXP-025A integration batch can feed this paired-film trial."""
import json
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "exp024"), str(HERE.parent / "exp025")]

import experiment as e
from experiment import b, canonical, digest, files, flow, media, p, require, t
import campaign as a
from campaign import clocks, rig


PUBLIC = ROOT / "docs/07-算法实验/EXP-025.json"
PIN = "8834a200951a7fe7a451a396e46b257b133d184c021d2b7bfa6a038454433248"
BATCH = a.BASE / "tmpqeflaxso"
LOG = t.LAB / "025-work/integration01.log"
BASE = t.LAB / "exp025b"
NAMES = tuple(k for k in rig.CASES if k != "tail")
LENGTHS = (7, 8)


def directory(name):
    require(type(name) is str and re.fullmatch(r"tmp[a-z0-9_]{8}", name), "batch directory")
    return BASE / name


def members(pin):
    require(len(NAMES) == 12 and pin["eligible"] == list(NAMES)
            and pin["assets"].keys() == rig.CASES.keys()
            and all(x["eligible"] is (k != "tail") for k, x in pin["assets"].items()), "eligible set")


def check_pin(pin):
    require(digest(canonical(pin)) == PIN, "fixed control batch")
    members(pin)


def check_log(pin, raw):
    lines = raw.decode("utf-8-sig").splitlines()
    metrics = pin["trials"]["integration"]["metrics"]
    require(lines == [BATCH.name, *("checking "+k for k in (*NAMES, "tail")),
                      "verified "+pin["verified"]+" "+metrics], "integration completion")


def helpers(pin):
    """Check frozen source trees, production inputs, runtime and machine."""
    check_pin(pin)
    config = pin["config"]
    require(config["inputs"] == {x.name: a.lab.win.digest(x) for x in a.HERE.glob("*.py")}
            and config["predecessors"] == a.PINS, "film generator")
    require(canonical(a.prior("024")["plan"]) == canonical(e.config()), "streaming helpers")
    data = p.PUBLIC.read_bytes()
    require(digest(data) == p.PIN and canonical(json.loads(data)["plan"]) == canonical(b.config()),
            "detector or interval component changed")
    t.check_pin(a.prior("023"))
    host = pin["trials"]["integration"]["measurements"]
    require(host["logical_cpus"] == os.cpu_count() and host["cpu"] == os.environ["PROCESSOR_IDENTIFIER"]
            and config["runtime"] == a.lab.protocol()["runtime"], "host")


def check_outputs(book):
    pin = book["pin"]
    check_pin(pin)
    require(book["handles"].keys() == rig.CASES.keys() and set(book["media"]) == set(NAMES),
            "local evidence set")
    for k, handle in book["handles"].items():
        asset = pin["assets"][k]
        require(os.fstat(handle.fileno()).st_size == asset["bytes"]
                and t.capture.file_digest(handle) == asset["sha256"], "source changed")


def inputs(stack):
    for folder in (PUBLIC.parent, LOG.parent, BATCH):
        t.pin_dir(stack, folder)
    pin = json.loads(t.read_fixed(stack, PUBLIC, PIN))
    helpers(pin)
    trial = pin["trials"]["integration"]
    check_log(pin, t.read_fixed(stack, LOG, trial["log"]))
    require({f.name for f in BATCH.iterdir()} == {"plan.json", "truth.json", "metrics.json",
            "verified.json", *(rig.path(k) for k in rig.CASES)}, "batch output set")
    # Verify the sealed bytes first. The scoring process opens the labels
    # only after both block sizes have been recorded and sealed.
    for key in ("plan", "truth"):
        t.read_fixed(stack, BATCH/(key+".json"), pin[key])
    metrics = t.read_fixed(stack, BATCH/"metrics.json", trial["metrics"])
    require(metrics == canonical(trial["measurements"]), "integration resources")
    report = json.loads(t.read_fixed(stack, BATCH/"verified.json", pin["verified"]))
    require(report["media"].keys() == rig.CASES.keys() and report["eligible"] == list(NAMES)
            and all(report[k] == pin[k] for k in ("truth", "plan")), "verified films")
    handles, films = {}, {}
    for name, asset in pin["assets"].items():
        handle = stack.enter_context(files._file(BATCH/rig.path(name)))
        row = report["media"][name]
        require(row["sha256"] == asset["sha256"] and row["axis"]["eligible"] is asset["eligible"]
                and digest(canonical(row["axis"])) == asset["order_sha"]
                and digest(canonical(row["decoded"])) == asset["decoded_sha"], "frame proof")
        handles[name] = handle
        if name in NAMES:
            films[name] = {k: row[k] for k in ("sha256", "axis", "decoded", "probe_sha")}
    book = dict(pin=pin, handles=handles, media=films)
    check_outputs(book)
    return book
