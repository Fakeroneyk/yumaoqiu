"""Silent experiment only. A generic INVALID from the ordinary writer is never retryable."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import hashlib
import os
import subprocess

from experiments.exp015.run import h
import rl_ingest as ingest
from rl_clip import writer


media = h.media


class ShortSeek(media.IngestError):
    """Clean exit with only the exact final frames of the requested interval."""

    def __init__(self, missing, suffix):
        super().__init__("INVALID", "format")
        self.missing = missing
        self.digest = hashlib.sha256(suffix).hexdigest()


def _checked(code, size, raw, pts):
    media._require(code == 0 and 0 < size <= writer._LIMIT and type(raw) is bytes)
    seen = raw.count(b"\n")
    media._require(0 < seen <= len(pts) and raw == h.expected_log(pts[-seen:]))
    if seen < len(pts):
        raise ShortSeek(len(pts) - seen, raw)
    return raw


def _read(pipe, limit):
    try:
        raw = pipe.read(limit + 1)
    except OSError:
        raise media.IngestError("UNAVAILABLE", "tool") from None
    media._require(len(raw) <= limit)
    return raw


def _run(exe, args, source, output, pts, check):
    source.seek(0)
    check()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="rl-seek-stats") as pool:
        try:
            child = subprocess.Popen([exe, *args], stdin=source, stdout=output, stderr=subprocess.PIPE,
                                     cwd=media._BIN, env={"SystemRoot": os.environ["SystemRoot"]},
                                     creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
        except (KeyError, OSError):
            raise media.IngestError("UNAVAILABLE", "tool") from None
        with h.files._cleanup(child.stderr.close), h.files._cleanup(writer._reap, child):
            try:
                stats = pool.submit(_read, child.stderr, 128 * len(pts))
            except (OSError, RuntimeError):
                raise media.IngestError("UNAVAILABLE", "tool") from None
            while True:
                check()
                media._require(writer._size(output) <= writer._LIMIT)
                if stats.done():
                    stats.result()
                try:
                    code = child.wait(timeout=0.04)
                    break
                except subprocess.TimeoutExpired:
                    continue
            raw = stats.result()
            check()
            return code, writer._size(output), raw


@contextmanager
def attempt(source, scratch, args, pts, check, tool):
    """Use the session's deadline and identity guard throughout all retries."""
    args = writer._arguments(args, len(pts))
    check()
    media._require(source.readable() and not source.writable() and source.seekable())
    short = None
    with ExitStack() as retained:
        with ingest._translate(staging=True):
            with writer._temporary(scratch, retained) as output:
                with tool("ffmpeg.exe", check) as exe:
                    code, size, raw = _run(exe, args, source, output, pts, check)
                check()
                try:
                    stats = _checked(code, size, raw, pts)
                except ShortSeek as exc:
                    short = exc
                else:
                    stream = retained.enter_context(writer._readonly(output))
            if short is None:
                stream.seek(0)
            check()
        if short is None:
            yield stream, stats
        with ingest._translate(staging=True):
            retained.close()
    # A cleanup error must take precedence over a possible fallback.
    if short is not None:
        raise short
