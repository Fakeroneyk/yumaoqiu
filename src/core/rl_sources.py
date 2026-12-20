"""Check one committed recording without exposing a reusable file grant."""
from contextlib import contextmanager, ExitStack
from pathlib import Path

import rl_files as files
import rl_ingest as ingest
from rl_library import LIMIT, LibraryError, _metadata, argument, encode, valid_hash, valid_id
from rl_wire import decode


def _hold(stack, path, changed):
    # Inspect before the data open to reject offline files without recalling them.
    stamp = ingest._snapshot(path)
    stream = stack.enter_context(files._file(path))

    def recheck():
        if ingest._identity(ingest._handle(stream)) != stamp or ingest._snapshot(path) != stamp:
            raise LibraryError(*changed)

    recheck()
    return stream, stamp[-1], recheck


def _location(stack, work, archive, op, fingerprint, *, create=False):
    files.require_local(work)
    for parent in reversed(work.parents):
        if parent != Path(work.anchor):
            stack.enter_context(files.pin(parent))
    stack.enter_context(files.pin(work))
    folder = work
    for part in ("origins", archive, fingerprint):
        folder = folder / part
        if create:
            try:
                files.native(folder).mkdir()
            except FileExistsError:
                pass
        if ingest._pin(folder, stack).flags & ingest._REJECT:
            raise files.UnsafePath
    return folder / (op + ".json")


def pin_destination(stack, work, archive, op, fingerprint):
    """Check each directory before descending and inspect any existing mapping before data access."""
    path = _location(stack, work, archive, op, fingerprint, create=True)
    try:
        ingest._snapshot(path)
    except FileNotFoundError:
        return


def _origin(stack, work, archive, op, request_hash, row):
    # Only the last committed import defines a candidate. Never scan for aliases.
    try:
        location = _location(stack, work, archive, op, row["fingerprint"])
        mapping, length, recheck = _hold(stack, location, ("UNAVAILABLE", "origin"))
        if length > LIMIT:
            raise ValueError
        raw = mapping.read(length + 1)
        value = decode(raw)
        if (len(raw) != length or encode(value) != raw or value.keys() != {"source", "request", "fingerprint"}
                or value["request"] != request_hash or value["fingerprint"] != row["fingerprint"]
                or type(value["source"]) is not str):
            raise ValueError
        path = ingest._canonical(value["source"])
        if path.name != row["name"]:
            raise ValueError
        recheck()
        return path, recheck
    except FileNotFoundError:
        raise LibraryError("MISSING", "origin") from None
    except (ValueError, RecursionError, ingest.IngestError):
        raise LibraryError("UNAVAILABLE", "origin") from None


def check_destination(stack, work, state, item):
    """Require the new mapping to pass the reader's checks before making the revision visible."""
    try:
        path, _ = _origin(stack, work, state["archive"], state["operation"], state["request"], item)
    except LibraryError as exc:
        # "origin" describes a broken committed reference during verification.
        # A rejected unpublished mapping leaves the previous reference intact.
        if exc.hint != "origin":
            raise
        raise LibraryError("UNAVAILABLE", "archive") from None
    if str(path) != item["source"]:
        raise LibraryError("CONFLICT", "changed")
    # A pinned directory cannot be renamed, but its Windows attributes can
    # change while the candidate settles, is decoded or is being hashed.
    ingest._parents(path, stack)
    if ingest._snapshot(path)[-1] != item["size"]:
        raise LibraryError("CONFLICT", "changed")


def _managed(stack, work, row):
    # Never consult "origins" or the original external file for a managed row.
    files.require_local(work)
    for parent in reversed(work.parents):
        if parent != Path(work.anchor):
            stack.enter_context(files.pin(parent))
    stack.enter_context(files.pin(work))
    folder = work
    for part in ("archive", "videos", row["fingerprint"]):
        folder = folder / part
        if ingest._pin(folder, stack).flags & ingest._REJECT:
            raise files.UnsafePath
    return folder / row["file"]


def _registered(locks, work, archive, op, request_hash, row):
    if row["mode"] == "reference":
        path, check_mapping = _origin(locks, work, archive, op, request_hash, row)
        ingest._parents(path, locks)
    else:
        path = _managed(locks, work, row)
        check_mapping = None
    source, size, check_source = _hold(locks, path, ("CONFLICT", "changed"))
    if size != row["size"]:
        raise LibraryError("CONFLICT", "changed")
    return path, source, size, check_mapping, check_source


def camera_stamp(source):
    """Only for a file whose content was verified under the current protection."""
    handle = ingest._handle(source)
    identity = ingest._identity(handle)
    try:
        usn = ingest._read_usn(handle, identity)
    except (OSError, ingest.IngestError):
        # References can be opened even where change numbers are unavailable.
        # Without two matching numbers we must check all bytes on each lookup.
        usn = None
    if ingest._identity(handle) != identity:
        raise LibraryError("CONFLICT", "changed")
    return identity, usn


@contextmanager
def hold_comparison(work, archive, op, request_hash, row, stamp, cancelled):
    """Pin the same committed mapping and video for just this display request."""
    argument(isinstance(work, Path) and work == Path.cwd() and valid_id(archive) and valid_id(op)
             and valid_hash(request_hash) and _metadata(row) and callable(cancelled))
    with ingest._translate(), ExitStack() as locks:
        ingest._stop(cancelled)
        _, source, size, mapping, current = _registered(locks, work, archive, op, request_hash, row)
        identity, usn = camera_stamp(source)
        if stamp[0] != identity:
            raise LibraryError("CONFLICT", "changed")
        if usn is None or stamp[1] is None:
            if ingest._digest(source, size, cancelled, lambda *_: None, "hash") != row["fingerprint"]:
                raise LibraryError("CONFLICT", "changed")
        elif stamp[1] != usn:
            raise LibraryError("CONFLICT", "changed")
        ingest._stop(cancelled)
        if mapping is not None:
            mapping()
        current()
        yield


@contextmanager
def _reading(work, archive, op, request_hash, row, cancelled, progress, *, inspect, camera=False, borrow_camera=False):
    argument(isinstance(work, Path) and work == Path.cwd() and valid_id(archive) and valid_id(op)
             and valid_hash(request_hash) and _metadata(row) and (inspect or row["mode"] == "reference")
             and callable(cancelled) and callable(progress))
    with ingest._translate(), ExitStack() as locks:
        ingest._stop(cancelled)
        path, source, size, check_mapping, check_source = _registered(locks, work, archive, op, request_hash, row)

        if inspect:
            from rl_inspection import describe
            # describe owns the full digest and probes this same borrowed file.
            if camera:
                result = describe(source, row["fingerprint"], cancelled, progress, camera=True)
            else:
                result = describe(source, row["fingerprint"], cancelled, progress)
        else:
            if ingest._digest(source, size, cancelled, progress, "hash") != row["fingerprint"]:
                raise LibraryError("CONFLICT", "changed")
            result = None

        if check_mapping is not None:
            check_mapping()
        check_source()
        ingest._stop(cancelled)

        def recheck():
            # Ancestors and both source handles remain pinned by the outer lease.
            with ExitStack() as fresh:
                if check_mapping is not None:
                    _location(fresh, work, archive, op, row["fingerprint"])
                    ingest._parents(path, fresh)
                    check_mapping()
                else:
                    _managed(fresh, work, row)
                check_source()

        if camera:
            # The caller checks at the publication point. Do not convert an
            # already committed revision to cancellation when releasing locks.
            yield (*result, recheck, source) if borrow_camera else (*result, recheck)
        else:
            yield result
            recheck()
            ingest._stop(cancelled)


def verified(work, archive, op, request_hash, row, cancelled, progress):
    """Hold both files and their parents until the caller rechecks its revision."""
    return _reading(work, archive, op, request_hash, row, cancelled, progress, inspect=False)


def inspected(work, archive, op, request_hash, row, cancelled, progress):
    """Lend the checked file only to the local media reader, never to the caller."""
    return _reading(work, archive, op, request_hash, row, cancelled, progress, inspect=True)
