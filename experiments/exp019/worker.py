"""EXP-019. Measure only the input-decoder option on signed synthetic windows."""
from copy import deepcopy
from fractions import Fraction
import hashlib
import os
from pathlib import Path
import sys
from time import perf_counter_ns as now

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp019 import run
from experiments.exp019.run import fixture, h, measure, require, suite
from experiments.exp016.worker import references, same
from experiments.exp015.worker import key, verify_clip
from rl_audio.window import Track, plan as audio_plan
from rl_clip import preview, sound, writer
from rl_preview.mapping import PreviewMap
from rl_session import tools
from rl_timeline import reader
from rl_timeline.index import Timeline


SOURCE = suite.SYNTHETIC
SIZE = (1280, 720)
ORDERS = ((None, 8), (8, None), (None, 8))
SCHEDULE = [(turn, slot, first, n) for turn, order in enumerate(ORDERS, 1)
            for slot, first in enumerate(suite.WINDOWS) for n in order]


def arguments(window, end, frames, size, threads):
    """Also used by the separate corrupted-packet control."""
    require(threads is None or (type(threads) is int and threads == 8), "input threads")
    args = preview._arguments(window, end, frames, size)
    position = args.index("-protocol_whitelist")
    require(args[position:position + len(h.media._INPUT)] == h.media._INPUT
            and args.count("-threads:v") == 1 and args.index("-threads:v") > args.index("-i")
            and args[args.index("-threads:v") + 1] == "1", "original command")
    if threads is not None:
        args[position:position] = ["-threads:v", str(threads)]
    return args


def _rgb(stream, ref, size):
    ordinals = sorted(int(k) for k in ref["rgb"])
    result = fixture.reference(stream, ordinals, *size)
    return {str(k): digest for k, digest in result.items()}


def _log(first):
    return h.expected_log([(first + n) * 1001 for n in range(120)])


def _scan(source, original, output, audio, stats, tool, ref, row):
    """Reopen the temporary stream, not a reconstructed copy of its timeline."""
    identity = preview._identity(output)
    require(not output.writable() and 0 < identity[-1] <= preview._MAX_OUTPUT, "private clip")
    fingerprint = suite.sha(output)
    row.update(sha256=fingerprint, bytes=identity[-1])
    require(fingerprint == ref["identity"]["sha256"] and identity[-1] == ref["identity"]["bytes"],
            "clip bytes")
    with reader._open_video(output, fingerprint, h.never, tool) as video:
        index = video.index
        require(preview._profile(output, index, h.never, output=True, tools=tool) == SIZE, "profile")
        mapping = PreviewMap(audio.source, index, audio.first, audio.last, fingerprint, stats)
        sound._verify(output, fingerprint, audio, h.never, tool.run)
        preview._confirm(source, original, SOURCE, h.never)
        preview._confirm(output, identity, fingerprint, h.never)
        output.seek(0)
        clip = preview.Clip(output, mapping, audio, fingerprint, index.duration)
        row["identity"] = verify_clip(clip, SOURCE, row["first"])
        same(row["identity"], ref["identity"], "mapped window")
    return identity


def _trial(source, original, scratch, tool, index, track, ref, row, epoch):
    first = row["first"]
    a, b = key(SOURCE, first), key(SOURCE, first + 119)
    frames, end = preview._interval(index, a, b)
    require((frames, end) == (120, (first + 120) * 1001), "source interval")
    audio = audio_plan(index, a, b, track)
    args = arguments(audio, end, frames, SIZE, row["threads"])
    row.update(args=args, start_ns=now() - epoch)
    with writer._encode(source, scratch, args, frames, h.never, tool.tool) as (output, stats):
        row["ready_ns"] = now() - epoch
        row["encode_ns"] = row["ready_ns"] - row["start_ns"]
        row.update(stats=stats.decode("ascii"), stats_sha256=hashlib.sha256(stats).hexdigest())
        require(stats == _log(first), "raw encoder log")
        generated = _scan(source, original, output, audio, stats, tool, ref, row)
        row["checked_ns"] = now() - epoch
        row["readback_ns"] = row["checked_ns"] - row["ready_ns"]
        row["rgb"] = _rgb(output, ref, SIZE)
        same(row["rgb"], ref["rgb"], "sequential preview")
        preview._confirm(output, generated, row["sha256"], h.never)
        row["reference_ns"] = now() - epoch
    require(output.closed and not any(scratch.iterdir()), "clip release")
    row.update(end_ns=now() - epoch, released=True)


def execute(folder, plan, signed, record):
    refs = references(signed)
    scratch = folder / "scratch"
    scratch.mkdir()
    epoch = now()
    with (h.files.pin(scratch), h.files._file(folder / "input.mp4") as source,
          tools.locked(h.never) as tool):
        suite.confirm(source, plan)
        original = preview._identity(source)
        record["source_rgb"] = _rgb(source, refs[0], (3840, 2160))
        same(record["source_rgb"], refs[0]["rgb"], "sequential source")
        with reader._open_video(source, SOURCE, h.never, tool, parallel=True) as video:
            index = video.index
            size = preview._profile(source, index, h.never, tools=tool)
            require(size == (3840, 2160) and preview._fit(*size) == SIZE, "source profile")
            track = sound._scan(source, SOURCE, h.never, tool.run)
            require(track == Track(SOURCE, 1, 48000, 1, 0, 192192), "source audio")
        record["prepared_ns"] = now() - epoch
        for turn, slot, first, n in SCHEDULE:
            row = dict(turn=turn, slot=slot, first=first, threads=n)
            record["trials"].append(row)
            try:
                _trial(source, original, scratch, tool, index, track, refs[slot + 1], row, epoch)
            except Exception:
                row["failed_ns"] = now() - epoch
                raise
        suite.confirm(source, plan)
    scratch.rmdir()
    record.update(elapsed_ns=now() - epoch, residue=0)


def _expected_args():
    # Construct the approved source grid without using the worker's actual input.
    index = Timeline(SOURCE, 0, Fraction(1, 60000), [(i * 1001, i % 30 == 0, 1001) for i in range(240)])
    track = Track(SOURCE, 1, 48000, 1, 0, 192192)
    expected = {}
    for first in set(suite.WINDOWS):
        audio = audio_plan(index, key(SOURCE, first), key(SOURCE, first + 119), track)
        base = preview._arguments(audio, (first + 120) * 1001, 120, SIZE)
        p = base.index("-protocol_whitelist")
        expected[first, None] = base
        expected[first, 8] = base[:p] + ["-threads:v", "8"] + base[p:]
    return expected


def validate(data, wall_ns, refs):
    require(type(data) is dict and set(data) == {"task", "source", "prepared_ns", "source_rgb",
                                               "trials", "elapsed_ns", "residue"}, "record fields")
    previous, elapsed = data["prepared_ns"], data["elapsed_ns"]
    require(type(previous) is type(elapsed) is type(wall_ns) is int
            and 0 < previous < elapsed <= wall_ns < measure.TIMEOUT, "elapsed")
    require(data["task"] == run.TASK and data["source"] == SOURCE and type(data["residue"]) is int
            and data["residue"] == 0 and len(refs) == 5, "job")
    same(data["source_rgb"], refs[0]["rgb"], "source samples")
    require(type(data["trials"]) is list and len(data["trials"]) == len(SCHEDULE) == 24, "trial count")
    expected = _expected_args()
    windows = [dict(identity=ref["identity"], rgb_count=len(ref["rgb"]),
                    stats_sha256=hashlib.sha256(_log(first)).hexdigest(),
                    encode_ns={"default": [], "8": []}, readback_ns={"default": [], "8": []})
               for first, ref in zip(suite.WINDOWS, refs[1:], strict=True)]
    for row, (turn, slot, first, n) in zip(data["trials"], SCHEDULE, strict=True):
        require(type(row) is dict and set(row) == {
            "turn", "slot", "first", "threads", "args", "start_ns", "ready_ns", "encode_ns",
            "checked_ns", "readback_ns", "reference_ns", "end_ns", "stats", "stats_sha256",
            "sha256", "bytes", "identity", "rgb", "released",
        }, "trial fields")
        same([row[k] for k in ("turn", "slot", "first", "threads")], [turn, slot, first, n], "order")
        same(row["args"], expected[first, n], "command")
        ref = refs[slot + 1]
        same(row["identity"], ref["identity"], "window")
        same([row["sha256"], row["bytes"]], [ref["identity"][k] for k in ("sha256", "bytes")],
             "output digest")
        same(row["rgb"], ref["rgb"], "preview samples")
        summary = windows[slot]
        require(row["stats"] == _log(first).decode("ascii") and row["stats_sha256"] == summary["stats_sha256"],
                "encoder log")
        times = [row[k] for k in ("start_ns", "ready_ns", "checked_ns", "reference_ns", "end_ns",
                                  "encode_ns", "readback_ns")]
        start, ready, checked, rgb, end, encoding, reading = times
        require(all(type(v) is int for v in times) and previous <= start < ready < checked < rgb < end <= elapsed
                and ready - start == encoding and checked - ready == reading, "trial timing")
        require(row["released"] is True, "unsuccessful trial")
        previous = end
        name = "default" if n is None else "8"
        summary["encode_ns"][name].append(encoding)
        summary["readback_ns"][name].append(reading)
    for window in windows:
        for field in ("encode_ns", "readback_ns"):
            values = window[field]
            require(all(len(v) == 3 for v in values.values()), "rounds")
            window["median_" + field] = {name: sorted(v)[1] for name, v in values.items()}
    return dict(encodes=len(SCHEDULE), order=ORDERS, windows=windows, elapsed_ns=elapsed,
                prepared_ns=data["prepared_ns"], source_rgb_count=len(refs[0]["rgb"]), diagnostics_only=True)


def verify(data, plan, wall_ns):
    signed = measure.baseline()
    measure.verify_plan(plan, signed["fixture"])
    refs = references(signed)
    summary = validate(data, wall_ns, refs)

    def alter_log(rows):
        # Change the last timestamp on all repeated first-window observations,
        # keeping the changing logs internally consistent and rehashed.
        for row in rows:
            if row["first"] == 0:
                text = row["stats"].replace("119119 119119 ", "119119 119120 ")
                require(text != row["stats"], "control setup")
                row.update(stats=text, stats_sha256=hashlib.sha256(text.encode("ascii")).hexdigest())

    def overlap(rows):
        rows[1].update({k: v for k, v in rows[0].items() if k.endswith("_ns")})

    controls = {
        "missing": lambda r: r.pop(),
        "sort": lambda r: r.reverse(),
        "round": lambda r: r[0].update(turn=True),
        "repeat_slot": lambda r: r[6].update(slot=0),
        "wrong_input": lambda r: r[1].update(args=r[0]["args"]),
        "wrong_output": lambda r: r[1]["args"].__setitem__(-1, "bad"),
        "wrong_window": lambda r: r[0].update(identity=r[2]["identity"]),
        "bytes": lambda r: r[0].update(bytes=True),
        "digest": lambda r: r[0].update(sha256=SOURCE),
        "audio": lambda r: r[0]["identity"]["audio"].__setitem__(0, False),
        "mapped": lambda r: r[0]["identity"].update(mapped=119),
        "repeat_log": alter_log,
        "stats": lambda r: r[1].update(stats=r[1]["stats"][:-1]),
        "stats_sha256": lambda r: r[1].update(stats_sha256=SOURCE),
        "image": lambda r: r[2]["rgb"].popitem(),
        "repeated_image": lambda r: r[7]["rgb"].update({"119": SOURCE}),
        "boolean": lambda r: r[0].update(encode_ns=True),
        "readback": lambda r: r[0].update(readback_ns=r[0]["readback_ns"] + 1),
        "overlap": overlap,
        "late": lambda r: r[-1].update(end_ns=wall_ns + 1),
        "unfinished": lambda r: r[0].update(released=1),
        "failed": lambda r: r[0].update(failed_ns=1),
    }
    record_controls = {
        "damaged_record": lambda d: d.update(error="ValueError"),
        "source_image": lambda d: d["source_rgb"].popitem(),
        "preparation": lambda d: d.update(prepared_ns=d["trials"][0]["ready_ns"]),
        "elapsed": lambda d: d.update(elapsed_ns=wall_ns + 1),
        "residue": lambda d: d.update(residue=False),
    }
    for name, change in (controls | record_controls).items():
        damaged = deepcopy(data)
        change(damaged["trials"] if name in controls else damaged)
        try:
            validate(damaged, wall_ns, refs)
        except ValueError:
            continue
        raise ValueError("accepted " + name)
    return dict(summary, rejected=[*controls, *record_controls])


def main():
    require(len(sys.argv) == 2, "arguments")
    with suite.workspace(sys.argv[1]) as folder:
        record = dict(task=run.TASK, source=SOURCE, trials=[])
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
            require(len(suite.encoded(record)) <= 1 << 20, "worker record size")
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
