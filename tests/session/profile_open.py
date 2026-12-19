"""Break down open_session on the verified synthetic MP4, outside the timed job."""
from copy import deepcopy
from pathlib import Path
import sys
from time import perf_counter_ns as now

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure
from experiments.exp015 import run as suite
from experiments.exp015.run import h, require
from rl_session import session, tools


_STAGES = {
    session.locked.__wrapped__.__code__: "tools",
    session._open_video.__wrapped__.__code__: "index",
    session.preview._profile.__code__: "profile",
    session.preview._fit.__code__: "fit",
    session.sound._scan.__code__: "audio",
}


def diagnose(source):
    # A generator emits a return event on yield. End tracing before closing
    # the stack, so the report covers entry only. Never replace media calls.
    spans = []
    calls = []
    current = []

    def record(frame, event, arg):
        code = frame.f_code
        stage = _STAGES.get(code)
        child = code is tools._Tools.run.__code__
        if stage is None and not child:
            return
        if event == "call":
            current.append((code, now()))
        elif event == "return":
            end = now()
            start_code, start = current.pop()
            require(start_code is code and start < end, "event order")
            if child:
                calls.append(dict(stage=_STAGES[current[-1][0]], start=start, end=end))
            else:
                spans.append(dict(stage=stage, start=start, end=end))

    require(sys.getprofile() is None, "existing profiler")
    sys.setprofile(record)
    try:
        began = now()
        with session.open_session(source, suite.SYNTHETIC, h.never) as active:
            elapsed = now() - began
            sys.setprofile(None)
            require(not current and len(active.index) == 240, "incomplete open")
    finally:
        sys.setprofile(None)
    for item in spans + calls:
        item["start"] -= began
        item["end"] -= began
    report = dict(elapsed_ns=elapsed, stages_ns=spans, probes_ns=calls)
    validate(report)
    return report


def validate(report):
    elapsed = report["elapsed_ns"]
    suite.timing([elapsed], 1, 0)
    phases = {}
    for name, expected in (("stages_ns", list(_STAGES.values())),
                           ("probes_ns", ["index", "index", "profile", "audio", "audio"])):
        values = report[name]
        require([item["stage"] for item in values] == expected, "phase coverage")
        last = 0
        for item in values:
            start, end, stage = item["start"], item["end"], item["stage"]
            require(type(start) is type(end) is int and last <= start < end <= elapsed, "span")
            last = end
            if name == "stages_ns":
                phases[stage] = (start, end)
            else:
                a, b = phases[stage]
                require(a <= start < end <= b, "probe outside phase")


def controls(row):
    changes = {
        "short_total": lambda r: r.update(elapsed_ns=r["stages_ns"][-1]["end"] - 1),
        "missing_audio": lambda r: r["stages_ns"].pop(),
        "overlap": lambda r: r["stages_ns"][1].update(start=r["stages_ns"][0]["start"]),
        "boolean": lambda r: r["stages_ns"][0].update(start=False),
        "wrong_stage": lambda r: r["probes_ns"][2].update(stage="audio"),
        "excess_end": lambda r: r["probes_ns"][-1].update(end=r["stages_ns"][-1]["end"] + 1),
        "wrong_parent": lambda r: r["probes_ns"][0].update(start=0),
    }
    for name, change in changes.items():
        damaged = deepcopy(row)
        change(damaged)
        try:
            validate(damaged)
        except ValueError:
            continue
        raise ValueError(name)
    validate(row)
    return list(changes)


def main():
    require(len(sys.argv) == 2, "supply the completed synthetic run ID")
    signed = measure.baseline()
    config = measure.config(signed)
    with suite.workspace(sys.argv[1]) as folder:
        plan = suite.load(folder / "plan.json")
        measure.verify_plan(plan, signed["fixture"])
        result = suite.load(folder / "result.json")
        require(result["stable"] is True and result["baseline"] == measure.PIN
                and suite.load(folder / "start.json")["config"] == config, "unrelated input")
        with h.files._file(folder / "input.mp4") as source:
            suite.confirm(source, plan)
            rows = [diagnose(source) for _ in range(3)]
            suite.confirm(source, plan)
        require(config == measure.config(signed), "changed input")
        proof = dict(run=folder.name, inputs=config, result=suite.digest(folder / "result.json"),
                     source=plan["sha256"], trials=rows, rejected=controls(rows[0]))
        with suite.workspace() as output:
            print(output.name, flush=True)
            print(suite.publish(output / "opening.json", proof), flush=True)
        for row in rows:
            print(row["elapsed_ns"], {p["stage"]: p["end"] - p["start"] for p in row["stages_ns"]})


if __name__ == "__main__":
    main()
