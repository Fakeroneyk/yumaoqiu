"""Camera deltas in the archive's single operation space. No renderer or path grants."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, fields
import errno
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from threading import current_thread
from uuid import uuid4

import rl_files as files
from rl_library import (LIMIT, LibraryError, argument, check_cancel, digest, encode, require,
                        valid_id, valid_hash, _existing, _folder, _store, publishing)
import rl_sources
from rl_media import IngestError

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "components"))
from rl_camera.intervals import Cancelled, Evidence, Level, Opinion, Risk, Section, Span
from rl_camera_history import changes
from rl_camera_history.journal import Access, Head, Journal
from rl_camera_history.review import Association
from rl_camera_store import axis, detached
from rl_timeline.index import FrameKey


# Only an internal service may pair an operation family with the displayed
# revision. A page number, raw event, sample or quality review is never a grant.
_ACTIONS = {
    "scan": changes.Scan, "adopt": changes.Adopt, "edit": changes.Edit,
    "adjust": changes.Adjust, "undo": changes.Undo, "confirm": changes.Confirm,
    "survey": changes.Survey, "remove": changes.Remove, "link": changes.Link,
}


@dataclass(frozen=True, slots=True)
class Intent:
    archive: str
    revision: int
    seal: str
    fingerprint: str
    head: Head | None
    action: type
    owner: object = field(default_factory=current_thread, repr=False)

    def verify(self, catalog, last, change):
        argument(any(type(change) is cls for cls in _ACTIONS.values()))
        if type(change) is not self.action:
            raise LibraryError("DENIED", "denied")
        self.verify_source(catalog, last)

    def verify_source(self, catalog, last):
        catalog.recording(self.fingerprint)
        branch = catalog.cameras.get(self.fingerprint)
        if last != (self.revision, self.seal) or (branch.head if branch else None) != self.head:
            raise LibraryError("STALE", "stale")


def admit(catalog, archive, last, rev, fp, head, kind, cancelled):
    argument(type(kind) is str and kind in _ACTIONS and type(head) is int and 0 <= head < 10**12)
    if rev != last[0]:
        raise LibraryError("STALE", "stale")
    catalog.recording(fp)
    branch = catalog.cameras.get(fp)
    if head != (branch.head.revision if branch else 0):
        raise LibraryError("STALE", "stale")
    # Never grant from cached presentation rows or a partial history.
    prior = history(catalog, fp, cancelled)
    return Intent(archive, rev, last[1], fp, prior.head if prior else None, _ACTIONS[kind])


@dataclass
class Branch:
    scope: axis.Scope
    ref: axis.Reference
    path: Path
    head: Head
    events: list = field(default_factory=list)


def request(archive, fp, raw):
    argument(valid_id(archive) and valid_hash(fp) and type(raw) is bytes and 0 < len(raw) <= LIMIT)
    return _request(archive, fp, digest(raw))


def _request(archive, fp, event):
    return digest(encode(dict(command="camera.save", archive=archive, fingerprint=fp, event=event)))


def _result(state):
    return dict(state="camera", fingerprint=state["fingerprint"], version=state["rev"],
                event=state["event"])


def _check_operation(state, raw, head):
    row = json.loads(raw)
    require(type(row) is dict and raw == encode(row)
            and row.keys() == {"archive", "axis", "format", "operation", "base", "previous", "parent", "change"}
            and row["format"] == "camera-review-1" and row["archive"] == state["archive"]
            and row["operation"] == state["operation"] and row["axis"] == state["axis"]
            and type(row["base"]) is int and row["base"] == state["rev"] - 1
            and type(row["previous"]) is int and row["previous"] == head.revision
            and row["parent"] == head.seal and type(row["change"]) is dict)


def apply(catalog, state, protect):
    """Verify the global and per-source chains. Defer bulk axis load until use or repair."""
    require(catalog.cameras is not None and state.keys() == {
        "archive", "format", "rev", "parent", "operation", "request", "fingerprint", "stream",
        "rotation", "axis", "index", "size", "previous", "prior", "event"})
    op, fp, event = state["operation"], state["fingerprint"], state["event"]
    require(valid_id(op) and op not in catalog.operations and valid_hash(fp) and fp in catalog.rows
            and valid_hash(event) and state["request"] == _request(state["archive"], fp, event)
            and type(state["stream"]) is int and 0 <= state["stream"] < 32
            and type(state["rotation"]) is int and state["rotation"] in (0, 90, 180, 270)
            and valid_hash(state["axis"]) and type(state["previous"]) is int)
    scope = axis.Scope(state["archive"], fp, state["stream"], state["rotation"], state["axis"])
    ref = axis.Reference(state["size"], state["index"])
    axis._check_reference(ref)
    root = protect(catalog.root/"videos", directory=True)
    video = protect(root/fp, directory=True)
    folder = protect(video/"camera", directory=True)
    path = protect(folder/(ref.sha256+".axis"))
    require(files.native(path).stat().st_size == ref.size)
    branch = catalog.cameras.get(fp)
    if branch is None:
        branch = Branch(scope, ref, path, Head(0, scope.seal))
        catalog.cameras[fp] = branch
    require(scope == branch.scope and ref == branch.ref
            and Head(state["previous"], state["prior"]) == branch.head)
    location = protect(folder/(event+".json"))
    raw = files.read(location, LIMIT)
    require(digest(raw) == event)
    _check_operation(state, raw, branch.head)
    branch.events.append((location, event))
    branch.head = Head(state["rev"], event)
    catalog.operations[op] = (state["request"], state["rev"], _result(state))


def _page(catalog, archive):
    def read(identity, body):
        require(identity == archive)
        return catalog.quality.page(body, catalog.editable_quality)
    return read


def _records(branch, cancelled):
    for path, expected in branch.events:
        check_cancel(cancelled)
        value = files.read(path, LIMIT)
        require(digest(value) == expected)
        yield value


def _index(branch, cancelled):
    return axis.read_object(branch.ref, lambda n: files.read(branch.path, n), cancelled=cancelled)


def history(catalog, fp, cancelled):
    """Only while archive._history still pins this snapshot's files and directories."""
    argument(valid_hash(fp) and callable(cancelled))
    if catalog.cameras is None:
        raise LibraryError("DENIED", "denied")
    catalog.recording(fp)
    check_cancel(cancelled)
    branch = catalog.cameras.get(fp)
    if branch is None:
        return None
    try:
        return detached.read_history(branch.scope, branch.ref, _index(branch, cancelled),
                                     tuple(_records(branch, cancelled)), branch.head,
                                     read_page=_page(catalog, branch.scope.archive), cancelled=cancelled)
    except Cancelled:
        raise LibraryError("DENIED", "cancelled") from None


# Only the detached, frozen display graph is eligible. A future detail type
# defaults to uncached. In particular a SurveyNote must never become a Survey.
_PAGE_BYTES = 1 << 20
_PAGE_CHUNK = 1 << 20
_DISPLAY_TYPES = frozenset((
    detached.History, detached.Event, detached.SurveyNote, axis.Scope, Head, Association,
    FrameKey, Evidence, Opinion, Risk, Section, Span, changes.Scan, changes.Adopt,
    changes.Edit, changes.Adjust, changes.Undo, changes.Confirm, changes.Remove, changes.Link,
))


def _small_history(model):
    """Conservatively charge repeated references each time. Stop at the budget."""
    left = _PAGE_BYTES

    def fits(value):
        nonlocal left
        left -= sys.getsizeof(value)
        if left < 0:
            return False
        kind = type(value)
        if kind in (str, int, type(None), Level):
            return True
        if kind is Fraction:
            return fits(value.numerator) and fits(value.denominator)
        if kind is tuple:
            return all(fits(item) for item in value)
        return kind in _DISPLAY_TYPES and all(fits(getattr(value, f.name)) for f in fields(kind))

    return type(model) is detached.History and fits(model)


def _verify_page_axis(branch, cancelled):
    """Recheck every byte under the replay pins without materializing the large index."""
    axis._check_reference(branch.ref)
    remaining = branch.ref.size
    checksum = sha256()
    with files._file(branch.path) as source:
        require(os.fstat(source.fileno()).st_size == remaining)
        while remaining:
            check_cancel(cancelled)
            size = min(remaining, _PAGE_CHUNK)
            chunk = source.read(size)
            require(len(chunk) == size)
            checksum.update(chunk)
            remaining -= size
        require(not source.read(1) and checksum.hexdigest() == branch.ref.sha256)
    check_cancel(cancelled)


def page_history(catalog, fp, cancelled, last, writer, previous):
    """Only for camera_page after full replay of this exact archive revision."""
    branch = catalog.cameras.get(fp)
    if branch is None:
        return None, None
    # Scope includes archive, recording, stream, orientation and registered axis.
    key = last, writer, branch.scope, branch.ref, branch.head
    if previous is not None and previous[0] == key:
        _verify_page_axis(branch, cancelled)
        return previous[1], previous
    model = history(catalog, fp, cancelled)
    return model, (key, model) if _small_history(model) else None


def verify_all(catalog):
    if catalog.cameras:
        for fp in catalog.cameras:
            history(catalog, fp, lambda: False)


class SourceLease:
    """One synchronous handoff. Only the already verified source can be retained."""

    __slots__ = ("_pins", "stamp")

    def __init__(self):
        self._pins = self.stamp = None

    def handoff(self, target):
        """Transfer only after all archive callbacks and version checks have passed."""
        argument(type(target) is SourceLease and target._pins is None and self._pins is not None)
        target._pins, self._pins = self._pins, None
        target.stamp, self.stamp = self.stamp, None

    def close(self):
        pins, self._pins = self._pins, None
        if pins is not None:
            try:
                pins.close()
            except IngestError as exc:
                raise LibraryError(exc.code, exc.hint) from None


@contextmanager
def _source(catalog, archive, fp, cancelled, progress, *, borrow=False, lease=None):
    """Keep exactly this committed origin (or managed file) through the last writer check."""
    op, request_hash, row = catalog.recording(fp)
    try:
        with ExitStack() as pins:
            reading = rl_sources._reading(catalog.root.parent, archive, op, request_hash, row, cancelled,
                                          progress, inspect=True, camera=True, borrow_camera=borrow)
            yield pins.enter_context(reading)
            # Keep the file and origin pinned during the final cancellation hook.
            # Never let an external context manager supply or open the source.
            if lease is not None:
                argument(type(lease) is SourceLease and lease._pins is None)
                lease._pins = pins.pop_all()
    except IngestError as exc:
        raise LibraryError(exc.code, exc.hint) from None
    except Cancelled:
        raise LibraryError("DENIED", "cancelled") from None


def _writer(catalog, archive, rev, fp, video, rotation, cancelled):
    # Both the established object and the freshly observed timeline are mandatory.
    branch = catalog.cameras.get(fp)
    read = _page(catalog, archive)
    scope, ref, body = axis.pack(video, archive, rotation, cancelled=cancelled)
    if branch is None:
        book = Journal(video, archive, rotation)
    else:
        require(scope == branch.scope and ref == branch.ref)
        require(_index(branch, cancelled) == body)
        book = Journal.replay(video, archive, rotation, tuple(_records(branch, cancelled)), branch.head,
                              read_page=read, cancelled=cancelled)
    return book, Access(archive, rev, book.head, video, rotation, True), read, (scope, ref, body)


@dataclass(frozen=True, slots=True)
class CompletedScan:
    """Kept by the archive. The caller gets only the identity of 'result'."""
    scope: axis.Scope
    count: int
    action: changes.Scan
    owner: object = field(default_factory=current_thread, repr=False)
    result: object = field(default_factory=object, repr=False)


def resolve(intent, seen, supplied, catalog, last):
    if type(seen) is CompletedScan:
        if supplied is not seen.result or seen.owner is not current_thread():
            raise LibraryError("DENIED", "denied")
        change = seen.action
    else:
        change = supplied
    intent.verify(catalog, last, change)
    if intent.action is changes.Scan and type(seen) is not CompletedScan:
        raise LibraryError("DENIED", "denied")
    return change


def scan(catalog, intent, cancelled, progress, current, lease=None):
    from rl_camera.detector import Detector
    from rl_timeline import sequential
    archive, fp = intent.archive, intent.fingerprint
    with _source(catalog, archive, fp, cancelled, progress, borrow=True, lease=lease) as live:
        video, rotation, recheck, source = live
        book, status, read, packed = _writer(catalog, archive, intent.revision, fp, video, rotation, cancelled)
        scope = packed[0]
        del packed
        count = 0
        owner = current_thread()
        size = None
        detector = Detector(video, rotation)

        def receive(picture):
            nonlocal count, size
            argument(current_thread() is owner and count < len(video))
            check_cancel(cancelled)
            if size is None:
                size = picture.width, picture.height
            argument(size == (picture.width, picture.height))
            detector.push(picture)
            count += 1
            progress("scan", count, len(video))
            check_cancel(cancelled)

        try:
            decoded = sequential.decode(source, video, receive, cancelled)
            argument(type(decoded) is int and decoded == count == len(video))
            check_cancel(cancelled)
            recheck()
            current()
            action = detector.finish()
            argument(type(action) is changes.Scan and action.evidence.scans == (Span.frames(video, 0, count),)
                     and not action.evidence.stable and action.level is Level.NORMAL)
            # Validate even the full envelope budget before handing out a result.
            # This scratch operation never leaves the private journal.
            raw = book.prepare(uuid4().hex, action, status)
            argument(len(raw) <= LIMIT)
            book.commit(raw, lambda: status, read_page=read, cancelled=cancelled)
        except (TypeError, ValueError, AttributeError, OverflowError, RecursionError):
            raise LibraryError("INVALID", "invalid") from None
        finally:
            detector.close()
        check_cancel(cancelled)
        recheck()
        return CompletedScan(scope, count, action)


@contextmanager
def _observation(catalog, intent, cancelled, progress, lease):
    archive, fp = intent.archive, intent.fingerprint
    with _source(catalog, archive, fp, cancelled, progress, borrow=True, lease=lease) as live:
        video, rotation, recheck, source = live
        _, _, _, packed = _writer(catalog, archive, intent.revision, fp, video, rotation, cancelled)
        scope = packed[0]
        del packed
        yield video, rotation, recheck, source, scope
        check_cancel(cancelled)
        recheck()


def observe(catalog, intent, prior, keys, deliver, cancelled, progress, current, lease=None):
    import rl_camera_observation as observation
    with _observation(catalog, intent, cancelled, progress, lease) as live:
        video, _, recheck, source, scope = live
        return observation.observe(source, recheck, video, scope, prior, keys, deliver, cancelled,
                                   current, intent.action is changes.Survey)


def frame(catalog, intent, prior, key, cancelled, progress, current, lease):
    from rl_camera_frame import Transfer
    import rl_camera_observation as observation
    with _observation(catalog, intent, cancelled, progress, lease) as live:
        video, rotation, recheck, source, scope = live
        transfer = None

        def capture(picture):
            nonlocal transfer
            transfer = Transfer(intent.archive, intent.revision, video.ordinal(picture.key), rotation, picture)
            return False  # A successful decode is never a presentation.

        seen, count = observation.observe(source, recheck, video, scope, prior, (key,), capture, cancelled,
                                          current, intent.action is changes.Survey)
        require(count == 0 and transfer is not None)
        lease.stamp = rl_sources.camera_stamp(source)
        return seen, transfer


def impact(catalog, intent, seen, change, cancelled, progress, lease=None):
    """Compare against the verified branch. No request, operation ID or publication."""
    import rl_camera_observation as observation
    archive, fp = intent.archive, intent.fingerprint
    with _source(catalog, archive, fp, cancelled, progress, borrow=True, lease=lease) as live:
        video, rotation, recheck, source = live
        book, status, read, packed = _writer(catalog, archive, intent.revision, fp, video, rotation, cancelled)
        scope = packed[0]
        del packed
        try:
            result = book.impact(change, lambda: status, read_page=read, cancelled=cancelled, limit=LIMIT)
            observation.verify(video, scope, seen, result.required, survey=intent.action is changes.Survey)
        except (TypeError, ValueError, AttributeError, OverflowError, RecursionError):
            raise LibraryError("INVALID", "invalid") from None
        check_cancel(cancelled)
        recheck()
        if lease is not None:
            lease.stamp = rl_sources.camera_stamp(source)
        return result


def pin_comparison(catalog, intent, stamp, cancelled, lease):
    op, request_hash, row = catalog.recording(intent.fingerprint)
    try:
        with ExitStack() as pins:
            pins.enter_context(rl_sources.hold_comparison(catalog.root.parent, intent.archive, op,
                                                         request_hash, row, stamp, cancelled))
            lease._pins = pins.pop_all()
    except IngestError as exc:
        raise LibraryError(exc.code, exc.hint) from None


def prepare(catalog, archive, rev, op, fp, change, cancelled, progress, *, admitted=False, seen=None,
            lease=None):
    if catalog.cameras is None:
        raise LibraryError("DENIED", "denied")
    if op in catalog.operations:
        raise LibraryError("CONFLICT", "conflict")
    with _source(catalog, archive, fp, cancelled, progress, lease=lease) as (video, rotation, recheck):
        book, status, read, packed = _writer(catalog, archive, rev, fp, video, rotation, cancelled)
        scope = packed[0]
        del packed
        try:
            raw = book.prepare(op, change, status)
            argument(len(raw) <= LIMIT)
            if admitted:
                import rl_camera_observation as observation
                observation.validate(book, status, raw, read, scope, seen, cancelled)
        except (TypeError, ValueError, AttributeError, OverflowError, RecursionError):
            raise LibraryError("INVALID", "invalid") from None
        check_cancel(cancelled)
        recheck()
        check_cancel(cancelled)
        return raw


def _store_axis(pins, target, body, cancelled):
    # Binary index size is bounded independently of the normal JSON object budget.
    if not _existing(target):
        temp = target.with_name(f".{uuid4().hex}.tmp")
        with files.native(temp).open("xb") as output:
            for i in range(0, len(body), 2**20):
                check_cancel(cancelled)
                chunk = memoryview(body)[i:i+2**20]
                if output.write(chunk) != len(chunk):
                    raise OSError(errno.EIO, "short index write")
            output.flush()
            os.fsync(output.fileno())
        with publishing(temp, target, body):
            check_cancel(cancelled)
    held = pins.enter_context(files._file(target))
    if held.read(len(body)+1) != body:
        raise LibraryError("CONFLICT", "conflict")


def stage(catalog, pins, state, item, cancelled):
    """Validate the entire proposed branch before publishing any of its objects."""
    fp, raw, progress = item
    archive, op, base = state["archive"], state["operation"], state["rev"] - 1
    video, rotation, recheck = pins.enter_context(_source(catalog, archive, fp, cancelled, progress))
    book, status, read, packed = _writer(catalog, archive, base, fp, video, rotation, cancelled)
    scope, ref, body = packed
    state.update(fingerprint=fp, stream=video.stream, rotation=rotation, axis=scope.seal,
                 index=ref.sha256, size=ref.size, previous=book.head.revision,
                 prior=book.head.seal, event=digest(raw))
    try:
        _check_operation(state, raw, book.head)
        receipt = book.commit(raw, lambda: status, read_page=read, cancelled=cancelled)
        require(receipt == Head(state["rev"], state["event"]))
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise LibraryError("INVALID", "invalid") from None
    require(book.find(raw) == receipt)
    check_cancel(cancelled)
    recheck()
    folder = _folder(pins, catalog.root, "videos", fp, "camera")
    _store_axis(pins, folder/(ref.sha256+".axis"), body, cancelled)
    check_cancel(cancelled)
    _store(pins, folder/(state["event"]+".json"), raw)
    return _result(state), recheck
