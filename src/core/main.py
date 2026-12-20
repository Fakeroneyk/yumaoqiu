"""RallyLens archive service. The host owns the working directory and both pipes."""
from contextlib import closing
import errno
import os
import sys

from rl_archive import Archive
from rl_files import UnsafePath
from rl_imports import ImportSession, parse
from rl_wire import REQUEST_LIMIT, error, send, status_id


def dispatch(archive, data, session=None):
    try:
        token = status_id(data)
    except (ValueError, RecursionError):
        if session is None:
            return error(None, "INVALID")
        try:
            command = parse(data)
        except (ValueError, RecursionError):
            return error(None, "INVALID")
        return session.handle(command)
    if session is None:
        return _status(archive, token)
    with session.command() as available:
        if not available or session.busy:
            return error(token, "BUSY")
        return _status(archive, token)


def _status(archive, token):
    try:
        rev, result = archive.status()
        return {"id": token, "ok": True, "rev": rev, "result": result}
    except UnsafePath:
        return error(token, "DENIED")
    except OSError as exc:
        if exc.errno == errno.ENOSPC or exc.winerror in (39, 112):
            return error(token, "NO_SPACE")
        if exc.winerror in (32, 33):
            return error(token, "BUSY")
        if isinstance(exc, PermissionError):
            return error(token, "DENIED")
        return error(token, "UNAVAILABLE")
    except (ValueError, RecursionError):
        return error(token, "UNAVAILABLE")


def serve(source, output):
    with closing(Archive()) as archive, closing(ImportSession(archive)) as imports:
        ready = False
        while True:
            # Stop at the first excess byte. Only a CR at that position could
            # still introduce the second half of a valid CRLF terminator.
            line = source.readline(REQUEST_LIMIT + 1)
            if not line:
                return 0
            if len(line) == REQUEST_LIMIT + 1 and line.endswith(b"\r"):
                line += source.read(1)
            data = line.removesuffix(b"\n").removesuffix(b"\r")
            if len(data) > REQUEST_LIMIT or not line.endswith(b"\n"):
                send(output, error(None, "INVALID"))
                return 4
            response = dispatch(archive, data, imports if ready else None)
            if not ready and response["ok"]:
                ready = True
            send(output, response)


def main():
    if len(sys.argv) != 1:
        return 2
    try:
        # A buffered writer will try to flush a disconnected pipe again on
        # interpreter exit, leaking a runtime diagnostic and changing exit code.
        with os.fdopen(sys.stdout.fileno(), "wb", buffering=0, closefd=False) as output:
            return serve(sys.stdin.buffer, output)
    except (OSError, ValueError):
        # Channel failed. No traceback or data from the request may cross stderr.
        return 3


if __name__ == "__main__":
    sys.exit(main())
