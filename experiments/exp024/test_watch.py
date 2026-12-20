"""Private Python helpers only. Never signal a process not created by the test."""
import _thread
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import unittest

import watch
from deadline import Deadline


def child(script):
    return subprocess.Popen([sys.executable, "-I", "-B", "-c", script], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=Path(__file__).resolve().parent, creationflags=subprocess.CREATE_NO_WINDOW)


def never():
    return False


class Watch(unittest.TestCase):
    def check_ended(self, processes):
        for proc in processes:
            self.assertIsNotNone(proc.poll())
            self.assertTrue(proc._handle.closed)
            self.assertTrue(proc.stdout.closed and proc.stderr.closed)
        self.assertFalse([t.name for t in threading.enumerate() if t.name == "stream-guard"])

    def test_pending_header_does_not_hide_original(self):
        def blocked():
            return subprocess.Popen([sys.executable, "-I", "-B", "-c", "import time;time.sleep(8)"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    creationflags=subprocess.CREATE_NO_WINDOW)

        for error in (watch.Cancelled(), ValueError("clock"), TimeoutError("timeout")):
            with self.assertRaises(type(error)) as caught:
                with watch.managed(blocked, blocked, Deadline(), never) as processes:
                    processes[1].stdin.write(bytes(25))
                    raise error
            self.assertIs(caught.exception, error)
            self.check_ended(processes)
            self.assertTrue(all(proc.stdin.closed for proc in processes))

    def test_process_control(self):
        cancel = threading.Event()
        command = [sys.executable, "-I", "-B", "-c",
                   "import sys,time;sys.path.insert(0,'.');import watch;"
                   "print('ready',flush=True);"
                   "limit=time.monotonic()+10;"
                   "exec('while not watch.stopped() and time.monotonic()<limit:\\n time.sleep(0.02)');"
                   "print('stopped')"]
        before = time.monotonic()
        timer = threading.Timer(.45, cancel.set)
        timer.start()
        try:
            result = watch.controlled(command, Path(__file__).resolve().parent, cancel.is_set)
        finally:
            timer.cancel()
            timer.join()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines(), [b"ready", b"stopped"])
        self.assertLess(time.monotonic()-before, 8)
        self.assertFalse(any(x.name == "stage-control" for x in threading.enumerate()))

    def test_main_thread_dispatch(self):
        # This queues the installed Python handler only in this test interpreter.
        stop = threading.Event()
        prev = signal.signal(signal.SIGINT, lambda *_: stop.set())
        command = [sys.executable, "-I", "-B", "-c",
                   "import sys,time;sys.path.insert(0,'.');import watch;"
                   "end=time.monotonic()+1.5;"
                   "exec('while not watch.stopped() and time.monotonic()<end:\\n time.sleep(0.02)');"
                   "print('cancelled' if watch.stopped() else 'late')"]
        trigger = threading.Timer(.4, _thread.interrupt_main)
        try:
            trigger.start()
            result = watch.controlled(command, Path(__file__).resolve().parent, stop.is_set)
        finally:
            trigger.join()
            signal.signal(signal.SIGINT, prev)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), b"cancelled")

    def test_parent_pipe_loss(self):
        import os
        read, write = os.pipe()
        os.close(write)
        with os.fdopen(read, "rb", buffering=0) as pipe:
            child_process = subprocess.run(
                [sys.executable, "-I", "-B", "-c",
                 "import sys;sys.path.insert(0,'.');import watch;print(watch.stopped())"],
                cwd=Path(__file__).resolve().parent, stdin=pipe, stdout=subprocess.PIPE, timeout=8,
                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(child_process.returncode, 0)
        self.assertEqual(child_process.stdout.strip(), b"True")

    def test_normal(self):
        with watch.managed(lambda: child("print('ok')"), lambda: child("pass"),
                           Deadline(), never) as processes:
            self.assertEqual(processes[0].stdout.read().strip(), b"ok")
        self.check_ended(processes)

    def test_abnormal_exit(self):
        for scripts in (("pass", "raise SystemExit(1)"), ("raise SystemExit(1)", "pass")):
            with self.assertRaises(ValueError):
                with watch.managed(lambda: child(scripts[0]), lambda: child(scripts[1]),
                                   Deadline(), never) as processes:
                    pass
            self.check_ended(processes)

    def test_stall(self):
        before = time.monotonic()
        slow = lambda: child("import time;time.sleep(15)")
        with self.assertRaises(TimeoutError):
            with watch.managed(slow, slow, Deadline(idle=.35), never) as processes:
                processes[0].stdout.read(1)
        self.check_ended(processes)
        self.assertLess(time.monotonic()-before, 8)

    def test_cancel_during_stall(self):
        event = threading.Event()
        slow = lambda: child("import time;time.sleep(15)")
        with self.assertRaises(watch.Cancelled):
            with watch.managed(slow, slow, Deadline(), event.is_set) as processes:
                event.set()
                processes[1].stdout.read(1)
        self.check_ended(processes)

    def test_launch_and_parse_failures(self):
        def failed():
            raise OSError("launch")

        live = []
        def first():
            live.append(child("import time;time.sleep(15)"))
            return live[-1]

        with self.assertRaises(OSError):
            with watch.managed(first, failed, Deadline(), never):
                self.fail()
        self.check_ended(live)
        with self.assertRaisesRegex(ValueError, "payload"):
            with watch.managed(first, first, Deadline(), never):
                raise ValueError("payload")
        self.check_ended(live)
        with self.assertRaises(watch.Cancelled):
            with watch.managed(failed, failed, Deadline(), lambda: True):
                self.fail()
