"""EXP-021. Recompute every reported duration from the original session records."""
from copy import deepcopy
import hashlib

from experiments.exp021.run import ORDERS, LENGTHS, TASK, discover, h, require, measure, suite, same
from experiments.exp021 import meter
from experiments.exp020.verify import identities


def _fields(row, names):
    require(type(row) is dict and row.keys() == set(names.split()), "record fields")


def _times(row, names):
    values = [row[key] for key in names.split()]
    require(all(type(t) is int and 0 < t < 2**63 for t in values), "clock")
    return values


def _read(row, digest, order, rgb, limit):
    _fields(row, "sha256 size order rounds")
    size = [1280, 720] if limit == 150 or len(order) == 2 else [3840, 2160]
    require(row["sha256"] == digest and same(row["size"], size)
            and same(row["order"], list(order)), "position or frame size")
    runs = row["rounds"]
    require(type(runs) is list and len(runs) == (2 if limit else 1), "read count")
    expected = [rgb[str(i)] for i in order]
    cost, p95 = 0, []
    for run in runs:
        _fields(run, "ns rgb summary" if limit else "ns rgb")
        require(run["rgb"] == expected, "sequential reference")
        stats = suite.timing(run["ns"], len(order), limit)
        cost += sum(run["ns"])
        if limit:
            require(same(run["summary"], stats), "read statistics")
            p95.append(stats["p95_ns"])
    return cost, p95


def _identity(row, first):
    _fields(row, "sha256 bytes first mapped audio stats stats_sha256")
    suite.check_sha(row["sha256"])
    require(type(row["bytes"]) is int and 0 < row["bytes"] <= 64 << 20, "output length")
    stats = h.expected_log([(first + i) * 1001 for i in range(120)])
    require(row["stats"] == stats.decode("ascii")
            and row["stats_sha256"] == hashlib.sha256(stats).hexdigest(), "encoder PTS")
    require(same([row["first"], row["mapped"], row["audio"]],
                 [first, 120, [first * 4004 // 5, 96096]]), "mapping and sound")


def _session(row, n, diag, refs, short):
    base = "frames sha256 diagnostic begin opened clips cleanup closed end "
    _fields(row, base + ("spans" if diag else "source edges reference_ns rgb"))
    ref = refs[str(n)]
    fingerprint = ref["expected"]["sha256"]
    require(type(row["frames"]) is int and row["frames"] == n and row["diagnostic"] is diag
            and row["sha256"] == fingerprint, "session order")
    began, opened, cleanup, closed, end = _times(row, "begin opened cleanup closed end")
    require(began < opened < cleanup < closed < end and end - began < measure.TIMEOUT,
            "session clock")
    clips, previous, intervals = row["clips"], opened, [[began, opened]]
    require(type(clips) is list and len(clips) == 4, "window count")
    for i, first in enumerate(discover.windows(n)):
        clip = clips[i]
        _fields(clip, "begin ready validated cleanup end identity" + ("" if diag else " rgb reads"))
        start, ready, checked, returned, released = _times(clip, "begin ready validated cleanup end")
        require(previous <= start < ready < checked <= returned < released <= cleanup
                and (i or start == opened), "window clock")
        previous = released
        intervals.append([start, ready])
        identity = clip["identity"]
        _identity(identity, first)
        if n == 240:
            require(same(identity, short[i]), "017J clip")
        if not diag:
            rgb = clip["rgb"]
            order = suite.ORDER if i == 1 else (0, 119)
            require(type(rgb) is dict and set(rgb) == set(map(str, order)), "reference size")
            for value in rgb.values():
                suite.check_sha(value)
            cost, p95 = _read(clip["reads"], identity["sha256"], order, rgb, 150 if i == 1 else 0)
            require(cost <= returned - checked, "preview cost")
            if i == 1:
                preview = p95
    require(same(clips[0]["identity"], clips[3]["identity"]), "return identity")
    if diag:
        return dict(frames=n, stages=meter.verify(row["spans"], intervals))
    require(clips[0]["rgb"] == clips[3]["rgb"] and row["rgb"] == ref["rgb"], "reference")
    if n == 240:
        signed = measure.baseline()["calls"]
        require(all(c["rgb"] == s["reads"]["reference"] for c, s in
                    zip(clips, signed["clips"], strict=True)), "017J preview images")
    middle, edges = discover.positions(n)
    cost, original = _read(row["source"], fingerprint, middle, ref["rgb"], 750)
    extra, _ = _read(row["edges"], fingerprint, edges, ref["rgb"], 0)
    reference, = _times(row, "reference_ns")
    require(cost + extra <= cleanup - previous and reference <= end - closed, "source cost")
    generation = [b - a for a, b in intervals[1:]]
    first_ns = clips[0]["ready"] - began
    return dict(frames=n, session_ns=opened - began, generation_ns=generation,
                first_delivery_ns=first_ns, first_delivery_ok=first_ns <= measure.LIMIT,
                generation_ok=[t <= measure.LIMIT for t in generation],
                preview_p95_ns=preview, source_p95_ns=original,
                preview_ok=[t <= 150 * suite.NS for t in preview],
                source_ok=[t <= 750 * suite.NS for t in original])


def _identities(row):
    return [c["identity"] for c in row["clips"]]


def batch(data, refs, turn, wall_ns):
    _fields(data, "task turn sessions residue start")
    suite.check_sha(data['start'])
    require(type(turn) is int and 0 <= turn < 3 and type(wall_ns) is int
            and 0 < wall_ns < measure.TIMEOUT, "job")
    require(data["task"] == TASK and type(data["turn"]) is int and data["turn"] == turn
            and type(data["residue"]) is int and data["residue"] == 0, "batch")
    rows = data["sessions"]
    require(type(rows) is list and len(rows) == 4, "sessions")
    short = identities(measure.baseline())
    order = ORDERS[turn]
    values = [_session(rows[i], n, i == 3, refs, short)
              for i, n in enumerate((*order, order[0]))]
    require(all(a["end"] <= b["begin"] for a, b in zip(rows, rows[1:]))
            and rows[-1]["end"] - rows[0]["begin"] <= wall_ns, "overlap or wall time")
    require(same(_identities(rows[0]), _identities(rows[-1])), "diagnostic output changed")
    return dict(timed=values[:3], diagnostic=values[3])


def observed(data, start, bounds, wall, previous=0):
    require(type(bounds) is list and len(bounds) == 2
            and all(type(x) is int and 0 < x < 2**63 for x in bounds)
            and type(wall) is int and 0 < wall < measure.TIMEOUT, "observation bounds")
    lower, upper = bounds
    require(previous <= lower and wall <= upper - lower, "observation overlap")
    require(data["start"] == start, "different launch record")
    first = data["sessions"][0]["begin"]
    last = data["sessions"][-1]["end"]
    require(type(first) is type(last) is int and lower <= first < last <= upper,
            "sessions outside observed job")
    return upper


def series(batches, rounds, refs):
    require(len(batches) == len(rounds) == 3, "three trials")
    images, summaries = {}, {str(n): [] for n in LENGTHS}
    previous = 0
    for turn, (data, result) in enumerate(zip(batches, rounds, strict=True)):
        digest = hashlib.sha256(suite.encoded(data)).hexdigest()
        require(type(result["turn"]) is int and turn == result["turn"]
                and digest == result["records"]["worker.json"], "trial digest")
        previous = observed(data, result['records']['start.json'], result['bounds'],
                            result['observer']['wall_ns'], previous)
        summary = batch(data, refs, turn, result["observer"]["wall_ns"])
        require(same(summary, result["summary"]), "trial result")
        for row, record in zip(data["sessions"][:3], summary["timed"], strict=True):
            n = row["frames"]
            identity = [_identities(row), [c["rgb"] for c in row["clips"]]]
            require(same(images.setdefault(n, identity), identity), "output changed across trials")
            summaries[str(n)].append(record)
    values = {}
    for n, records in summaries.items():
        require(len(records) == 3, "missing length")
        first = [r["first_delivery_ns"] for r in records]
        generation = [r["generation_ns"] for r in records]
        values[n] = dict(median_first_ns=sorted(first)[1],
                         first_within_limit=sum(r["first_delivery_ok"] for r in records),
                         median_session_ns=sorted(r["session_ns"] for r in records)[1],
                         median_generation_ns=[sorted(x)[1] for x in zip(*generation, strict=True)],
                         output_sha256=[item["sha256"] for item in images[int(n)][0]])
    return values


def controls(data, refs, turn, wall):
    # Mutate the current job, not an invented faster run.
    changes = {
        "order": lambda rows: rows.reverse(),
        "boolean_clock": lambda rows: rows[0].update(opened=True),
        "gap": lambda rows: rows[1]["clips"][0].update(begin=rows[1]["opened"] + 1),
        "missing": lambda rows: rows[1]["clips"].pop(),
        "overlap": lambda rows: rows[2].update(begin=rows[1]["begin"]),
        "source": lambda rows: rows[1].update(sha256=rows[0]["sha256"]),
        "count": lambda rows: rows[1]["clips"][1]["identity"].update(mapped=119),
        "audio": lambda rows: rows[2]["clips"][0]["identity"].update(audio=[1, 96096]),
        "log": lambda rows: rows[0]["clips"][2]["identity"].update(stats=""),
        "return": lambda rows: rows[0]["clips"][3]["identity"].update(sha256="0" * 64),
        "frame": lambda rows: rows[2]["source"]["rounds"][0]["rgb"].reverse(),
        "p95": lambda rows: rows[0]["source"]["rounds"][0]["summary"].update(p95_ns=0),
        "few": lambda rows: rows[1]["clips"][1]["reads"]["rounds"].pop(),
        "boolean_sample": lambda rows: rows[0]["edges"]["rounds"][0]["ns"].__setitem__(0, True),
        "diagnostic": lambda rows: rows[-1]["clips"][1]["identity"].update(sha256="0" * 64),
        "last_digest": lambda rows: rows[-1]["spans"].pop(),
        "extra_span": lambda rows: rows[-1]["spans"].append(rows[-1]["spans"][0]),
        "span_order": lambda rows: rows[-1]["spans"].reverse(),
    }
    for name, change in changes.items():
        bad = deepcopy(data)
        change(bad["sessions"])
        try:
            batch(bad, refs, turn, wall)
        except ValueError:
            continue
        raise ValueError("control accepted: " + name)
    return list(changes)
