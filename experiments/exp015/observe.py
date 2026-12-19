"""EXP-015 j02. Sample a single private Windows job, never the system process list."""
import _winapi as win
from contextlib import ExitStack
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = ROOT / ".local/exp015"
PERIOD_MS = 20
_FLAGS = ("-I", "-B", "-X", "utf8", "-W", "error")
_CASES = ("normal", "nonzero", "timeout", "orphan")
_INPUTS = {"start.json", "input.mp4", "plan.json"}

# Both tools add their own directory to sys.path on import. Keep those
# changes local and check the origins of their unqualified dependencies.
_previous = sys.path[:]
try:
    sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "src/core")]
    import observe_offline as offline
    import rl_files as files
    for _name in ("observe_offline", "measure_startup", "bundle_check", "rl_files"):
        _directory = "src/core" if _name == "rl_files" else "tools"
        if Path(sys.modules[_name].__file__).resolve() != ROOT / _directory / (_name + ".py"):
            raise ImportError("observer dependency")
finally:
    sys.path[:] = _previous

startup = offline.startup
_times = startup.bind("GetProcessTimes", w.BOOL, w.HANDLE, *([c.POINTER(w.FILETIME)] * 4))


def _query(job, kind, value):
    startup.require(startup.query(job, kind, c.byref(value), c.sizeof(value), None), "job counters")
    return value


def _member(job, pid, identities):
    handle = startup.open_pid(startup.QUERY_LIMITED, False, pid)
    if not handle:
        return None
    try:
        member = w.BOOL()
        if not startup.in_job(handle, job, c.byref(member)) or not member.value:
            return None
        # The open handle cannot change identity even if the PID gets reused.
        stamps = [w.FILETIME() for _ in range(4)]
        memory = startup.Memory(c.sizeof(startup.Memory))
        if not (_times(handle, *(c.byref(stamp) for stamp in stamps))
                and startup.memory(handle, c.byref(memory), memory.size)):
            return None
        key = (pid, stamps[0].dwHighDateTime, stamps[0].dwLowDateTime)
        if key not in identities:
            # CREATE_NO_WINDOW can still add a console host to the job. Count
            # it in the resource totals, but do not mistake it for a worker.
            size = w.DWORD(2048)
            image = c.create_unicode_buffer(size.value)
            role = "unknown"
            if startup.image(handle, 0, image, c.byref(size)):
                role = {"python.exe": "python", "conhost.exe": "console"}.get(
                    Path(image.value).name.casefold(), "other")
            identities[key] = len(identities) + 1, role
        ordinal, role = identities[key]
        return dict(member=ordinal, role=role, working_set_bytes=memory.working_set,
                    private_bytes=memory.private)
    finally:
        win.CloseHandle(handle)


def _sample(job, began, identities):
    at_ns = time.perf_counter_ns() - began
    pids, retries = offline.snapshot(job)
    members = [item for pid in pids if (item := _member(job, pid, identities)) is not None]
    return dict(at_ns=at_ns, active=len(pids), retries=retries, members=members,
                missed=len(pids) - len(members))


def _track(job, process, thread, timeout_ns):
    identities = {}
    rows = []
    period = PERIOD_MS * 1_000_000
    began = time.perf_counter_ns()
    startup.require(startup.resume(thread) == 1, "worker resume")
    deadline = began + timeout_ns
    tick = began
    while True:
        rows.append(_sample(job, began, identities))
        # Schedule against a fixed clock. Skip an overrun instead of issuing a
        # burst of back-to-back observations to hide the actual sampling gap.
        now = time.perf_counter_ns()
        tick += ((now - tick) // period + 1) * period
        wait_ms = max(0, (min(tick, deadline) - now + 999_999) // 1_000_000)
        status = win.WaitForSingleObject(process, wait_ms)
        ended = time.perf_counter_ns()
        startup.require(status in (win.WAIT_OBJECT_0, win.WAIT_TIMEOUT), "worker wait")
        # A signalled process can have exited during an overdue sample.
        # The deadline covers the entire observation up to this wait result.
        timed_out = ended >= deadline
        if timed_out or status == win.WAIT_OBJECT_0:
            break

    # The worker is required to wait for its own children. Allow the kernel
    # a short interval to finish accounting for a signalled root process.
    info = _query(job, 1, offline.Accounting())
    if info.active and not timed_out:
        time.sleep(PERIOD_MS / 1000)
        info = _query(job, 1, offline.Accounting())
    forced = bool(info.active)
    if forced:
        startup.require(offline.terminate_group(job, 5), "stop private job")
        until = time.perf_counter_ns() + 5_000_000_000
        while info.active and time.perf_counter_ns() < until:
            time.sleep(0.01)
            info = _query(job, 1, offline.Accounting())
    limits = _query(job, offline.JOB_EXTENDED_LIMIT, offline.JobLimits())
    code = (win.GetExitCodeProcess(process)
            if win.WaitForSingleObject(process, 0) == win.WAIT_OBJECT_0 else None)
    wall_ns = ended - began
    points = [0, *(row["at_ns"] for row in rows), wall_ns]
    user, kernel = info.times[:2]

    def peak(key):
        return max(sum(item[key] for item in row["members"]) for row in rows)

    working = peak("working_set_bytes")
    private = peak("private_bytes")
    commit = limits.memory[3]
    summary = dict(
        ok=(code == 0 and not timed_out and not forced and not info.active
            and 0 < len(identities) <= info.total and min(working, private, commit) > 0),
        exit=code, timed_out=timed_out, forced=forced, total=info.total,
        observed=len(identities), unseen=info.total - len(identities),
        missed=sum(row["missed"] for row in rows), remaining=info.active, wall_ns=wall_ns,
        cpu_user_100ns=user, cpu_kernel_100ns=kernel, cpu_seconds=(user + kernel) / 10_000_000,
        peak_working_set_bytes=working, peak_private_bytes=private, peak_job_commit_bytes=commit,
        period_ms=PERIOD_MS, sample_count=len(rows),
        max_gap_ns=max(right - left for left, right in zip(points, points[1:])),
    )
    return dict(summary=summary, rows=rows)


def _measure(folder, timeout_s, case):
    if (not isinstance(folder, Path) or not folder.is_absolute() or str(folder.parent) != str(BASE)
            or not re.fullmatch(r"tmp[a-z0-9_]{8}", folder.name)):
        raise ValueError("experiment directory")
    if (type(timeout_s) not in (int, float) or not 0 < timeout_s <= 600
            or not math.isfinite(timeout_s)):
        raise ValueError("timeout")
    if case is None:
        script = HERE / "worker.py"
        args = [folder.name]
        expected = _INPUTS
    else:
        if type(case) is not str or case not in _CASES:
            raise ValueError("observer test")
        script = HERE / "test_observe.py"
        args = ["--probe", case]
        expected = set()

    with ExitStack() as stack:
        try:
            files.require_local(folder)
            for directory in [*reversed(folder.parents), folder]:
                if directory != Path(folder.anchor):
                    stack.enter_context(files.pin(directory))
            if {item.name for item in folder.iterdir()} != expected:
                raise ValueError("experiment inputs")
            for name in expected:
                stack.enter_context(files._file(folder / name))
            stack.enter_context(files.pin(HERE.parent))
            stack.enter_context(files.pin(HERE))
            stack.enter_context(files._file(script))
        except files.UnsafePath:
            raise ValueError("unsafe experiment path") from None

        out = stack.enter_context((folder / "samples.json").open("xb"))
        command = [sys.executable, *_FLAGS, str(script), *args]
        with offline.lifetime_job() as job:
            with offline.guarded_child(job, command, ROOT, folder) as (process, thread):
                data = _track(job, process, thread, math.ceil(timeout_s * 1_000_000_000))
        raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("ascii")
        out.write(raw)
        return dict(data["summary"], samples_sha256=hashlib.sha256(raw).hexdigest())


def measure(folder, timeout_s=600):
    """Measure the controlled EXP-015 worker. Folder is already pinned by the caller."""
    return _measure(folder, timeout_s, None)


def _test_measure(folder, case, timeout_s=10):
    """Fixed probes only. This entry point cannot launch the media worker."""
    if case is None:
        raise ValueError("observer test")
    return _measure(folder, timeout_s, case)
