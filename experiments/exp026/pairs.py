"""Independent pixel controls. Keep truth and source identifiers in the parent."""
from collections import Counter
import json
import os
import struct
import subprocess
from time import perf_counter_ns

import controls
import holdout
from receipts import b, canonical, digest, media, p, require, t


CENSUS = dict(appearance=24, motion=28, cut=8, lines=4, occlusion=4, textureless=4)


HOLDOUT = dict(appearance=8, motion=8, cut=8, lines=8)


def prepare(cancel):
    pixels, truth = bytearray(), {}
    for prefix, source, census in [("dev", controls, CENSUS), ("holdout", holdout, HOLDOUT)]:
        labels = Counter()
        for case in source.cases():
            label = append(pixels, truth, prefix, case, cancel)
            labels[label] += 1
        require(labels == census, "control groups")
    return truth, pixels


def append(pixels, truth, prefix, case, cancel):
    key, x, y, label = case
    key = prefix+"-"+key
    media._stop(cancel)
    require(key not in truth, "duplicate control")
    h, w = x.shape[:2]
    truth[key] = [label, w, h, digest(x), digest(y)]
    pixels.extend(struct.pack(">HH", w, h))
    pixels.extend(memoryview(x).cast("B"))
    pixels.extend(memoryview(y).cast("B"))
    return label


def observe(folder, pixels):
    with p.watch.owned(subprocess.Popen([*p.WORK, "pairs"], stdin=subprocess.PIPE,
                       stdout=subprocess.PIPE, cwd=folder, close_fds=True,
                       creationflags=subprocess.CREATE_NO_WINDOW,
                       env={"SystemRoot": os.environ["SystemRoot"], "OPENBLAS_NUM_THREADS": "1"})) as proc:
        raw, _ = proc.communicate(pixels, timeout=90)
        require(proc.returncode == 0, "control comparison")
        return raw


def review(truth, raw):
    records = [json.loads(line) for line in raw.splitlines()]
    require(raw == b"".join(map(canonical, records)), "control encoding")
    rows = {}
    for (key, value), reply in zip(truth.items(), records, strict=True):
        label, *identity = value
        require(type(reply) is list and canonical(reply[:-1]) == canonical(identity), "control pixels")
        obs = reply[-1]
        p.sampling.check(obs)
        rows[key] = [label, obs["kind"], obs["reason"]]
    return rows


def trial(stack, target, cancel):
    with t.a.lab_job() as job:
        start = perf_counter_ns()
        truth, pixels = prepare(cancel)
        # Keep the checked order, independent of JSON object key sorting.
        proof = b.write(stack, target/"controls.json", canonical(list(truth.items())))
        media._stop(cancel)
        raw = observe(target/"worker", pixels)
        stamp = b.write(stack, target/"pairs.jsonl", raw)
        usage = b.usage(job, start, {"detector": 1})
    return dict(truth=proof, output=stamp), usage


def unblind(stack, target, pins):
    data = t.read_fixed(stack, target/"controls.json", pins["truth"])
    records = json.loads(data)
    require(canonical(records) == data and len(records) == len(dict(records))
            == sum(CENSUS.values())+sum(HOLDOUT.values()),
            "control sequence")
    return review(dict(records), t.read_fixed(stack, target/"pairs.jsonl", pins["output"]))
