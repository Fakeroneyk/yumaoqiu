"""TEST-106B b4. Observe only an explicitly pinned, privately launched RallyLens job."""
import _winapi as win
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle_check import unique
import measure_startup as startup
from measure_startup import ROOT, digest, disk, preflight, regular, require

BASE = ROOT / ".local/offline"
TEST = ROOT / "tests/offline"
WINDOW = ROOT / "tests/launch/PrivacyWindow.cs"
PERIOD_MS = 5
QUERY_TIMEOUT = 8
JOB_QUERY = 4
JOB_ASSOCIATE_PORT = 7
JOB_EXTENDED_LIMIT = 9
KILL_ON_JOB_CLOSE = 0x2000
JOB_LIST = 0x2000D
HANDLE_LIST = 0x20002
EXTENDED_STARTUPINFO_PRESENT = 0x80000
CREATE_UNICODE_ENVIRONMENT = 0x400
JOB_KEY = 1
NEW_PROCESS = 6
ROLES = ("host", "core", "webview", "other")
ENDPOINTS = ("listen", "bound", "loop", "remote", "unknown", "udp")
HITS = tuple("hits_" + role for role in ROLES)
COUNTERS = ("seen", "missed", "gone", "stale", "retries") + ROLES + HITS + ENDPOINTS
LOST = ("gone_exited", "gone_outside", "gone_identity", "gone_unknown")
QUERY = ("tcp_queue_us", "tcp_us", "udp_queue_us", "udp_us", "join_us", "recheck_us", "tcp_direct", "udp_direct")
DETAIL = ("member_us",) + QUERY + LOST
STAMPS = ("start_ms", "worker_ms", "flushed_ms", "read_ms", "checked_ms", "end_ms")
terminate_group = startup.bind("TerminateJobObject", w.BOOL, w.HANDLE, w.UINT)
associate = startup.bind("SetInformationJobObject", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD)
create_port = startup.bind("CreateIoCompletionPort", w.HANDLE, w.HANDLE, w.HANDLE, c.c_size_t, w.DWORD)
dequeue = startup.bind("GetQueuedCompletionStatus", w.BOOL, w.HANDLE, c.POINTER(w.DWORD),
                       c.POINTER(c.c_size_t), c.POINTER(w.LPVOID), w.DWORD)
initialize = startup.bind("InitializeProcThreadAttributeList", w.BOOL, w.LPVOID, w.DWORD, w.DWORD,
                          c.POINTER(c.c_size_t))
update = startup.bind("UpdateProcThreadAttribute", w.BOOL, w.LPVOID, w.DWORD, c.c_size_t, w.LPVOID,
                      c.c_size_t, w.LPVOID, w.LPVOID)
release = startup.bind("DeleteProcThreadAttributeList", None, w.LPVOID)
launch = startup.bind("CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL,
                      w.DWORD, w.LPVOID, w.LPCWSTR, w.LPVOID, w.LPVOID)


# x64 layouts follow the production CoreJob launcher in CoreClient.cs.
class JobLimits(c.Structure):
    _fields_ = [("times", c.c_int64 * 2), ("flags", w.DWORD), ("working_set", c.c_size_t * 2),
                ("active", w.DWORD), ("affinity", c.c_size_t), ("priority", w.DWORD * 2),
                ("io", c.c_uint64 * 6), ("memory", c.c_size_t * 4)]


class StartInfo(c.Structure):
    _fields_ = [("size", w.DWORD), ("strings", w.LPVOID * 3), ("window", w.DWORD * 7),
                ("flags", w.DWORD), ("show", w.WORD), ("reserved_size", w.WORD),
                ("reserved", w.LPVOID), ("input", w.HANDLE), ("output", w.HANDLE),
                ("error", w.HANDLE), ("attributes", w.LPVOID)]


class Child(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("ids", w.DWORD * 2)]


@contextmanager
def lifetime_job():
    # The observer holds the only handle. The child readers receive a query
    # handle to the separate inner accounting job, never to this outer job.
    guard = startup.create(None, None)
    require(guard, "lifetime job")
    try:
        limits = JobLimits(flags=KILL_ON_JOB_CLOSE)
        require(associate(guard, JOB_EXTENDED_LIMIT, c.byref(limits), c.sizeof(limits)), "job guard")
        yield guard
    finally:
        win.CloseHandle(guard)


@contextmanager
def guarded_child(guard, command, cwd, temp, handles=()):
    # Bind the guard in CreateProcessW itself, even before the suspended
    # process can be enrolled in the inner measurement job.
    count = 2 if handles else 1
    size = c.c_size_t()
    initialize(None, count, 0, c.byref(size))
    require(size.value, "attribute size")
    attrs = c.create_string_buffer(size.value)
    require(initialize(attrs, count, 0, c.byref(size)), "attribute list")
    child = Child()
    try:
        start = StartInfo(size=c.sizeof(StartInfo), attributes=c.addressof(attrs))
        group = w.HANDLE(guard)
        require(update(attrs, 0, JOB_LIST, c.byref(group), c.sizeof(group), None, None), "startup guard")
        if handles:
            inherited = (w.HANDLE * len(handles))(*handles)
            require(update(attrs, 0, HANDLE_LIST, inherited, c.sizeof(inherited), None, None), "handle list")
            start.flags = subprocess.STARTF_USESTDHANDLES
            start.input, start.output, start.error = handles[:3]
        env = sorted(environment(temp).items(), key=lambda pair: pair[0].casefold())
        block = c.create_unicode_buffer("".join(f"{key}={value}\0" for key, value in env))
        args = c.create_unicode_buffer(subprocess.list2cmdline(command))
        flags = (startup.CREATE_SUSPENDED | subprocess.CREATE_NO_WINDOW |
                 EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT)
        require(launch(str(command[0]), args, None, None, bool(handles), flags, block, str(cwd),
                       c.byref(start), c.byref(child)), "guarded launch")
    finally:
        release(attrs)
    try:
        member = w.BOOL()
        require(startup.in_job(child.process, guard, c.byref(member)) and member.value, "guard membership")
        yield child.process, child.thread
    finally:
        try:
            if win.WaitForSingleObject(child.process, 0) == win.WAIT_TIMEOUT:
                try:
                    win.TerminateProcess(child.process, 5)
                except PermissionError:
                    require(win.WaitForSingleObject(child.process, 0) == win.WAIT_OBJECT_0, "child exit")
                require(win.WaitForSingleObject(child.process, 5000) == win.WAIT_OBJECT_0, "child timeout")
        finally:
            win.CloseHandle(child.process)
            win.CloseHandle(child.thread)


class Accounting(c.Structure):
    _fields_ = [("times", c.c_int64 * 4), ("faults", w.DWORD), ("total", w.DWORD),
                ("active", w.DWORD), ("terminated", w.DWORD)]


class PortBinding(c.Structure):
    _fields_ = [("key", c.c_size_t), ("port", w.HANDLE)]


@contextmanager
def notification_port(job):
    port = create_port(w.HANDLE(-1), None, 0, 1)
    require(port, "notification port")
    try:
        binding = PortBinding(JOB_KEY, port)
        require(associate(job, JOB_ASSOCIATE_PORT, c.byref(binding), c.sizeof(binding)), "bind job")
        yield port
    finally:
        win.CloseHandle(port)


def receive(port, timeout_ms):
    message, key, value = w.DWORD(), c.c_size_t(), w.LPVOID()
    if not dequeue(port, c.byref(message), c.byref(key), c.byref(value), timeout_ms):
        require(c.get_last_error() == win.WAIT_TIMEOUT and not value.value, "notification read")
        return None
    require(key.value == JOB_KEY, "unexpected notification key")
    if message.value == NEW_PROCESS:
        require(value.value and value.value <= 0xffffffff, "invalid member notification")
        return value.value
    return 0  # A non-creation event still wakes the next membership query.


def coverage(row, total, observed, notifications):
    notified = set(notifications)
    row.update(assigned=total, observed=len(observed), unseen=total - len(observed),
               notified=len(notified), verified_notifications=len(notified & observed),
               notification_only=len(notified - observed), tree_only=len(observed - notified))


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--build", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args(argv)
    if not re.fullmatch("[a-f0-9]{12}", args.build) or not re.fullmatch("[a-f0-9]{64}", args.manifest_sha256):
        parser.error("supply a 12-character build and a 64-character SHA-256 in lowercase hex")
    return args.build, args.manifest_sha256


def workspace():
    for directory in (BASE.parent, BASE):
        directory.mkdir(exist_ok=True)
        require(directory.resolve() == directory and not regular(directory), "linked directory")
    return Path(tempfile.mkdtemp(dir=BASE))


def environment(folder):
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR")}
    env.update(TEMP=str(folder), TMP=str(folder), PATH=str(Path(env["WINDIR"]) / "System32"))
    return env


def compile_cs(output, sources, references, main):
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    command = [compiler, "/nologo", "/platform:x64", "/target:exe", "/langversion:5",
               "/warnaserror", "/utf8output", "/codepage:65001", "/out:" + output.name,
               "/main:" + main, *("/r:" + lib + ".dll" for lib in references), *sources]
    with lifetime_job() as guard, guarded_child(guard, command, output.parent, output.parent) as child:
        process, thread = child
        require(startup.resume(thread) == 1, "compiler resume")
        require(win.WaitForSingleObject(process, 30000) == win.WAIT_OBJECT_0 and
                win.GetExitCodeProcess(process) == 0, "compiler failed")
    require(regular(output), "compiler output")
    return output


def compile_probe(folder, *, tests=False):
    sources = [TEST / "Probe.cs"]
    if tests:
        sources.append(TEST / "ProbeCases.cs")
    name = "ProbeCases" if tests else "Probe"
    return compile_cs(folder / (name + ".exe"), sources,
                      ["System.Management", "System.Web.Extensions"], name)


def compile_window(folder, bundle, meta):
    client = folder / "client"
    client.mkdir()
    for name, checksum in meta["files"].items():
        if name.startswith("core/") or name.endswith(".dll"):
            dest = client / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(bundle / name, dest)
            require(regular(dest) and digest(dest) == checksum, "fixture copy")
    return compile_cs(client / "PrivacyWindow.exe", [WINDOW],
                      ["System.Windows.Forms", "System.Drawing", "Microsoft.Web.WebView2.Core",
                       "Microsoft.Web.WebView2.WinForms"], "PrivacyWindow")


def verify_client(driver, meta, checksum):
    expected = {name: value for name, value in meta["files"].items()
                if name.startswith("core/") or name.endswith(".dll")}
    expected[driver.name] = checksum
    require(disk(driver.parent)["files"] == len(expected), "unexpected driver file")
    for name, value in expected.items():
        path = driver.parent / name
        require(regular(path) and digest(path) == value, "driver changed")


def validate_counts(counts, reader):
    require(type(reader) is int and reader in (0, 1), "invalid reader")
    require(counts.keys() == set(COUNTERS), "unexpected fields")
    require(all(type(n) is int and 0 <= n <= 2**31 - 1 for n in counts.values()), "invalid counts")
    require(counts["retries"] <= 2, "job retry count")
    require(sum(counts[key] for key in ROLES) == counts["seen"], "coverage mismatch")
    require(sum(counts[key] for key in HITS) == sum(counts[key] for key in ENDPOINTS), "hit mismatch")
    require(all(not counts["hits_" + k] or counts[k] for k in ROLES), "hit mismatch")
    held = counts["seen"] + counts["gone"]
    require(held + counts["missed"] <= 128, "coverage mismatch")
    require(not counts["stale"] or counts["gone"], "recheck mismatch")
    return held


def validate_probe(counts, detail, reader):
    held = validate_counts(counts, reader)
    require(detail.keys() == set(DETAIL), "unexpected fields")
    require(all(type(n) is int and 0 <= n <= 2**31 - 1 for n in detail.values()), "invalid counts")
    require(sum(detail[k] for k in LOST) == counts["gone"], "recheck mismatch")
    require(held or not any(detail[k] for k in QUERY), "unscoped timing")
    for table in ("tcp", "udp"):
        require(detail[table + "_direct"] <= reader, "invalid reader mode")
        require(detail[table + "_queue_us"] + detail[table + "_us"] <= detail["join_us"],
                "invalid query timing")


def decode(line, reader):
    require(0 < len(line) < 2048 and line.endswith(b"\n") and line.count(b"\n") == 1,
            "incomplete probe response")
    fields = json.loads(line, object_pairs_hook=unique)
    require(isinstance(fields, dict) and fields.keys() == set(COUNTERS + DETAIL), "unexpected fields")
    counts = {key: fields[key] for key in COUNTERS}
    detail = {key: fields[key] for key in DETAIL}
    validate_probe(counts, detail, reader)
    return counts, detail


def record(row, counts):
    for key, value in counts.items():
        label = "probe_" + key
        row[label] = row.get(label, 0) + value
    row["probes"] += 1
    row["hits"] += counts["stale"] + sum(counts[key] for key in HITS)


def complete(row):
    require(row["exit"] and all(code == 0 for code in row["exit"]), "program failed")
    require(row["residual"] == 0, "job not drained")
    require(row["probes"] > 0, "no samples")
    require(row["unseen"] == 0, "missed process lifetime")
    require(row["notification_only"] == 0, "unverified notification")
    for key in ("host", "webview", "core"):
        require(row.get("peak_" + key) and row.get("probe_" + key), "insufficient coverage")


def pipe(reader_owner, writer_owner):
    read, write = os.pipe()
    return (reader_owner.enter_context(os.fdopen(read, "rb")),
            writer_owner.enter_context(os.fdopen(write, "wb")))


def sample_command(index):
    require(type(index) is int and index in (0, 1), "invalid reader")
    return (b"sample\n", b"sample-leaf\n")[index]


@contextmanager
def start_probe(binary, job, guard, index):
    # Terminate a stalled reader before joining its blocked response thread.
    with ExitStack() as resources:
        with ExitStack() as transfer:
            child_in, send = pipe(transfer, resources)
            receive_stream, child_out = pipe(resources, transfer)
            child_err = transfer.enter_context(open(os.devnull, "wb"))
            handles = [msvcrt.get_osfhandle(f.fileno()) for f in (child_in, child_out, child_err)]
            for raw in handles:
                os.set_handle_inheritable(raw, True)
            parent = win.GetCurrentProcess()
            query_handle = win.DuplicateHandle(parent, job, parent, JOB_QUERY, True, 0)
            transfer.callback(win.CloseHandle, query_handle)
            pool = resources.enter_context(ThreadPoolExecutor(max_workers=1))
            process, thread = resources.enter_context(guarded_child(
                guard, [binary, str(query_handle)], binary.parent, binary.parent, [*handles, query_handle]))
        require(startup.resume(thread) == 1, "probe resume")

        def sample():
            worker = time.perf_counter_ns()
            send.write(sample_command(index))
            send.flush()
            flushed = time.perf_counter_ns()
            line = receive_stream.readline(2048)
            received = time.perf_counter_ns()
            counts, detail = decode(line, index)
            return counts, detail, (worker, flushed, received, time.perf_counter_ns())

        yield lambda: pool.submit(sample)
        send.close()
        require(win.WaitForSingleObject(process, 5000) == win.WAIT_OBJECT_0 and
                win.GetExitCodeProcess(process) == 0, "probe exit")


@contextmanager
def suspended(job, commands, cwd, temp, guard):
    with ExitStack() as stack:
        created = []
        for command in commands:
            process, thread = stack.enter_context(guarded_child(guard, command, cwd, temp))
            created.append((process, thread))
            require(startup.assign(job, process), "assignment")
            member = w.BOOL()
            require(startup.in_job(process, job, c.byref(member)) and member.value, "membership")
        yield created


def snapshot(job):
    # Windows can return fewer IDs than assigned during an exit. Discard
    # the whole partial list. Only a fresh, complete sample can be used.
    for retries in range(3):
        members = startup.Members()
        require(startup.query(job, startup.JOB_PID_LIST, c.byref(members), c.sizeof(members), None),
                "job query")
        require(members.count <= members.assigned <= len(members.pids), "job list invalid")
        pids = members.pids[:members.count]
        require(all(0 < pid <= 0xffffffff for pid in pids) and len(set(pids)) == len(pids),
                "job list invalid")
        if members.count == members.assigned:
            return pids, retries
    raise ValueError("job list incomplete")


def tree(job, observed, priority=None):
    pids, retries = snapshot(job)
    counters = dict(active=len(pids), retries=retries, missed=0, host=0, core=0, webview=0, other=0)
    # The notification is only a scheduling hint. Never open an ID from an
    # event unless the independent, current job membership list includes it.
    if priority in pids:
        pids.remove(priority)
        pids.insert(0, priority)
    for pid in pids:
        process = startup.open_pid(startup.QUERY_LIMITED, False, pid)
        if not process:
            counters["missed"] += 1
            continue
        try:
            inside = w.BOOL()
            size = w.DWORD(2048)
            path = c.create_unicode_buffer(size.value)
            if (not startup.in_job(process, job, c.byref(inside)) or not inside.value
                    or not startup.image(process, 0, path, c.byref(size))):
                counters["missed"] += 1
                continue
            role = {"rallylens.exe": "host", "privacywindow.exe": "host", "rallycore.exe": "core",
                    "msedgewebview2.exe": "webview"}.get(Path(path.value).name.lower(), "other")
            observed.add(pid)
            counters[role] += 1
        finally:
            win.CloseHandle(process)
    return counters


def elapsed(start, stamp):
    return (stamp - start) // 1000 / 1000


def collect(row, pending, origin, *, drain):
    # Never block tree sampling on a running reader. During drain, the earliest
    # deadline governs the wait, independently of submission order.
    failures = []

    def poll():
        expired = False
        for reader, (seq, sent, future) in list(pending.items()):
            if not future.done():
                continue
            del pending[reader]
            try:
                counts, detail, stamps = future.result()
            except Exception as exc:
                # A failed reply must not hide a completed peer's hit.
                failures.append(exc)
                continue
            record(row, counts)
            end = time.perf_counter_ns()
            times = dict(zip(STAMPS, (elapsed(origin, t) for t in (sent, *stamps, end)), strict=True))
            row["network"].append(dict(reader=reader, seq=seq, elapsed_ns=end - sent, detail=detail, **times, **counts))
            expired |= end - sent >= QUERY_TIMEOUT * 10**9
        return expired

    def fail():
        # A peer may have finished since we last checked it. Preserve any
        # such reply once, without waiting or restarting a deadline.
        poll()
        if failures:
            raise failures[0]
        raise ValueError("probe timeout")

    while pending:
        if poll() or failures:
            fail()
        if not pending:
            return
        due = min(sent for _, sent, _ in pending.values()) + QUERY_TIMEOUT * 10**9
        remaining = (due - time.perf_counter_ns()) / 10**9
        if remaining <= 0:
            fail()
        if not drain:
            return
        ready, _ = wait([task for _, _, task in pending.values()], timeout=remaining,
                        return_when=FIRST_COMPLETED)
        if not ready:
            fail()


def reader_totals(samples):
    # Only use fields shared with the original records. Old coverage can
    # be re-evaluated without manufacturing timing or submission evidence.
    readers = [dict(reader=i, requests=0, confirmed=0, gone=0, hits=0) for i in range(2)]
    for sample in samples:
        idx = sample["reader"]
        validate_counts({k: sample.get(k) for k in COUNTERS}, idx)
        state = readers[idx]
        state["requests"] += 1
        state["confirmed"] += int(sample["seen"] > 0)
        state["gone"] += sample["gone"]
        state["hits"] += sample["stale"] + sum(sample[key] for key in HITS)
    return readers


def summarize_readers(row):
    sequence = [0, 0]
    last = [0, 0]
    totals = dict.fromkeys(COUNTERS, 0)
    previous = 0
    for sample in row["network"]:
        require(sample.keys() == set(STAMPS + COUNTERS + ("seq", "reader", "detail", "elapsed_ns")), "unexpected fields")
        idx = sample["reader"]
        detail = sample["detail"]
        counts = {key: sample[key] for key in COUNTERS}
        require(isinstance(detail, dict), "unexpected fields")
        validate_probe(counts, detail, idx)
        sequence[idx] += 1
        require(type(sample["seq"]) is int and sample["seq"] == sequence[idx], "probe sequence")
        times = [sample[key] for key in STAMPS]
        require(all(type(t) in (float, int) and 0 <= t < float("inf") for t in times)
                and times == sorted(times) and max(previous, last[idx]) <= times[0], "probe chronology")
        # Runtime deadlines use unrounded nanoseconds. A genuine <8s interval
        # may print as exactly 8000.000 ms after conversion at both ends.
        duration = sample["elapsed_ns"]
        require(type(duration) is int and 0 <= duration < QUERY_TIMEOUT * 10**9, "probe timeout")
        require(abs(duration - round((times[-1] - times[0]) * 10**6)) < 1000, "probe chronology")
        previous, last[idx] = times[0], times[-1]
        # Compare only intervals, never the origins of two processes' clocks.
        inner = detail["member_us"] + detail["join_us"] + detail["recheck_us"]
        require(inner <= round((sample["read_ms"] - sample["worker_ms"]) * 1000) + 1,
                "invalid query timing")
        for key in COUNTERS:
            totals[key] += counts[key]
    submitted = row.get("submitted")
    require(submitted == sequence and all(type(n) is int for n in submitted), "probe sequence")
    require(all(type(row.get("probe_" + k)) is int and row["probe_" + k] == n
                for k, n in totals.items()), "coverage mismatch")
    readers = reader_totals(row["network"])
    require(all(type(row.get(k)) is int and row[k] == sum(reader[label] for reader in readers)
                for k, label in (("probes", "requests"), ("confirmed", "confirmed"), ("hits", "hits"))),
            "reader mismatch")
    row["readers"] = readers


def verdict(report):
    # Preserve the original four stages and aggregate result. A missing
    # running sample is an evidence gap, never evidence of an endpoint.
    rows = report["runs"]
    require([row["phase"] for row in rows] == ["first", "reopen", "privacy", "restore"], "missing phase")
    for row in rows:
        readers = reader_totals(row["network"])
        require(row.get("readers") == readers and all(type(n) is int for r in row["readers"] for n in r.values())
                and row["hits"] == sum(r["hits"] for r in readers), "reader mismatch")
    hits = any(row["hits"] for row in rows)
    gaps = [dict(phase=row["phase"], reader=r["reader"]) for row in rows
            for r in row["readers"] if not r["confirmed"]]
    report.update(reader_gaps=gaps, aggregate_status="investigate" if hits else "sampled")
    if hits:
        report["status"] = "investigate"
        return 3
    if gaps:
        report.update(status="incomplete", reason="insufficient reader coverage")
        return 1
    report["status"] = "sampled"
    return 0


def warmup(row, workers, roots):
    # Separate origin and counters. Both requests start with their own budget.
    warm = dict(network=[], hits=0, probes=0)
    origin = time.perf_counter_ns()
    pending = {i: (1, time.perf_counter_ns(), submit()) for i, submit in enumerate(workers)}
    try:
        collect(warm, pending, origin, drain=True)
    finally:
        results = sorted(warm["network"], key=lambda x: x["reader"])
        row["suspended"] = [{key: sample[key] for key in COUNTERS} for sample in results]
        row["warm_details"] = [{key: sample[key] for key in ("reader", "elapsed_ns", "detail", *STAMPS)}
                               for sample in results]
    require(len(results) == 2 and not warm["hits"] and all(
        sample["host"] == sample["seen"] == len(roots) and not sample["gone"] and not sample["missed"]
        for sample in results), "suspended coverage")
    warm.update(network=results, submitted=[1, 1], confirmed=2)
    summarize_readers(warm)


def observe(row, job, port, roots, workers, markers):
    # Warm the providers on our own suspended launchers. Exclude this check
    # from running coverage and refuse to proceed on any unexplained hit.
    row.update(tree=[], network=[], probes=0, hits=0, missed=0, suspended=[], marker_ms={})
    warmup(row, workers, roots)
    start = time.perf_counter_ns()
    sequence = row["submitted"] = [0, 0]

    def ms():
        return elapsed(start, time.perf_counter_ns())

    for _, thread in roots:
        require(startup.resume(thread) == 1, "resume")
    pending = {}
    observed = set()
    notified = set()
    candidate = receive(port, 0)
    end = None
    while True:
        tick = ms()
        if candidate:
            notified.add(candidate)
        values = tree(job, observed, candidate)
        for marker in markers:
            if marker.stem not in row["marker_ms"] and marker.exists():
                row["marker_ms"][marker.stem] = ms()
        row["tree"].append(dict(ms=tick, new_notice=int(bool(candidate)), **values))
        row["missed"] += values["missed"]
        for key in ("active",) + ROLES:
            peak = "peak_" + key
            row[peak] = max(row.get(peak, 0), values[key])
        if end is None and all(win.WaitForSingleObject(p, 0) == win.WAIT_OBJECT_0 for p, _ in roots):
            end = ms()
            last = tree(job, observed)
            row.update(exit=[win.GetExitCodeProcess(p) for p, _ in roots], wall_ms=end,
                       at_exit=last["active"], at_exit_retries=last["retries"])
        stop = end is not None and (not values["active"] or ms() - end >= 5000)
        collect(row, pending, start, drain=stop)
        if stop:
            info = Accounting()
            require(startup.query(job, 1, c.byref(info), c.sizeof(info), None), "job accounting")
            row.update(residual=info.active, drain_ms=round(tick - end, 3) if tick >= end else 0)
            # Preserve creation notifications queued just before the last exit.
            if not info.active:
                while (notice := receive(port, 0)) is not None:
                    if notice:
                        notified.add(notice)
            coverage(row, info.total, observed, notified)
            require(not values["active"], "drain timeout")
            break
        # The first scoped provider call can outlive a newly spawned core.
        # Stagger a second reader at the first sight of it, independently of
        # the first reader. Neither may query before verifying job membership.
        for index, submit in enumerate(workers):
            if index not in pending and values["active"] and (index == 0 or row["peak_core"]):
                sequence[index] += 1
                pending[index] = (sequence[index], time.perf_counter_ns(), submit())
        require(ms() < 90000, "program timeout")
        candidate = receive(port, PERIOD_MS)
    row["network"].sort(key=lambda sample: sample["start_ms"])
    confirmed = [x for x in row["network"] if x["seen"]]
    row["confirmed"] = len(confirmed)
    for label, samples, field in (("tree", row["tree"], "ms"), ("network", row["network"], "start_ms"),
                                  ("confirmed", confirmed, "start_ms")):
        ticks = [0, *(x[field] for x in samples), max(end, row["tree"][-1]["ms"])]
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        row[label + "_max_gap_ms"] = round(max(gaps), 3)
    summarize_readers(row)
    complete(row)


def run(row, probe, commands, cwd, temp, markers=()):
    job = startup.create(None, None)
    require(job, "new job")
    try:
        with (lifetime_job() as guard, notification_port(job) as port,
              suspended(job, commands, cwd, temp, guard) as roots, ExitStack() as stack):
            workers = [stack.enter_context(start_probe(probe, job, guard, i)) for i in range(2)]
            observe(row, job, port, roots, workers, markers)
    except BaseException:
        terminate_group(job, 5)
        raise
    finally:
        win.CloseHandle(job)


def archive(base, previous):
    result = base / "status.json"
    require(regular(result) and result.stat().st_mtime_ns > previous, "stale status")
    status = json.loads(result.read_bytes(), object_pairs_hook=unique)
    require(status["code"] == "OK" and type(status["recordings"]) is int and status["recordings"] == 0
            and status["readOnly"] is False
            and status["privacyEnabled"] is True and status["privacySaved"] is True, "archive status")
    manifest = base / "work/archive/manifest.json"
    require(regular(manifest), "manifest")
    key = json.loads(manifest.read_bytes(), object_pairs_hook=unique)["archive"]
    require(re.fullmatch("[a-f0-9]{32}", key)
            and hashlib.sha256(key.encode("ascii")).hexdigest() == status["archiveDigest"], "archive mismatch")
    return digest(manifest)


def failure_code(exc):
    # Only emit fixed diagnostics. Provider and path details stay private.
    allowed = {"job query", "job list incomplete", "job list invalid", "job accounting",
               "job retry count", "program failed", "insufficient coverage", "job not drained",
               "missed process lifetime", "unverified notification", "notification read",
               "invalid member notification", "probe timeout", "probe exit", "program timeout",
               "drain timeout", "no samples", "unexpected notification key", "probe sequence",
               "suspended coverage", "invalid reader", "unscoped timing", "invalid counts",
               "probe chronology", "invalid query timing", "recheck mismatch", "reader mismatch",
               "incomplete probe response", "coverage mismatch", "invalid reader mode", "hit mismatch"}
    if type(exc) is ValueError and str(exc) in allowed:
        return str(exc)
    return "unspecified"


def measure(argv):
    build, pin = arguments(argv)
    require(sys.platform == "win32" and c.sizeof(w.HANDLE) == 8, "requires Windows x64")
    bundle = ROOT / "out/app" / build
    meta = preflight(bundle, pin)
    folder = workspace()
    print(folder.relative_to(ROOT), flush=True)
    dependencies = [Path(__file__), Path(startup.__file__), Path(__file__).with_name("bundle_check.py"),
                    TEST / "Probe.cs", WINDOW]
    sources = {path.name: digest(path) for path in dependencies}
    report = dict(build=build, manifest=pin, sources=sources, at=datetime.now().astimezone().isoformat(),
                  python=sys.version.split()[0], period_ms=PERIOD_MS, trigger="job_port_or_timeout", timing_version=1,
                  runs=[], status="running", scope="job_samples_only")

    def save():
        scratch = folder / "report.tmp"
        scratch.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        scratch.replace(folder / "report.json")

    save()
    try:
        probe = compile_probe(folder)
        driver = compile_window(folder, bundle, meta)
        report.update(probe=digest(probe), driver=digest(driver))

        def verify_inputs():
            preflight(bundle, pin)
            verify_client(driver, meta, report["driver"])
            require(regular(probe) and digest(probe) == report["probe"]
                    and all(digest(path) == sources[path.name] for path in dependencies), "tool changed")

        temp = folder / "temp"
        temp.mkdir()
        base = temp / "RallyLens-Diagnostic"
        app = bundle / "RallyLens.exe"
        original = None
        for phase in ("first", "reopen", "privacy", "restore"):
            verify_inputs()
            row = dict(phase=phase)
            report["runs"].append(row)
            if phase == "privacy":
                flags = [base / (key + ".flag") for key in ("relaxed", "tightened", "confirming", "revoked")]
                require(not any(os.path.lexists(path) for path in flags), "stale flags")
                run(row, probe, [[driver, app, "main"], [driver, app, "viewer"]], base, temp, flags)
                require(all(regular(path) and path.read_bytes() == b"1" for path in flags), "missing UI stages")
                row["ui_complete"] = True
            else:
                status = base / "status.json"
                previous = status.stat().st_mtime_ns if status.exists() else 0
                run(row, probe, [[app, "--diagnose"]], temp, temp)
                actual = archive(base, previous)
                if original is None:
                    original = actual
                require(actual == original, "changed archive")
                row["protected_empty"] = True
            row.update(work=disk(base / "work"), browser=disk(base / "browser"))
            save()
            print(phase, row["probes"], row["hits"], row["residual"], flush=True)
        verify_inputs()
        return verdict(report)
    except BaseException as exc:
        report.update(status="incomplete", error=type(exc).__name__, reason=failure_code(exc))
        raise
    finally:
        save()


if __name__ == "__main__":
    try:
        sys.exit(measure(sys.argv[1:]))
    except Exception as exc:
        print("Observation incomplete", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
