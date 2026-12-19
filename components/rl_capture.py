"""One revocable camera sample borrowed from an open local archive."""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, replace
from fractions import Fraction
import os
from pathlib import Path
from threading import current_thread

from rl_archive import Archive, _names
import rl_ingest as ingest
from rl_library import LibraryError, argument, checked, check_cancel, require, valid_hash, valid_id
import rl_sources as records
from rl_session.session import open_session


BLOCK = 256 * 1024


@dataclass(frozen=True, slots=True)
class Info:
    start: Fraction
    stop: Fraction
    duration: Fraction
    frames: int
    size: int


@checked
def _target(db, archive, revision, fingerprint, cancelled, check_file=None):
    # Never bootstrap an archive or repair a receipt during a media read.
    check_cancel(cancelled)
    with ExitStack() as pins:
        # Keep the validated history open through the last cancellation
        # callback. Releasing it after replay would permit same-name edits.
        current, info, catalog = db._replay(pins, inspection_cancelled=cancelled)
        if archive != info["archive"]:
            raise LibraryError("DENIED", "denied")
        require(info["recordings"] == len(catalog.rows))
        if current != revision:
            raise LibraryError("STALE", "stale")
        target = catalog.recording(fingerprint)
        check_cancel(cancelled)
        if db._closed or db._root.parent != Path.cwd():
            raise LibraryError("DENIED", "expired")
        if check_file:
            check_file()
        # Replay takes its directory snapshot before reading the revision chain.
        # A second writer may have published in the meantime. Check the head
        # after the final callback, with no repair or status refresh.
        if (len(_names(db._root / "receipts")) != revision + 1
                or len(_names(db._root / "commits")) != revision + 1):
            raise LibraryError("STALE", "stale")
        return target


def _borrow(stack, work, archive, target):
    op, request, row = target
    if row["mode"] == "reference":
        path, mapping = records._origin(stack, work, archive, op, request, row)
        ingest._parents(path, stack)
    else:
        path, mapping = records._managed(stack, work, row), None
    source, size, confirm = records._hold(stack, path, ("CONFLICT", "changed"))
    if size != row["size"]:
        raise LibraryError("CONFLICT", "changed")

    def check_file():
        # Recheck mutable attributes with short-lived pins. The original
        # ancestor, mapping and source handles remain held for the full lease.
        with ExitStack() as checks:
            if mapping is None:
                records._managed(checks, work, row)
            else:
                records._location(checks, work, archive, op, row["fingerprint"])
                ingest._parents(path, checks)
                mapping()
            confirm()

    return source, check_file


class _Sample:
    def __init__(self, stack, window, guard):
        self._owner = current_thread()
        self._stack = stack
        self._window = window
        self._guard = guard
        self._busy = False
        clip = window.clip
        span = clip.audio.sample
        size = clip.stream.seek(0, os.SEEK_END)
        clip.stream.seek(0)
        if not 0 < size <= 64 * 1024 * 1024 or span.duration != clip.duration:
            raise LibraryError("INVALID", "format")
        self._info = Info(span.start, span.stop, span.duration, span.frames, size)

    def _revoke(self):
        self._window = None
        self._stack.close()

    def _check(self):
        if self._window is None:
            raise LibraryError("DENIED", "expired")

    @contextmanager
    def _access(self, valid=True):
        if self._busy or current_thread() is not self._owner:
            raise LibraryError("BUSY", "busy")
        self._check()
        self._busy = True
        malformed = False
        try:
            with ingest._translate():
                self._guard()
                self._check()
                # Even an invalid request must observe cancellation. A bad
                # range alone does not move the cursor or end a healthy lease.
                malformed = not valid
                argument(valid)
                yield self._window.clip
                self._guard()
                self._check()
        except BaseException:
            if not malformed:
                self._revoke()
            raise
        finally:
            self._busy = False

    @property
    def info(self):
        with self._access():
            return replace(self._info)

    def frame_at(self, position):
        valid = type(position) is Fraction and 0 <= position <= self._info.duration
        with self._access(valid) as clip:
            return clip.mapping.at(position)

    def read(self, offset, count):
        valid = (type(offset) is int and type(count) is int and 0 <= offset < 2**63
                 and 0 < count <= BLOCK and offset + count <= self._info.size)
        with self._access(valid) as clip:
            if clip.stream.seek(offset) != offset:
                raise LibraryError("UNAVAILABLE", "tool")
            data = clip.stream.read(count)
            if type(data) is not bytes or len(data) != count:
                raise LibraryError("UNAVAILABLE", "tool")
            return data


@contextmanager
def open_sample(db, archive, revision, fingerprint, position, cancelled, *, at_end=False):
    """Retain all pins until revocation. No file path or stream escapes this scope."""
    argument(type(db) is Archive and valid_id(archive) and valid_hash(fingerprint)
             and type(revision) is int and 0 <= revision < 10**12
             and type(position) is Fraction and position >= 0 and callable(cancelled)
             and type(at_end) is bool and (not at_end or position == 0))
    work = db._root.parent
    argument(work == Path.cwd())
    target = _target(db, archive, revision, fingerprint, cancelled)
    with ExitStack() as stack:
        with ingest._translate():
            source, check_file = _borrow(stack, work, archive, target)

            def guard():
                if _target(db, archive, revision, fingerprint, cancelled, check_file) != target:
                    raise LibraryError("STALE", "stale")

            # open_session hashes and decodes the same pinned source. The
            # completed clip is checked before any bytes can be delivered.
            session = stack.enter_context(open_session(source, fingerprint, cancelled))
            start = session.index.duration if at_end else position
            window = stack.enter_context(session.sample(start, work))
            access = _Sample(stack, window, guard)
            guard()
        try:
            yield access
        finally:
            access._revoke()
