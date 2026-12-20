"""Bound pipe waits, including detector back-pressure and reads of a silent tool."""
import _winapi
from contextlib import contextmanager, ExitStack, suppress
import msvcrt
import os
import subprocess
import sys
from threading import Event, Thread


class Cancelled(Exception):
    pass


def poll(deadline, cancel):
    status = cancel()
    if type(status) is not bool:
        raise ValueError("cancellation state")
    if status:
        raise Cancelled()
    deadline.check()


def terminate(proc):
    if proc.poll() is None:
        proc.kill()


@contextmanager
def owned(proc):
    """Keep a failure from being replaced by flushing stdin to a dead receiver."""
    try:
        with proc:
            try:
                yield proc
            finally:
                terminate(proc)
                proc.wait()
                if proc.stdin is not None and not proc.stdin.closed and sys.exception() is not None:
                    # CRT may report EINVAL instead of EPIPE. Only suppress a
                    # late close failure while unwinding the original error.
                    with suppress(OSError):
                        proc.stdin.close()
    finally:
        # Popen.__exit__ waits and closes pipes, but leaves the Windows
        # process handle to GC. Tracebacks can otherwise keep it open.
        if isinstance(proc, subprocess.Popen) and proc.returncode is not None:
            proc._handle.Close()


def stopped():
    """The anonymous pipe is the stage's stdin. Activity or parent loss stops it."""
    try:
        return bool(_winapi.PeekNamedPipe(msvcrt.get_osfhandle(sys.stdin.fileno()), 0)[0])
    except BrokenPipeError:
        return True


def controlled(command, cwd, cancel):
    """Forward cancellation even while the caller is waiting for a large reply."""
    errors, replies = [], []
    read, write = os.pipe()
    with os.fdopen(read, "rb", buffering=0) as source, os.fdopen(write, "wb", buffering=0) as out:
        with owned(subprocess.Popen(command, cwd=cwd, stdin=source, stdout=subprocess.PIPE,
                                    close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)) as proc:
            source.close()

            def collect():
                try:
                    replies.append(proc.communicate()[0])
                except BaseException as error:
                    errors.append(error)

            # Python dispatches console signals on the main thread. Keep
            # blocking read-to-EOF in the collector, never in the polling loop.
            thread = Thread(target=collect, name="stage-control")
            try:
                thread.start()
                while thread.is_alive():
                    stop = cancel()
                    if type(stop) is not bool:
                        raise ValueError("cancellation state")
                    if stop:
                        try:
                            out.write(b"x")
                        except OSError:
                            out.close()
                        break
                    thread.join(0.025)
            finally:
                if sys.exception() is not None:
                    out.close()
                if thread.ident is not None:
                    thread.join()
            if errors:
                raise errors[0]
            return subprocess.CompletedProcess(command, proc.returncode, replies[0])


@contextmanager
def managed(decoder, detector, deadline, cancel):
    """Only signal these two children. Both must exit successfully before use."""
    with ExitStack() as stack:
        opened = []
        for start in (decoder, detector):
            poll(deadline, cancel)
            proc = stack.enter_context(owned(start()))
            opened.append(proc)

        stop, errors = Event(), []

        def guard():
            while not stop.wait(0.025):
                try:
                    poll(deadline, cancel)
                except BaseException as error:
                    errors.append(error)
                    try:
                        terminate(opened[0])
                    finally:
                        terminate(opened[1])
                    return

        thread = Thread(target=guard, name="stream-guard")
        try:
            thread.start()
            yield tuple(opened)
            for child in opened:
                if child.wait() != 0:
                    raise ValueError("unsuccessful child")
        finally:
            stop.set()
            if thread.ident is not None:
                thread.join()
            if errors:
                raise errors[0]
        poll(deadline, cancel)
