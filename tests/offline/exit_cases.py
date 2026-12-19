"""BUG-059 regressions. Only the disposable observer and its private job are controlled."""
from contextlib import ExitStack
import ctypes as c
import errno
import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2] / "tools"))
import observe_offline as obs
from observe_offline import startup, win, require

MODES = ("normal-wait", "normal-running", "forced-wait", "forced-running",
         "forced-preassign", "forced-blocked", "normal-blocked")


def disposable(mode):
    folder = Path.cwd()
    blocked = mode.endswith("blocked")
    probe = folder / ("Blocked.exe" if blocked else "Probe.exe")
    prior = set(folder.glob("held-*.flag"))

    def interrupt(*args):
        marker = folder / (mode + ".tmp")
        marker.write_bytes(b"1")
        marker.replace(folder / (mode + ".armed"))
        if mode.startswith("normal"):
            raise InterruptedError()
        time.sleep(30)  # The enclosing harness ends only this known process by handle.
        raise TimeoutError()

    def fault(row, job, port, roots, workers, markers):
        if mode.endswith("running") or blocked:
            for _, thread in roots:
                require(startup.resume(thread) == 1, "root resume")
        if blocked:
            pending = [submit() for submit in workers]
            deadline = time.monotonic() + 5
            while len(set(folder.glob("held-*.flag")) - prior) != 2:
                require(time.monotonic() < deadline, "readers not ready")
                time.sleep(.01)
            require(all(not task.done() for task in pending), "reader was not blocked")
        interrupt()

    hook = (patch.object(startup, "assign", side_effect=interrupt)
            if mode == "forced-preassign" else patch.object(obs, "observe", side_effect=fault))
    with hook:
        try:
            obs.run({}, probe, [[sys.executable, "-B", "-I", "-c", "import time; time.sleep(30)"]],
                    folder, folder)
        except InterruptedError:
            return 21
    return 1


def accounting(job):
    info = obs.Accounting()
    require(startup.query(job, 1, c.byref(info), c.sizeof(info), None), "outer accounting")
    return info


def drained(job):
    deadline = time.monotonic() + 5.2
    while accounting(job).active and time.monotonic() < deadline:
        time.sleep(.01)
    return accounting(job).active


def wait_for_marker(marker, process):
    # A renamed marker can be visible before its handle becomes readable.
    deadline = time.monotonic() + 10
    exited = False
    while True:
        try:
            value = marker.read_bytes()
        except FileNotFoundError:
            require(not exited, "missing fault")
        except PermissionError as exc:
            if exc.errno != errno.EACCES and getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
        else:
            require(time.monotonic() < deadline, "observer timeout")
            require(value == b"1", "missing fault")
            return
        require(time.monotonic() < deadline, "observer timeout")
        if exited:
            time.sleep(.01)
        else:
            exited = win.WaitForSingleObject(process, 10) == win.WAIT_OBJECT_0


def finish_process(process):
    if win.WaitForSingleObject(process, 0) == win.WAIT_OBJECT_0:
        return
    try:
        win.TerminateProcess(process, 5)
    except PermissionError:
        # The job may already be terminating it. Only the signalled
        # process handle below is sufficient evidence of exit.
        pass
    require(win.WaitForSingleObject(process, 5000) == win.WAIT_OBJECT_0, "observer cleanup timeout")


def close_handles(*handles):
    with ExitStack() as cleanup:
        for handle in handles:
            if handle:
                cleanup.callback(win.CloseHandle, handle)


def run_case(folder, mode):
    outer = startup.create(None, None)
    require(outer, "outer job")
    process = thread = None
    row = dict(mode=mode)
    try:
        cmd = [sys.executable, "-B", "-I", "-X", "utf8", HERE, mode]
        process, thread, _, _ = win.CreateProcess(
            sys.executable, subprocess.list2cmdline(cmd), None, None, False,
            startup.CREATE_SUSPENDED | subprocess.CREATE_NO_WINDOW, obs.environment(folder),
            str(folder), subprocess.STARTUPINFO())
        require(startup.assign(outer, process), "outer assignment")
        require(startup.resume(thread) == 1, "observer resume")
        marker = folder / (mode + ".armed")
        wait_for_marker(marker, process)
        expected = 21
        if mode.startswith("forced"):
            expected = 22
            require(accounting(outer).active >= (2 if mode == "forced-preassign" else 4), "not armed")
            win.TerminateProcess(process, expected)
        require(win.WaitForSingleObject(process, 10000) == win.WAIT_OBJECT_0 and
                win.GetExitCodeProcess(process) == expected, "observer exit")
        start = time.perf_counter()
        row.update(exit=expected, assigned=accounting(outer).total, remaining=drained(outer),
                   elapsed_ms=round(1000 * (time.perf_counter() - start), 3))
    finally:
        try:
            require(obs.terminate_group(outer, 5), "outer cleanup")
            row["post_cleanup"] = drained(outer)
            require(row["post_cleanup"] == 0, "harness residual")
        finally:
            try:
                if process:
                    finish_process(process)
            finally:
                close_handles(outer, thread, process)
    return row


def exercise(folder):
    obs.compile_probe(folder)
    obs.compile_cs(folder / "Blocked.exe", [HERE.with_name("Blocked.cs")], [], "Blocked")
    evidence = dict(observer=obs.digest(Path(obs.__file__)), harness=obs.digest(HERE), cases=[])
    for mode in MODES:
        evidence["cases"].append(run_case(folder, mode))
        (folder / "exit.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf8")
    return evidence["cases"]


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in MODES:
        sys.exit(2)
    sys.exit(disposable(sys.argv[1]))
