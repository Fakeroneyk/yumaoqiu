"""EXP-020. Recompute the timing and identity checks from raw records."""
from copy import deepcopy
import hashlib

from experiments.exp020 import run
from experiments.exp020.run import h, measure, require, suite


MODES = ("original", "serial", "parallel")
ORDER = tuple((i + 1, mode) for i in range(3) for mode in MODES[i:] + MODES[:i])
_STAGES = ("tools", "index", "metadata", "encode", "readback")
_IDENTITY = ("first", "sha256", "bytes", "mapped", "audio")


def identities(signed):
    """Cross-check 017J output identities, 019 encoder logs and the fixed PTS grid."""
    path = run.ROOT / "docs/07-算法实验/EXP-019.json"
    require(suite.digest(path) == run.PINS[19], "encoder reference")
    windows = suite.load(path)["run"]["summary"]["windows"]
    refs = []
    for first, clip, window in zip(suite.WINDOWS, signed["calls"]["clips"], windows, strict=True):
        stats = h.expected_log([(first + i) * 1001 for i in range(120)])
        digest = hashlib.sha256(stats).hexdigest()
        identity = {k: clip[k] for k in _IDENTITY}
        require(suite.encoded(identity) == suite.encoded(window["identity"])
                and digest == window["stats_sha256"] and identity["first"] == first, "reference")
        refs.append(dict(identity, stats=stats.decode("ascii"), stats_sha256=digest))
    require(len(refs) == 4 and refs[0] == refs[3], "windows")
    return refs


def _fields(row, names):
    require(type(row) is dict and row.keys() == set(names), "record fields")


def _clock(row, names):
    values = [row[name] for name in names]
    require(all(type(t) is int and t > 0 for t in values), "clock")
    return values


def _reads_cost(reads):
    _fields(reads, ("sha256", "size", "order", "rounds", "reference", "reference_ns"))
    require(type(reads["rounds"]) is list, "rounds")
    for row in reads["rounds"]:
        expected = {"ns", "rgb"}
        if len(reads["order"]) == 30:
            expected.add("summary")
        _fields(row, expected)
    # measure.validate has already compared every frame, time, round and summary.
    return reads["reference_ns"] + sum(sum(r["ns"]) for r in reads["rounds"])


def _full(row, plan, signed, refs, wall_ns):
    _fields(row, ("sha256", "clips", "session_ns", "first_delivery_ns", "source",
                  "edges", "session_cleanup_ns", "elapsed_ns", "residue"))
    require(type(row["clips"]) is list, "full windows")
    summary = measure.validate(row, plan, signed, wall_ns)
    previous = row["session_ns"]
    for i, (clip, ref) in enumerate(zip(row["clips"], refs, strict=True)):
        _fields(clip, (*ref, "begin", "ready", "end", "ready_ns", "validation_ns", "cleanup_ns", "reads"))
        require(suite.encoded({k: clip[k] for k in ref}) == suite.encoded(ref), "full clip")
        begin, ready, end = _clock(clip, ("begin", "ready", "end"))
        require(previous <= begin < ready < end <= row["elapsed_ns"]
                and ready - begin == clip["ready_ns"], "full window clock")
        require(i or (previous == begin and ready == row["first_delivery_ns"]), "first gap")
        after = clip["validation_ns"] + _reads_cost(clip["reads"]) + clip["cleanup_ns"]
        require(ready + after <= end, "window accounting")
        previous = end
    remaining = row["session_cleanup_ns"] + _reads_cost(row["source"]) + _reads_cost(row["edges"])
    require(previous + remaining <= row["elapsed_ns"], "source accounting")
    return summary


def _stages(rows, mode, begin, opened, ready):
    names = () if mode == "original" else _STAGES
    require(type(rows) is list and len(rows) == len(names), "stage count")
    previous = begin
    durations = {}
    for i, (name, item) in enumerate(zip(names, rows, strict=True)):
        require(type(item) is list and len(item) == 3 and item[0] == name, "stage order")
        _, start, stop = item
        lower, upper = (begin, opened) if i < 3 else (opened, ready)
        require(type(start) is type(stop) is int and max(lower, previous) <= start < stop <= upper,
                "stage clock")
        durations[name] = stop - start
        previous = stop
    return durations


def _diagnostics(rows, ref, previous, elapsed):
    require(type(rows) is list and len(rows) == len(ORDER) == 9, "diagnostics")
    measured = []
    for row, (turn, mode) in zip(rows, ORDER, strict=True):
        _fields(row, ("turn", "mode", "begin", "opened", "ready", "checked", "end", "clip",
                      "session_ns", "generation_ns", "first_delivery_ns", "stages"))
        require(type(row["turn"]) is int and row["turn"] == turn and row["mode"] == mode, "order")
        require(suite.encoded(row["clip"]) == suite.encoded(ref), "diagnostic clip")
        begin, opened, ready, checked, end = _clock(row, ("begin", "opened", "ready", "checked", "end"))
        opening, window, first = _clock(row, ("session_ns", "generation_ns", "first_delivery_ns"))
        require(previous <= begin < opened < ready < checked < end <= elapsed
                and opened - begin == opening and ready - opened == window
                and ready - begin == first, "diagnostic clock")
        stages = _stages(row["stages"], mode, begin, opened, ready)
        measured.append(dict(turn=turn, mode=mode, session_ns=opening, generation_ns=window,
                             first_delivery_ns=first, first_delivery_ok=first <= measure.LIMIT,
                             generation_ok=window <= measure.LIMIT, stages_ns=stages))
        previous = end
    return measured


def validate(data, plan, signed, refs, wall_ns):
    _fields(data, ("task", "main", "diagnostics", "elapsed_ns", "residue"))
    require(data["task"] == run.TASK and type(data["residue"]) is int and data["residue"] == 0,
            "job identity")
    elapsed = data["elapsed_ns"]
    require(type(elapsed) is type(wall_ns) is int and 0 < elapsed <= wall_ns < measure.TIMEOUT,
            "job duration")
    main = _full(data["main"], plan, signed, refs, elapsed)
    trials = _diagnostics(data["diagnostics"], refs[0], main["elapsed_ns"], elapsed)
    medians = {mode: sorted(r["first_delivery_ns"] for r in trials if r["mode"] == mode)[1]
               for mode in MODES}
    reads = data["main"]

    def count(series):
        return sum(len(row["rgb"]) for row in series["rounds"])

    pictures = dict(preview=sum(count(c["reads"]) for c in reads["clips"]),
                    source=count(reads["source"]) + count(reads["edges"]))
    require(pictures == {"preview": 66, "source": 64}, "picture count")
    return dict(main=main, reads=pictures, diagnostics=trials, median_first_ns=medians,
                elapsed_ns=elapsed, diagnostics_only=True)


def verify(data, plan, wall_ns):
    signed = measure.baseline()
    refs = identities(signed)
    summary = validate(data, plan, signed, refs, wall_ns)
    summary["rejected_017k"] = measure.negative_controls(data["main"], plan, signed, wall_ns)

    def altered_log(row):
        text = row["stats"].replace("119119 119119 ", "119119 119120 ")
        require(text != row["stats"], "control setup")
        row.update(stats=text, stats_sha256=hashlib.sha256(text.encode("ascii")).hexdigest())

    def gap(row):
        row["session_ns"] -= 1
        row["first_delivery_ns"] -= 1

    controls = {
        "missing": lambda r: r.pop(),
        "order": lambda r: r.reverse(),
        "turn": lambda r: r[0].update(turn=True),
        "condition": lambda r: r[2].update(mode="serial"),
        "clip": lambda r: r[1]["clip"].update(first=False),
        "mapped": lambda r: r[2]["clip"].update(mapped=119),
        "audio": lambda r: r[3]["clip"]["audio"].pop(),
        "log": lambda r: altered_log(r[4]["clip"]),
        "hash": lambda r: r[5]["clip"].update(sha256=suite.SYNTHETIC),
        "overlap": lambda r: r[2].update(begin=r[1]["begin"]),
        "late": lambda r: r[-1].update(end=wall_ns + 1),
        "bool": lambda r: r[0].update(session_ns=True),
        "first": lambda r: r[6].update(first_delivery_ns=r[6]["generation_ns"]),
        "unchecked": lambda r: r[2].update(checked=r[2]["ready"]),
        "failed": lambda r: r[3].update(failed=r[3]["end"]),
        "missing_stage": lambda r: r[1]["stages"].pop(),
        "extra_stage": lambda r: r[0].update(stages=r[1]["stages"]),
        "swap_stages": lambda r: r[4]["stages"].reverse(),
        "stage_bool": lambda r: r[2]["stages"][0].__setitem__(1, True),
        "stage_late": lambda r: r[3]["stages"][2].__setitem__(2, r[3]["ready"]),
        "stage_early": lambda r: r[1]["stages"][3].__setitem__(1, r[1]["opened"] - 1),
        "stage_overlap": lambda r: r[2]["stages"][1].__setitem__(1, r[2]["stages"][0][1]),
    }
    job_controls = {
        "first_gap": lambda d: gap(d["main"]),
        "repeat_log": lambda d: altered_log(d["main"]["clips"][-1]),
        "window_clock": lambda d: d["main"]["clips"][2].update(ready=True),
        "window_overlap": lambda d: d["main"]["clips"][0].update(end=d["main"]["elapsed_ns"]),
        "short_job": lambda d: d.update(elapsed_ns=d["main"]["elapsed_ns"]),
        "job_late": lambda d: d.update(elapsed_ns=wall_ns + 1),
        "residue": lambda d: d.update(residue=False),
    }
    for name, change in (controls | job_controls).items():
        damaged = deepcopy(data)
        change(damaged["diagnostics"] if name in controls else damaged)
        try:
            validate(damaged, plan, signed, refs, wall_ns)
        except ValueError:
            continue
        raise ValueError("accepted " + name)
    return dict(summary, rejected=[*controls, *job_controls])
