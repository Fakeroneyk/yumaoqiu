"""EXP-018. Measure full reads of the installed, pinned tools. Do not execute them."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
import signal
import sys
import tempfile
import threading
from time import perf_counter_ns as now, process_time_ns

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/session"))
import measure
from experiments.exp015 import run as suite
from experiments.exp015.run import h, require
from experiments.exp018 import verify_tools as pair
from rl_session import tools


AREA = ROOT / ".local/exp018"
REF = ROOT / "docs/06-测试与验收/M1-预览会话集成.json"
PIN = "eecc82877bdbb102f4449c34b8256d298d0b202ca37c62e22e5575f64516f29d"
SIZES = {"ffprobe.exe": 223869440, "ffmpeg.exe": 224073216}
MODES = ("original", "serial", "parallel")
ORDER = MODES + MODES[1:] + MODES[:1] + MODES[2:] + MODES[:2]


def config():
    require(suite.digest(REF) == PIN, "017K reference")
    record = measure.config(measure.baseline())
    require(suite.encoded(record) == suite.encoded(suite.load(REF)["report"]["config"]), "017K setup")
    require(tuple(record["tools"][k] for k in pair.NAMES) == pair.PINS, "pins")
    require(all((h.media._BIN / name).stat().st_size == n for name, n in SIZES.items()), "file sizes")
    for path in (REF, *sorted((ROOT / "experiments/exp018").glob("*.py"))):
        record["inputs"][path.relative_to(ROOT).as_posix()] = suite.digest(path)
    record.update(task="017L-l04", sizes=SIZES.copy(), conditions=list(ORDER))
    return record


@contextmanager
def workspace():
    h.files.require_local(AREA)
    with ExitStack() as stack:
        for folder in (*reversed(AREA.parents), AREA):
            if folder == Path(AREA.anchor):
                continue
            if folder in (AREA.parent, AREA):
                folder.mkdir(exist_ok=True)
            stack.enter_context(h.files.pin(folder))
        folder = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(h.files.pin(folder))
        print(folder.name, flush=True)
        yield folder


@contextmanager
def _defer_interrupt():
    """Exclusive CLI only. Never interrupt the native thread submission gap."""
    require(threading.current_thread() is threading.main_thread()
            and threading.active_count() == 1
            and signal.getsignal(signal.SIGINT) is signal.default_int_handler, "interrupt policy")
    interrupted = False

    def defer(signum, frame):
        nonlocal interrupted
        interrupted = True

    previous = signal.signal(signal.SIGINT, defer)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)
    if interrupted:
        raise KeyboardInterrupt


def _trial(mode, epoch):
    context = (tools.locked(h.never) if mode == "original"
               else pair.prepared(h.never, parallel=mode == "parallel"))
    cpu = process_time_ns()
    begin = now()
    with context as result:
        ready = now()
    end = now()
    cpu = process_time_ns() - cpu
    workers = []
    if mode == "original":
        require(not result._executables, "retained original tool")
    else:
        for reading in result:
            row = asdict(reading)
            row.update(start=reading.start - epoch, end=reading.end - epoch)
            workers.append(row)
    return dict(mode=mode, begin=begin - epoch, ready=ready - epoch,
                end=end - epoch, cpu_ns=cpu, workers=workers)


def verify(trials, elapsed):
    require(type(elapsed) is int and 0 < elapsed < 600_000_000_000, "clock")
    require(type(trials) is list and len(trials) == len(ORDER), "trial count")
    last = 0
    by_mode = {mode: [] for mode in MODES}
    overlaps = []
    for trial, mode in zip(trials, ORDER, strict=True):
        require(trial["mode"] == mode, "order")
        a, b, c, cpu = (trial[k] for k in ("begin", "ready", "end", "cpu_ns"))
        concurrency = 3 if mode == "parallel" else 1
        require(all(type(t) is int for t in (a, b, c, cpu)) and last <= a < b < c <= elapsed
                and 0 < cpu <= concurrency * (c - a) + 50_000_000, "parent time")
        last = c
        by_mode[mode].append(b - a)
        rows = trial["workers"]
        require(type(rows) is list and len(rows) == (0 if mode == "original" else 2), "worker count")
        if mode == "original":
            continue
        for row, name, expected in zip(rows, pair.NAMES, pair.PINS, strict=True):
            require(type(row["size"]) is int and row["size"] == SIZES[name]
                    and row["sha256"] == expected, "tool contents")
            start, end, used = (row[k] for k in ("start", "end", "cpu_ns"))
            require(all(type(t) is int for t in (start, end, used)) and a <= start < end <= b
                    and 0 < used <= end - start + 32_000_000, "worker time")
        left, right = rows
        reader_cpu = sum(r["cpu_ns"] for r in rows)
        require(reader_cpu <= cpu + 64_000_000, "cpu accounting")
        if mode == "serial":
            require(left["end"] <= right["start"], "serial overlap")
        else:
            require(cpu <= reader_cpu + (c - a) + 64_000_000, "owner cpu")
            overlaps.append(max(0, min(r["end"] for r in rows) - max(r["start"] for r in rows)))
    return dict(entry_ns=by_mode, median_ns={k: sorted(v)[1] for k, v in by_mode.items()},
                overlap_ns=overlaps, all_overlapped=all(n > 0 for n in overlaps))


def controls(trials, elapsed):
    changes = {
        "missing": lambda r: r.pop(),
        "order": lambda r: r[0].update(mode="parallel"),
        "parent_bool": lambda r: r[0].update(begin=False),
        "empty": lambda r: r[1].update(ready=r[1]["begin"]),
        "prior": lambda r: r[1].update(begin=r[0]["begin"]),
        "late": lambda r: r[-1].update(end=elapsed + 1),
        "parent_cpu": lambda r: r[0].update(cpu_ns=0),
        "too_many": lambda r: r[0].update(workers=r[1]["workers"]),
        "worker": lambda r: r[2]["workers"].pop(),
        "identity": lambda r: r[2]["workers"].reverse(),
        "size": lambda r: r[2]["workers"][0].update(size=0),
        "hash": lambda r: r[2]["workers"][1].update(sha256="a" * 64),
        "outside": lambda r: r[2]["workers"][0].update(start=r[2]["begin"] - 1),
        "worker_bool": lambda r: r[1]["workers"][1].update(cpu_ns=True),
        "worker_zero": lambda r: r[1]["workers"][1].update(end=r[1]["workers"][1]["start"]),
        "worker_cpu": lambda r: r[2]["workers"][0].update(cpu_ns=elapsed + 100_000_000),
        "serial_overlap": lambda r: r[1]["workers"][1].update(start=r[1]["workers"][0]["start"]),
    }
    for i, item in enumerate(trials):
        if item["mode"] != "parallel":
            changes["double_" + str(i)] = lambda r, n=i: r[n].update(
                cpu_ns=2 * (r[n]["end"] - r[n]["begin"]))
        else:
            changes["owner_" + str(i)] = lambda r, n=i: r[n].update(
                cpu_ns=sum(w["cpu_ns"] for w in r[n]["workers"])
                + r[n]["end"] - r[n]["begin"] + 64_000_001)
    for label, change in changes.items():
        items = deepcopy(trials)
        change(items)
        try:
            verify(items, elapsed)
        except ValueError:
            continue
        raise ValueError("missed " + label)
    return list(changes)


def main():
    require(len(sys.argv) == 1, "no arguments")
    with workspace() as folder:
        report = dict(task="017L-l04", passed=False, trials=[])
        try:
            report["config"] = config()
            require(threading.active_count() == 1, "initial threads")
            epoch = now()
            for mode in ORDER:
                with _defer_interrupt():
                    report["trials"].append(_trial(mode, epoch))
                require(threading.active_count() == 1, "unjoined threads")
            length = report["elapsed_ns"] = now() - epoch
            report["summary"] = verify(report["trials"], length)
            report["controls"] = controls(report["trials"], length)
            report["stable"] = suite.encoded(report["config"]) == suite.encoded(config())
            require(report["stable"] and not list(folder.iterdir()), "environment")
            report["passed"] = True
        except (Exception, KeyboardInterrupt) as error:
            report["failure"] = type(error).__name__
            raise
        finally:
            print("result", suite.publish(folder / "result.json", report), flush=True)


if __name__ == "__main__":
    main()
