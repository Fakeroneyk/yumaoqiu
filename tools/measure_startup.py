"""TEST-201 supplement. Launch a pinned bundle ten times in a fresh diagnostic workspace."""
import _winapi as win
import argparse
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle_check import regular, verify_bundle

ROOT = Path(__file__).resolve().parents[1]
BUILD = "ea51b78e3a10"
PIN = "ceaa29d5dcb090756348f0a3bfecdc33bf309d4c519e4155f0ef6159cd6a2ac7"
BASE = ROOT / ".local/startup"
KERNEL = c.WinDLL("kernel32", use_last_error=True)
PERIOD_MS = 10
TIMEOUT_S = 40
SHUTDOWN_S = 5
CREATE_SUSPENDED = 0x4
QUERY_LIMITED = 0x1000
JOB_PID_LIST = 3


def require(value, label):
    if not value:
        raise ValueError(label)


def bind(name, result, *args):
    fn = getattr(KERNEL, name)
    fn.argtypes, fn.restype = args, result
    return fn


create = bind("CreateJobObjectW", w.HANDLE, w.LPVOID, w.LPCWSTR)
assign = bind("AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
query = bind("QueryInformationJobObject", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD, w.LPVOID)
in_job = bind("IsProcessInJob", w.BOOL, w.HANDLE, w.HANDLE, c.POINTER(w.BOOL))
resume = bind("ResumeThread", w.DWORD, w.HANDLE)
open_pid = bind("OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
image = bind("QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
memory = bind("K32GetProcessMemoryInfo", w.BOOL, w.HANDLE, w.LPVOID, w.DWORD)


class Members(c.Structure):
    _fields_ = [("assigned", w.DWORD), ("count", w.DWORD), ("pids", c.c_size_t * 128)]


class Memory(c.Structure):
    _fields_ = [("size", w.DWORD), ("faults", w.DWORD), ("peak", c.c_size_t),
                ("working_set", c.c_size_t), ("other", c.c_size_t * 6), ("private", c.c_size_t)]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def target(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--build", help="reviewed 12-digit lowercase hex build ID")
    parser.add_argument("--manifest-sha256", help="trusted SHA-256 of that build's bundle.json")
    args = parser.parse_args(argv)
    if not argv:
        return BUILD, PIN
    if not (re.fullmatch("[a-f0-9]{12}", args.build or "")
            and re.fullmatch("[a-f0-9]{64}", args.manifest_sha256 or "")):
        parser.error("provide both --build and --manifest-sha256 in lowercase hex")
    return args.build, args.manifest_sha256


def preflight(bundle, pin):
    for folder in (bundle.parent.parent, bundle.parent, bundle):
        require(not regular(folder), "bundle folder")
    manifest = bundle / "bundle.json"
    require(regular(manifest) and digest(manifest) == pin, "manifest changed")
    meta = verify_bundle(bundle)
    require(digest(manifest) == pin, "manifest changed during verification")
    return meta


def snapshot(job):
    """No global process list. Recheck the open handle's membership before reading."""
    members = Members()
    require(query(job, JOB_PID_LIST, c.byref(members), c.sizeof(members), None), "job query")
    require(members.assigned == members.count, "truncated job")
    sample = dict(active=members.count, host=0, core=0, webview=0, other=0,
                  working_set=0, private=0, missed=0)
    for pid in members.pids[:members.count]:
        proc = open_pid(QUERY_LIMITED, False, pid)
        if not proc:
            sample["missed"] += 1
            continue
        try:
            inside = w.BOOL()
            if not in_job(proc, job, c.byref(inside)) or not inside.value:
                sample["missed"] += 1
                continue
            length = w.DWORD(2048)
            path = c.create_unicode_buffer(length.value)
            if not image(proc, 0, path, c.byref(length)):
                sample["missed"] += 1
                continue
            kind = {"rallylens.exe":"host", "rallycore.exe":"core",
                    "msedgewebview2.exe":"webview"}.get(Path(path.value).name.lower(), "other")
            sample[kind] += 1
            info = Memory(c.sizeof(Memory))
            if memory(proc, c.byref(info), info.size):
                sample["working_set"] += info.working_set
                sample["private"] += info.private
            else:
                sample["missed"] += 1
        finally:
            win.CloseHandle(proc)
    return sample


def disk(folder):
    """Count logical lengths, excluding directory metadata, without following links."""
    require(not regular(folder), "directory missing")
    stack = [folder]
    count = size = 0
    while stack:
        for entry in stack.pop().iterdir():
            if regular(entry):
                count += 1
                size += entry.stat().st_size
            else:
                stack.append(entry)
    return dict(files=count, bytes=size)


def run_once(folder, row, bundle, pin):
    preflight(bundle, pin)
    root = folder / "RallyLens-Diagnostic"
    result = root / "status.json"
    previous = result.stat().st_mtime_ns if result.exists() else 0
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR")}
    env.update(PATH=str(Path(env["WINDIR"]) / "System32"), TMP=str(folder), TEMP=str(folder))
    app = str(bundle / "RallyLens.exe")
    # A fresh accounting job per start, without memory, processor or UI restrictions.
    job = create(None, None)
    require(job, "job creation")
    process = thread = None
    samples = []
    try:
        start = time.perf_counter()
        process, thread, _, _ = win.CreateProcess(
            app, subprocess.list2cmdline([app, "--diagnose"]), None, None, False,
            CREATE_SUSPENDED | subprocess.CREATE_NO_WINDOW, env, str(folder), subprocess.STARTUPINFO())
        require(assign(job, process), "job assignment")
        require(resume(thread) == 1, "resume")
        while True:
            sample = snapshot(job)
            sample["ms"] = round(1000 * (time.perf_counter() - start), 3)
            samples.append(sample)
            if win.WaitForSingleObject(process, PERIOD_MS) == win.WAIT_OBJECT_0:
                break
            require(time.perf_counter() - start < TIMEOUT_S, "startup timeout")
        end = time.perf_counter()
        row.update(exit=win.GetExitCodeProcess(process), wall_ms=round(1000 * (end-start), 3),
                   samples=len(samples), missed=sum(x["missed"] for x in samples))
        for key in ("active", "core", "host", "webview", "other", "working_set", "private"):
            row["peak_" + key] = max(x[key] for x in samples)
        pending = row["at_exit"] = snapshot(job)
        while pending["active"] and time.perf_counter() - end < SHUTDOWN_S:
            time.sleep(.02)
            pending = snapshot(job)
        row["after_wait"] = pending
        row["drain_ms"] = round(1000 * (time.perf_counter() - end), 3)
    finally:
        if process:
            if win.WaitForSingleObject(process, 0) == win.WAIT_TIMEOUT:
                win.TerminateProcess(process, 5)
                win.WaitForSingleObject(process, 5000)
            win.CloseHandle(process)
        if thread:
            win.CloseHandle(thread)
        win.CloseHandle(job)
        (folder / f"sample-{row['index']:02d}.json").write_text(json.dumps(samples), encoding="utf8")
    require(row["exit"] == 0, "nonzero exit")
    require(row["after_wait"]["active"] == 0, "processes still running")
    require(result.stat().st_mtime_ns > previous, "missing fresh status")
    status = json.loads(result.read_bytes())
    require(status["code"] == "OK" and status["readOnly"] is False and status["recordings"] == 0,
            "unexpected diagnostic status")
    manifest = root / "work/archive/manifest.json"
    identifier = json.loads(manifest.read_bytes())["archive"]
    require(re.fullmatch("[a-f0-9]{32}", identifier), "archive id")
    require(status["archiveDigest"] == hashlib.sha256(identifier.encode()).hexdigest(), "identity mismatch")
    browser = root / "browser"
    profiles = sorted(p.name for p in (browser / "EBWebView").glob("WV2Profile_rallylens-*"))
    row.update(ready=True, profiles=len(profiles), browser=disk(browser), work=disk(root / "work"),
               diagnostic=disk(root))
    # The minimal environment can leave a literal %SystemDrive% folder beside diagnostics.
    side = folder / "%SystemDrive%"
    row["system_drive_literal"] = disk(side) if os.path.lexists(side) else dict(files=0, bytes=0)
    require(len(profiles) == 1, "profile count")
    require(row["peak_core"] and row["peak_webview"] and row["peak_host"], "incomplete visibility")
    return profiles, digest(manifest)


def main():
    build, pin = target(sys.argv[1:])
    require(sys.platform == "win32" and c.sizeof(w.HANDLE) == 8, "Windows x64")
    bundle = ROOT / "out/app" / build
    meta = preflight(bundle, pin)
    for path in (BASE.parent, BASE):
        path.mkdir(exist_ok=True)
        require(path.resolve() == path and not regular(path), "linked output")
    folder = Path(tempfile.mkdtemp(dir=BASE))
    print(folder.relative_to(ROOT), flush=True)
    report = dict(build=build, manifest=pin, exe=meta["files"]["RallyLens.exe"],
                  core=meta["files"]["core/RallyCore.exe"], tool=digest(Path(__file__)),
                  verifier=digest(Path(__file__).with_name("bundle_check.py")),
                  python=sys.version.split()[0], system=platform.platform(), period_ms=PERIOD_MS,
                  at=datetime.now().astimezone().isoformat(), runs=[], status="running")

    def save():
        scratch = folder / "measurement.tmp"
        scratch.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        scratch.replace(folder / "measurement.json")

    save()
    try:
        for i in range(1, 11):
            row = dict(index=i)
            report["runs"].append(row)
            actual = run_once(folder, row, bundle, pin)
            if i == 1:
                original = actual
            require(actual == original, "profile or manifest changed")
            save()
            print(i, row["wall_ms"], row["peak_working_set"], row["browser"]["bytes"], flush=True)
        preflight(bundle, pin)
        require(digest(Path(__file__)) == report["tool"] and
                digest(Path(__file__).with_name("bundle_check.py")) == report["verifier"], "tool changed")
        report["reopen_median_ms"] = statistics.median(r["wall_ms"] for r in report["runs"][1:])
        report["status"] = "complete"
    except Exception as exc:
        report.update(status="incomplete", error=type(exc).__name__)
        raise
    finally:
        save()


if __name__ == "__main__":
    main()
