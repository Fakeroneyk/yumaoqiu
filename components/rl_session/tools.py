"""Hold both verified media tools for one trusted, single-threaded session."""
from contextlib import ExitStack, contextmanager, suppress
import io
import os
from pathlib import Path
import subprocess
import threading
import time

import rl_files as files
import rl_ingest as ingest
import rl_media as media
from rl_media import IngestError


_NAMES = ("ffprobe.exe", "ffmpeg.exe")
_PINS = tuple(media._SHA[name] for name in _NAMES)


def _arguments(name, args):
    # Only the package's probe, scan and frame readers supply these arguments.
    # Snapshot the fixed I/O options before calling cancellation hooks.
    media._require(type(args) is list)
    args = args.copy()
    media._require(all(type(s) is str and "\0" not in s for s in args))
    media._require(all(args.count(s) == 1 for s in ("-protocol_whitelist", "-i", "fd:")))
    start = args.index("-protocol_whitelist")
    media._require(args[start:start + len(media._INPUT)] == media._INPUT)
    if name == "ffmpeg.exe":
        media._require(args[-1] == "pipe:1" and args.count("pipe:1") == 1)
    else:
        media._require(args[-1] == "fd:")
    return args


def _end(child):
    if child.poll() is None:
        child.kill()
    child.wait()


class _Output(media._Output):
    """Only the stdout reader publishes progress. None means already expired."""

    def __init__(self):
        super().__init__()
        self.started = self.progress = self.updated

    def readline(self, n):
        # The base reader updates its timestamp even on EOF. Keep the last
        # actual progress separately, including gaps while the owner joins us.
        line = super().readline(n)
        now = time.monotonic()
        previous = self.progress
        if previous is not None:
            if now - previous >= media._TIMEOUT:
                self.progress = None
            elif line:
                self.progress = now
        return line

    def check_deadlines(self):
        now = time.monotonic()
        last = self.progress
        if last is None or now - last >= media._TIMEOUT or now - self.started >= 21600:
            raise IngestError("UNAVAILABLE", "timeout")


def _read(child, parse, check):
    def drain(fn, arg):
        try:
            fn(arg)
        except Exception:
            output.bad.set()

    # Reap before joining a potentially blocked reader. Unwind both pipes even
    # when a reader fails to start, without replacing the original exception.
    with (files._cleanup(child.stdout.close), files._cleanup(child.stderr.close),
          ExitStack() as joins, files._cleanup(_end, child)):
        output = _Output()
        output.channel = child.stdout
        for fn, arg in ((output.collect, parse), (output.errors, child.stderr)):
            worker = threading.Thread(target=drain, args=(fn, arg), name="rl-session-read", daemon=True)
            try:
                worker.start()
            finally:
                if worker.ident is not None:
                    joins.enter_context(files._cleanup(worker.join))
        while True:
            check()
            output.check_deadlines()
            media._require(not output.bad.is_set())
            try:
                media._require(child.wait(timeout=0.04) == 0)
                break
            except subprocess.TimeoutExpired:
                continue
    check()
    media._require(not output.bad.is_set() and output.value is not None)
    return output


class _Tools:
    def __init__(self, cancelled):
        self._directory = media._BIN
        self._table = media._SHA
        self._owner = threading.current_thread()
        self._cancelled = cancelled
        self._busy = False
        self._executables = {}

    def _configured(self):
        if (media._BIN is not self._directory or media._SHA is not self._table
                or not isinstance(self._directory, Path) or not self._directory.is_absolute()
                or type(self._table) is not dict or len(self._table) != len(_NAMES)
                or tuple(self._table.get(name) for name in _NAMES) != _PINS):
            raise IngestError("UNAVAILABLE", "tool")

    def _check(self, cancelled=None):
        self._configured()
        media._stop(self._cancelled)
        if cancelled is not None and cancelled is not self._cancelled:
            media._stop(cancelled)
        self._configured()
        if cancelled is not None and len(self._executables) != len(_NAMES):
            raise IngestError("UNAVAILABLE", "tool")
        return False

    @contextmanager
    def tool(self, name, cancelled):
        if type(name) is not str or name not in self._executables:
            raise IngestError("UNAVAILABLE", "tool")
        if threading.current_thread() is not self._owner or self._busy:
            raise IngestError("BUSY", "busy")
        media._require(callable(cancelled))
        self._busy = True
        try:
            self._check(cancelled)
            yield self._executables[name]
            self._check(cancelled)
        finally:
            self._busy = False

    def run(self, name, args, stream, parse, cancelled):
        if type(name) is not str or name not in _NAMES:
            raise IngestError("UNAVAILABLE", "tool")
        args = _arguments(name, args)
        media._require(callable(parse))
        with self.tool(name, cancelled) as exe, ingest._translate():
            if (not isinstance(stream, io.IOBase) or stream.closed or stream.writable()
                    or not stream.readable() or not stream.seekable()):
                raise IngestError("DENIED", "denied")
            identity = ingest._identity(ingest._handle(stream))

            def check():
                self._check(cancelled)
                if stream.closed or ingest._identity(ingest._handle(stream)) != identity:
                    raise IngestError("CONFLICT", "changed")

            stream.seek(0)
            check()
            try:
                child = subprocess.Popen(
                    [exe, "-v", "error", "-max_alloc", "268435456", *args],
                    stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    cwd=self._directory, env={"SystemRoot": os.environ["SystemRoot"]},
                    close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
                output = _read(child, parse, check)
            except (OSError, KeyError, RuntimeError):
                raise IngestError("UNAVAILABLE", "tool") from None
        # A successful wait, reader joins or the tool's final cancellation
        # callback may cross a deadline. Only recheck on the success path.
        output.check_deadlines()
        return output.value


@contextmanager
def locked(cancelled):
    """Keep the original _tool contexts and all ancestor pins through the last call."""
    media._require(callable(cancelled))
    tools = _Tools(cancelled)
    stack = ExitStack()
    try:
        tools._check()
        for name in _NAMES:
            exe = stack.enter_context(media._tool(name, tools._check))
            if exe != tools._directory / name:
                raise IngestError("UNAVAILABLE", "tool")
            tools._check()
            tools._executables[name] = exe
        yield tools
    except BaseException:
        tools._executables.clear()
        with suppress(OSError, RuntimeError):
            stack.close()
        raise
    else:
        tools._executables.clear()
        with ingest._translate():
            stack.close()
