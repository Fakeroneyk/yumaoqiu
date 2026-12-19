"""Write one internal FFmpeg job to a private, revocable Windows file."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes as w
import os
from pathlib import Path
import secrets
import subprocess
import time

import rl_files as files
import rl_ingest as ingest
import rl_media as media
from rl_preview import mapping


_LIMIT = 64 * 1024 * 1024
_TIMEOUT = 120
_DELETE_ON_CLOSE = 0x04000000
_FILE_GENERIC_READ = 0x120089
_duplicate = files._bind("DuplicateHandle", w.BOOL, w.HANDLE, w.HANDLE, w.HANDLE,
                        ctypes.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD)
_self = files._bind("GetCurrentProcess", w.HANDLE)


def _arguments(args, frames):
    # The package constructs all filters and codec options. Check its I/O
    # contract on a snapshot before calling any cancellation hooks.
    media._require(type(frames) is int and 1 <= frames <= 1024 and type(args) is list)
    args = args.copy()
    media._require(all(type(arg) is str and "\x00" not in arg for arg in args))
    media._require(args[:2] == ["-v", "error"] and
                   args[-7:] == ["-fs", str(_LIMIT), "-f", "mp4", "-fd", "1", "fd:"])
    for option in ("-protocol_whitelist", "-i", "-stats_enc_pre:v", "-fs", "-fd", "pipe:2"):
        media._require(args.count(option) == 1)
    start = args.index("-protocol_whitelist")
    stats = args.index("-stats_enc_pre:v")
    media._require(args[start:start + len(media._INPUT)] == media._INPUT
                   and args.count("fd:") == 2 and start < stats
                   and args[stats + 1:stats + 2] == ["pipe:2"])
    return args


def _temporary(scratch, retained):
    if not isinstance(scratch, Path) or not scratch.name:
        raise files.UnsafePath
    path = ingest._canonical(str(scratch / ("clip-" + secrets.token_hex(16) + ".mp4")))
    files.require_local(path)
    for parent in reversed(path.parents):
        if parent != Path(path.anchor):
            retained.enter_context(files.pin(parent))
    access = files._GENERIC_READ | files._GENERIC_WRITE | ingest._DELETE
    flags = files._OPEN_REPARSE_POINT | _DELETE_ON_CLOSE
    handle = files._open(str(files.native(path)), access, 0, None, ingest._CREATE_NEW, flags, None)
    if handle == files._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    return files._stream(handle, writable=True)


def _readonly(output):
    proc = _self()
    result = w.HANDLE()
    if not _duplicate(proc, ingest._handle(output), proc, ctypes.byref(result),
                      _FILE_GENERIC_READ, False, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return files._stream(result.value)


def _collect(pipe, frames):
    # Only the reader can attest to EOF. Failure after the expected prefix
    # must still invalidate the job. PreviewMap checks the actual timestamps.
    rows = bytearray()
    try:
        for _ in range(frames):
            line = pipe.readline(129)
            media._require(type(line) is bytes and len(line) <= 128 and mapping._ROW.fullmatch(line))
            rows.extend(line)
        media._require(pipe.read(1) == b"")
    except OSError:
        raise media.IngestError("UNAVAILABLE", "tool") from None
    return bytes(rows)


def _size(output):
    # Never seek the writer. Its file position is shared with the muxer.
    info = ingest._details(ingest._handle(output))
    return info.high << 32 | info.low


def _reap(child):
    if child.poll() is None:
        child.kill()
    child.wait()


def _run(exe, args, frames, source, output, check):
    source.seek(0)
    check()
    workers = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rl-clip-stats")
    try:
        child = subprocess.Popen([exe, *args], stdin=source, stdout=output, stderr=subprocess.PIPE,
                                 cwd=media._BIN, env={"SystemRoot": os.environ["SystemRoot"]},
                                 creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
    except (OSError, KeyError):
        raise media.IngestError("UNAVAILABLE", "tool") from None
    # Failure must reap this child before joining a potentially blocked reader.
    # Close the pipe only after the worker has stopped using it.
    with files._cleanup(child.stderr.close), workers, files._cleanup(_reap, child):
        try:
            stats = workers.submit(_collect, child.stderr, frames)
        except (RuntimeError, OSError):
            raise media.IngestError("UNAVAILABLE", "tool") from None
        while True:
            check()
            media._require(_size(output) <= _LIMIT)
            if stats.done():
                stats.result()  # Don't let a rejected row leave a blocked writer.
            try:
                code = child.wait(timeout=0.04)
                break
            except subprocess.TimeoutExpired:
                continue
        media._require(code == 0)
        return stats.result()


def encode(source, scratch, args, frames, cancelled):
    """Borrow a locked input and yield a read-only stream plus encoder records."""
    return _encode(source, scratch, args, frames, cancelled, media._tool)


@contextmanager
def _encode(source, scratch, args, frames, cancelled, tool):
    deadline = time.monotonic() + _TIMEOUT
    args = _arguments(args, frames)
    with ExitStack() as retained:
        with ingest._translate():
            if source.closed or source.writable() or not source.readable() or not source.seekable():
                raise media.IngestError("DENIED", "denied")
            identity = ingest._identity(ingest._handle(source))

            def check():
                media._stop(cancelled)
                if time.monotonic() >= deadline:
                    raise media.IngestError("UNAVAILABLE", "timeout")
                if source.closed or ingest._identity(ingest._handle(source)) != identity:
                    raise media.IngestError("CONFLICT", "changed")
                return False

            check()
            with _temporary(scratch, retained) as output:
                with tool("ffmpeg.exe", check) as exe:
                    stats = _run(exe, args, frames, source, output, check)
                check()
                media._require(0 < _size(output) <= _LIMIT)
                stream = retained.enter_context(_readonly(output))
            # The reduced-rights duplicate shares the original file position.
            stream.seek(0)
            check()
        yield stream, stats
        # On exceptional exit the outer stack sees the caller's actual error.
        # Translate only our own normal cleanup, never the body of the caller.
        with ingest._translate():
            retained.close()
