"""Classify real members of one EXP-023A Windows job. Publish counts only."""
import _winapi
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import sys
from threading import Event

import measure_startup as win
import observe_offline as jobs


_times = win.bind("GetProcessTimes", w.BOOL, w.HANDLE, *([c.POINTER(w.FILETIME)] * 4))


def role(folder, path):
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        if path == folder / name:
            return name
    if path == Path(os.environ["SystemRoot"]) / "System32/conhost.exe":
        return "console"
    return "unknown"


def identify(job, folder, pid):
    handle = win.open_pid(win.QUERY_LIMITED, False, pid)
    if not handle:
        return None
    try:
        inside = w.BOOL()
        time = [w.FILETIME() for _ in range(4)]
        size = w.DWORD(2048)
        image = c.create_unicode_buffer(size.value)
        if (not win.in_job(handle, job, c.byref(inside)) or not inside.value
                or not _times(handle, *(c.byref(t) for t in time))
                or not win.image(handle, 0, image, c.byref(size))):
            return None
        path = Path(image.value)
        key = pid, time[0].dwHighDateTime, time[0].dwLowDateTime
        if pid == os.getpid() and path == Path(sys.executable):
            return key, "parent"
        return key, role(folder, path)
    finally:
        _winapi.CloseHandle(handle)


def collect(pids, priority, seen, read):
    # A notification alone is not evidence that a PID still belongs to us.
    for pid in sorted(pids, key=lambda i: i != priority):
        member = read(pid)
        if member is not None:
            key, label = member
            win.require(seen.setdefault(key, label) == label, "process identity changed")


def account(launches, seen, total):
    win.require(type(total) is int and all(type(n) is int and n >= 0 for n in seen.values())
                and seen.keys() <= {"parent", "console", *launches}
                and seen.get("parent") == 1 and seen.get("console", 0) <= sum(launches.values())
                and all(seen.get(k, 0) <= n for k, n in launches.items())
                and total >= 1 + sum(launches.values()) + seen.get("console", 0)
                and total >= sum(seen.values()), "job membership")
    return dict(observed=seen, unobserved=total - sum(seen.values()))


def _sample(job, folder, port, stop):
    seen = {}
    while True:
        hint = jobs.receive(port, 10)
        pids, _ = jobs.snapshot(job)
        collect(pids, hint, seen, lambda pid: identify(job, folder, pid))
        if stop.is_set():
            return dict(Counter(seen.values()))


@contextmanager
def watch(job, folder):
    result = {}
    stop = Event()
    with jobs.notification_port(job) as port, ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(_sample, job, folder, port, stop)
        try:
            yield result
        finally:
            stop.set()
        result.update(worker.result())
