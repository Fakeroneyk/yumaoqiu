"""Real isolated Windows line protocol. No packaged application or UI."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Timer
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/folder) for folder in ("src/core", "components", "tests/camera_archive",
                                                 "tests/camera_history_compat")]

import rl_files as files
from rl_wire import RESPONSE_LIMIT


def token():
    return uuid4().hex


def require(ok):
    if not ok:
        raise AssertionError("camera host protocol")


def batch(stack):
    base = ROOT/".local"/"218-archive"
    for p in (ROOT, base.parent, base):
        if p == base:
            base.mkdir(exist_ok=True)
        stack.enter_context(files.pin(p))
    work = Path(tempfile.mkdtemp(dir=base))
    stack.enter_context(files.pin(work))
    print("batch", work.name, flush=True)
    return work


def body(fp, view="events", event=None, offset=0, limit=2):
    return dict(fingerprint=fp, view=view, event=event, offset=offset, limit=limit)


def request(archive, rev, data, op="camera.history", key=None):
    return dict(v=1, op=op, id=key or token(), archive=archive, rev=rev, body=data)


class Client:
    def __init__(self, pipe):
        self.pipe = pipe
        reply = self.status()
        self.archive = reply["result"]["archive"]
        self.rev, self.reader = reply["rev"], reply["result"]["readOnly"]

    def send(self, req):
        self.pipe.stdin.write(json.dumps(req, separators=(",", ":")).encode() + b"\n")
        self.pipe.stdin.flush()
        line = self.pipe.stdout.readline(RESPONSE_LIMIT+2)
        require(line.endswith(b"\n") and len(line) <= RESPONSE_LIMIT+1)
        reply = json.loads(line)
        require(reply["id"] == req["id"] or reply["id"] is None and reply["error"] == "INVALID")
        return reply

    def status(self):
        return self.send(request(None, None, {}, "archive.status"))

    def start(self, data, **overrides):
        req = dict(request(self.archive, self.rev, data), **overrides)
        initial = self.send(req)
        require(initial["result"] == dict(state="running", phase="waiting", done=0, total=0)
                and initial["rev"] == req["rev"])
        return req

    def poll(self, req, cancel=False):
        return self.send(request(req["archive"], req["rev"], dict(operation=req["id"]),
                                 "library.cancel" if cancel else "library.progress"))

    def finish(self, req, cancel=False):
        until = time.monotonic()+125
        reply = self.poll(req, cancel)
        while reply.get("result", {}).get("state") == "running":
            require(time.monotonic() < until)
            time.sleep(.01)
            reply = self.poll(req)
        if reply.get("result", {}).get("state") == "history":
            row = reply["result"]
            require(reply["rev"] == req["rev"] and row["operation"] == req["id"]
                    and row["archive"] == req["archive"] and len(row["rows"]) <= row["limit"]
                    and all(row[k] == v for k, v in req["body"].items()))
        return reply

    def page(self, *args, **kwargs):
        return self.finish(self.start(body(*args, **kwargs)))["result"]


@contextmanager
def service(work):
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR")}
    with subprocess.Popen([sys.executable, "-B", "-X", "dev", "-W", "error", str(ROOT/"src/core/main.py")],
                          cwd=work, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as pipe:
        watchdog = Timer(180, pipe.kill)
        watchdog.start()
        try:
            yield Client(pipe)
        finally:
            try:
                pipe.stdin.close()
                require(pipe.wait(15) == 0 and not pipe.stdout.read() and not pipe.stderr.read())
            finally:
                watchdog.cancel()
                watchdog.join()
                if pipe.poll() is None:
                    pipe.kill()
