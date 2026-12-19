"""EXP-016. Isolate full FFprobe frame-table cost on five verified streams."""
from copy import deepcopy
from fractions import Fraction
import hashlib
import io
import os
from pathlib import Path
import sys
from time import perf_counter_ns as now

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp016 import run, test_scans
from experiments.exp016.run import h, measure, require, suite
from experiments.exp015 import fixture
from experiments.exp015.worker import key, verify_clip
from rl_session import session, tools
from rl_timeline import reader


ORDERS = ((None, 4, 8, 12, 16), (16, 12, 8, 4, None), (8, None, 16, 4, 12))
SCHEDULE = [(turn, n) for turn, order in enumerate(ORDERS, 1) for n in order]
SOURCE = suite.SYNTHETIC


def same(actual, expected, label):
    require(suite.encoded(actual) == suite.encoded(expected), label)


def command(threads):
    return ([] if threads is None else ["-threads", str(threads)]) + reader._SCAN


def expected_meta(original):
    return dict(codec_name="hevc" if original else "h264", index=0, start_pts=0,
                time_base="1/60000" if original else "1/120000",
                width=3840 if original else 1280, height=2160 if original else 720,
                nb_frames="240" if original else "120", duration_ts=240240)


def check_lines(raw, original):
    count, step, width, height = (240, 1001, 3840, 2160) if original else (120, 2002, 1280, 720)
    lines = raw.splitlines(keepends=True)
    require(len(lines) == count, "number of lines")
    separators = []
    for i, line in enumerate(lines):
        fields = (f"frame|stream_index=0|key_frame={int(i % 30 == 0)}|pts={i * step}"
                  f"|duration={step}|width={width}|height={height}").encode("ascii")
        require(line in (fields + b"\r\n", fields + b"|\r\n"), "raw fields")
        if line.endswith(b"|\r\n"):
            separators.append(i)
    return separators


def inspect(raw, meta, original, fingerprint, index):
    # Read every byte using the same bounded whole-line parser a second time.
    count, step = (240, 1001) if original else (120, 2002)
    require(len(index) == count and index.duration == Fraction(1001, 250 if original else 500),
            "duration")
    expected = list(range(0, count, 30))
    found = []
    rows = reader._rows(io.BytesIO(raw), meta)
    for i, (pts, anchor, duration) in zip(range(count), rows, strict=True):
        if anchor:
            found.append(i)
        target = key(fingerprint, i, original)
        require(pts == i * step and duration == step and index.key_at(i) == target,
                "frame interval")
        require(index.seek(index.elapsed(target)) == (index.key_at(i // 30 * 30), target),
                "seek pair")
    require(found == expected, "keyframes")
    return dict(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), frames=count,
                separators=check_lines(raw, original),
                anchors=found, last_pts=(count - 1) * step, tail=step)


def references(signed):
    calls = signed["calls"]
    views = [dict(identity=dict(sha256=SOURCE, bytes=signed["fixture"]["bytes"]),
                  rgb=calls["source"]["reference"] | calls["edges"]["reference"])]
    for clip in calls["clips"]:
        views.append(dict(identity={k: clip[k] for k in ("first", "bytes", "sha256", "audio", "mapped")},
                          rgb=clip["reads"]["reference"]))
    return views


def profile(stream, case, reference, tool, began, original):
    fingerprint = reference["identity"]["sha256"]
    require(not stream.writable() and suite.sha(stream) == fingerprint, "stream digest")
    same(case["identity"], reference["identity"], "identity")
    start = now()
    meta = tool.run("ffprobe.exe", reader._PROBE, stream, h.media._probe, h.never)
    case.update(meta=meta, probe_ns=now() - start, trials=[], raw={})
    by_thread = {}
    same(meta, expected_meta(original), "stream metadata")
    for turn, threads in SCHEDULE:
        args = command(threads)
        capture = test_scans.Capture()
        row = dict(turn=turn, threads=threads, args=args)
        case["trials"].append(row)
        start = now()
        try:
            index = tool.run("ffprobe.exe", args, stream,
                             lambda out: capture.parse(out, meta, fingerprint), h.never)
        finally:
            stop = now()
            row.update(start_ns=start - began, end_ns=stop - began, ns=stop - start)
            digest = hashlib.sha256(capture.data).hexdigest()
            row["raw_sha256"] = digest
            case["raw"].setdefault(digest, capture.data.decode("latin1"))
        require(capture.eof and capture.data == case["raw"][digest].encode("ascii"), "short scan")
        row["table"] = inspect(capture.data, meta, original, fingerprint, index)
        require(by_thread.setdefault(threads, digest) == digest, "unstable thread result")
    positions = sorted(int(n) for n in reference["rgb"])
    result = fixture.reference(stream, positions, meta["width"], meta["height"])
    case["rgb"] = {str(k): v for k, v in result.items()}
    same(case["rgb"], reference["rgb"], "RGB mismatch")
    require(suite.sha(stream) == fingerprint, "changed stream")


def execute(folder, plan, signed, record):
    refs = references(signed)
    scratch = folder / "scratch"
    scratch.mkdir()
    began = now()
    cases = record["cases"]
    with (h.files.pin(scratch), h.files._file(folder / "input.mp4") as source,
          tools.locked(h.never) as tool):
        suite.confirm(source, plan)
        cases.append(dict(identity=dict(sha256=SOURCE, bytes=plan["bytes"])))
        profile(source, cases[0], refs[0], tool, began, True)
        suite.confirm(source, plan)
        # Only the official session borrows the source during rendering. Each
        # output is already validated before we time extra read-only scans.
        with session.open_session(source, SOURCE, h.never) as opened:
            for i, first in enumerate(suite.WINDOWS, start=1):
                with opened.preview(key(SOURCE, first), key(SOURCE, first + 119), scratch) as window:
                    clip = window.clip
                    cases.append(dict(identity=verify_clip(clip, SOURCE, first)))
                    profile(clip.stream, cases[i], refs[i], tool, began, False)
                require(clip.stream.closed and not any(scratch.iterdir()), "release")
        suite.confirm(source, plan)
    scratch.rmdir()
    record.update(elapsed_ns=now() - began, residue=0)


def validate(data, wall_ns, refs):
    elapsed = data["elapsed_ns"]
    require(type(wall_ns) is type(elapsed) is int and 0 < elapsed <= wall_ns < measure.TIMEOUT,
            "elapsed")
    require(data["task"] == run.TASK and data["source"] == SOURCE and type(data["residue"]) is int
            and data["residue"] == 0 and len(data["cases"]) == len(refs) == 5, "cases")
    previous = 0
    summaries = []
    seen = {}
    for i, (case, ref) in enumerate(zip(data["cases"], refs, strict=True)):
        for k in ("identity", "rgb"):
            same(case[k], ref[k], k)
        same(case["meta"], expected_meta(i == 0), "metadata")
        probe = case["probe_ns"]
        require(type(probe) is int and probe > 0, "probe")
        tables = {}
        for digest, text in case["raw"].items():
            raw = text.encode("ascii")
            require(len(raw) <= 180 * 192 and hashlib.sha256(raw).hexdigest() == digest, "raw table")
            index = reader._timeline(io.BytesIO(raw), case["meta"], ref["identity"]["sha256"])
            tables[digest] = inspect(raw, case["meta"], i == 0, ref["identity"]["sha256"], index)
        by_thread = {}
        require(len(case["trials"]) == len(SCHEDULE), "trials")
        times = {str(n) if n else "default": [] for n in ORDERS[0]}
        previous += probe
        for row, (turn, n) in zip(case["trials"], SCHEDULE, strict=True):
            same([row["turn"], row["threads"], row["args"]], [turn, n, command(n)], "order")
            digest = row["raw_sha256"]
            require(digest in tables and by_thread.setdefault(n, digest) == digest, "thread result")
            same(row["table"], tables[digest], "table")
            start, end, ns = row["start_ns"], row["end_ns"], row["ns"]
            require(type(start) is type(end) is type(ns) is int
                    and previous <= start < end <= elapsed and end - start == ns, "scan time")
            times[str(n) if n else "default"].append(ns)
            previous = end
        for values in times.values():
            require(len(values) == 3, "turns")
        require(set(tables) == set(by_thread.values()), "table set")
        for option, digest in by_thread.items():
            stream_key = (ref["identity"]["sha256"], option)
            raw_text = case["raw"][digest]
            require(seen.setdefault(stream_key, raw_text) == raw_text, "inconsistent repeated stream")
        baseline = 8 if i == 0 else None
        identities = {str(n) if n else "default": k for n, k in by_thread.items()}
        equal = {name: digest == by_thread[baseline] for name, digest in identities.items()}
        summaries.append(dict(identity=ref["identity"], rgb_count=len(ref["rgb"]), tables=tables,
                              probe_ns=probe, decoder_threads=baseline, ns=times, hashes=identities,
                              byte_identical=equal, median_ns={k: sorted(v)[1] for k, v in times.items()}))
    all_equal = all(all(s["byte_identical"].values()) for s in summaries)
    return dict(scans=75, order=ORDERS, streams=summaries, elapsed_ns=elapsed,
                all_bytes_identical=all_equal, diagnostics_only=True)


def verify(data, plan, wall_ns):
    signed = measure.baseline()
    measure.verify_plan(plan, signed["fixture"])
    refs = references(signed)
    summary = validate(data, wall_ns, refs)
    def alter_raw(cases, transform):
        raw = cases[0]["raw"]
        digest = next(iter(raw))
        raw[digest] = transform(raw[digest])

    def change_trial(cases):
        case = cases[0]
        repeat = case["trials"][9]
        raw = case["raw"][repeat["raw_sha256"]].encode("ascii")
        first, rest = raw.split(b"\r\n", 1)
        alternate = first[:-1] if first.endswith(b"|") else first + b"|"
        changed = alternate + b"\r\n" + rest
        idx = reader._timeline(io.BytesIO(changed), case["meta"], SOURCE)
        table = inspect(changed, case["meta"], True, SOURCE, idx)
        case["raw"][table["sha256"]] = changed.decode("ascii")
        repeat.update(raw_sha256=table["sha256"], table=table)

    def change_window(cases, index, option):
        case = cases[index]
        for row in case["trials"]:
            if option != "all" and row["threads"] != option:
                continue
            raw = case["raw"][row["raw_sha256"]].encode("ascii")
            first, rest = raw.split(b"\r\n", 1)
            first = first[:-1] if first.endswith(b"|") else first + b"|"
            raw = first + b"\r\n" + rest
            fingerprint = case["identity"]["sha256"]
            idx = reader._timeline(io.BytesIO(raw), case["meta"], fingerprint)
            table = inspect(raw, case["meta"], False, fingerprint, idx)
            case["raw"][table["sha256"]] = raw.decode("ascii")
            row.update(raw_sha256=table["sha256"], table=table)
        case["raw"] = {t["raw_sha256"]: case["raw"][t["raw_sha256"]] for t in case["trials"]}

    controls = {
        "window": lambda c: c.pop(),
        "count": lambda c: c[0]["trials"].pop(),
        "order": lambda c: c[1]["trials"].reverse(),
        "argv": lambda c: c[0]["trials"][1]["args"].pop(),
        "boolean": lambda c: c[0]["trials"][0].update(ns=True),
        "overlap": lambda c: c[0]["trials"].__setitem__(1, c[0]["trials"][0] |
                       {k: c[0]["trials"][1][k] for k in ("args", "turn", "threads")}),
        "probe": lambda c: c[4].update(probe_ns=wall_ns),
        "table": lambda c: c[1]["trials"][2]["table"].update(sha256=SOURCE),
        "truncated": lambda c: alter_raw(c, lambda s: s[:100]),
        "missing_table": lambda c: c[0]["raw"].popitem(),
        "extra_table": lambda c: c[0]["raw"].update(c[1]["raw"]),
        "mixed_turn": change_trial,
        "separator": lambda c: c[0]["trials"][0]["table"].update(separators=[-1]),
        "rgb": lambda c: c[0]["rgb"].update({"0": SOURCE}),
        "swapped": lambda c: c[0].update(identity=c[2]["identity"]),
        "last": lambda c: c[0]["trials"][0]["table"].update(last_pts=239),
        "anchor": lambda c: c[3]["trials"][-1]["table"]["anchors"].pop(),
        "audio": lambda c: c[1]["identity"]["audio"].__setitem__(0, 1),
    }
    for index in (1, 4):
        for option in ("all", *ORDERS[0]):
            controls[f"window_{index}_{option}"] = (
                lambda c, k=index, n=option: change_window(c, k, n))
    for name, change in controls.items():
        bad = deepcopy(data)
        change(bad["cases"])
        try:
            validate(bad, wall_ns, refs)
        except (ValueError, h.media.IngestError) as exc:
            if name.startswith("window_"):
                require(str(exc) == "inconsistent repeated stream", "wrong rejection reason")
            continue
        raise ValueError("accepted " + name)
    raw = next(iter(data["cases"][0]["raw"].values())).encode("ascii")
    first, rest = raw.split(b"\r\n", 1)
    malformed = {
        "two_separators": first.rstrip(b"|") + b"||\r\n" + rest,
        "wrong_ending": first + b"\n" + rest,
        "missing_field": raw.replace(b"|width=3840", b"", 1),
        "wrong_pts": raw.replace(b"|pts=0|", b"|pts=1|", 1),
    }
    for name, damaged in malformed.items():
        try:
            check_lines(damaged, True)
        except ValueError:
            continue
        raise ValueError("accepted " + name)
    return dict(summary, rejected=[*controls, *malformed])


def main():
    require(len(sys.argv) == 2, "arguments")
    with suite.workspace(sys.argv[1]) as folder:
        record = dict(task=run.TASK, source=SOURCE, cases=[])
        try:
            require(os.environ.get("TEMP") == os.environ.get("TMP") == str(folder)
                    and {p.name for p in folder.iterdir()} == suite.FILES | {"samples.json"}, "job")
            before = run.config()
            same(suite.load(folder / "start.json")["config"], before, "configuration")
            plan = suite.load(folder / "plan.json")
            signed = measure.baseline()
            measure.verify_plan(plan, signed["fixture"])
            execute(folder, plan, signed, record)
            validate(record, measure.TIMEOUT - 1, references(signed))
            same(run.config(), before, "configuration changed")
            suite.publish(folder / "worker.json", record)
        except Exception as exc:
            trace = exc.__traceback__
            lines = []
            while trace:
                lines.append(trace.tb_lineno)
                trace = trace.tb_next
            record.update(error=type(exc).__name__, lines=lines)
            if isinstance(exc, h.media.IngestError):
                record.update(code=exc.code, hint=exc.hint)
            suite.publish(folder / "failure.json", record)
            raise


if __name__ == "__main__":
    main()
