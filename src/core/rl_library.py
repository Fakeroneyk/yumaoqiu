"""Immutable recording metadata and local-only source mappings for an Archive."""
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes as w
import errno
from functools import wraps
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

import rl_files as files
import rl_labels as labels
import rl_quality as quality
from rl_wire import decode

LIMIT = 1048576
ID = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")
_PART = re.compile(r"(?:source|[0-9a-f]{32})\.part")
_DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])", re.I)
_EXTENSIONS = (".mp4", ".mov")


class LibraryError(Exception):
    """Only the two fixed tokens may cross the pipe."""

    def __init__(self, code, hint):
        super().__init__(code, hint)
        self.code = code
        self.hint = hint


def checked(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._lock:
            try:
                return method(self, *args, **kwargs)
            except files.UnsafePath:
                raise LibraryError("DENIED", "denied") from None
            except OSError as exc:
                winerror = getattr(exc, "winerror", None)
                if exc.errno == errno.ENOSPC or winerror in (39, 112):
                    raise LibraryError("NO_SPACE", "space") from None
                if winerror in (32, 33):
                    raise LibraryError("BUSY", "busy") from None
                if isinstance(exc, FileExistsError):
                    raise LibraryError("CONFLICT", "conflict") from None
                if isinstance(exc, PermissionError):
                    raise LibraryError("DENIED", "denied") from None
                raise LibraryError("UNAVAILABLE", "archive") from None
            except (ValueError, RecursionError):
                raise LibraryError("UNAVAILABLE", "archive") from None
    return guarded


def argument(ok):
    if not ok:
        raise LibraryError("INVALID", "invalid")


def check_cancel(cancelled):
    if cancelled():
        raise LibraryError("DENIED", "cancelled")


def require(ok):
    if not ok:
        raise ValueError("invalid archive")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def read_json(path):
    raw = files.read(path, LIMIT)
    obj = decode(raw)
    require(raw == encode(obj))
    return obj, digest(raw)


def write_new(path, data):
    require(len(data) <= LIMIT)
    with files.native(path).open("xb") as output:
        if output.write(data) != len(data):
            raise OSError(errno.EIO, "short write")
        output.flush()
        os.fsync(output.fileno())
    require(files.read(path, len(data)) == data)


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value)


def valid_hash(value):
    return isinstance(value, str) and HASH.fullmatch(value)


def _component(name):
    return (isinstance(name, str) and name and len(name) <= 255
            and name[-1] not in ". " and not re.search(
                r'[<>:"/\\|?*\x00-\x1f\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]', name)
            and not _DEVICE.fullmatch(name.split(".", 1)[0].rstrip(" ")))


def _metadata(row):
    return (isinstance(row, dict) and row.keys() == {"fingerprint", "size", "name", "mode", "file"}
            and valid_hash(row["fingerprint"]) and type(row["size"]) is int
            and 0 < row["size"] <= 9007199254740991 and _component(row["name"])
            and Path(row["name"]).suffix.lower() in _EXTENSIONS
            and ((row["mode"] == "reference" and row["file"] is None) or
                 (row["mode"] == "managed" and row["file"] in ("source.mp4", "source.mov"))))


def _validate(item, work):
    argument(isinstance(item, dict) and item.keys() ==
             {"fingerprint", "size", "name", "mode", "source", "staged"})
    row = {k: item[k] for k in ("fingerprint", "size", "name", "mode")}
    argument(_component(row["name"]))
    row["file"] = ("source" + Path(row["name"]).suffix.lower()
                   if row["mode"] == "managed" else None)
    argument(_metadata(row))
    source = item["source"]
    argument(isinstance(source, str) and re.match(r"^[A-Za-z]:\\", source) and len(source) < 32768)
    path = Path(source)
    argument(str(path) == source and path.name == row["name"] and not path.is_relative_to(work)
             and all(_component(c) for c in path.parts[1:]))
    if row["mode"] == "managed":
        stage = item["staged"]
        argument(isinstance(stage, str))
        part = Path(stage)
        argument(str(part) == stage and part.parent.parent == work / "staging"
                 and HASH.fullmatch(part.parent.name) and _PART.fullmatch(part.name))
    else:
        argument(item["staged"] is None)
    return row


def _folder(stack, parent, *parts):
    # Create only one child at a time under an already pinned directory.
    for name in parts:
        parent = parent / name
        try:
            files.native(parent).mkdir()
        except FileExistsError:
            pass
        stack.enter_context(files.pin(parent))
    return parent


def _existing(path):
    try:
        files.native(path).lstat()
    except FileNotFoundError:
        return False
    return True


def _store(stack, path, data):
    if not _existing(path):
        tmp = path.with_name(f".{uuid4().hex}.tmp")
        write_new(tmp, data)
        with publishing(tmp, path, data):
            pass
    held = stack.enter_context(files._file(path))
    if held.read(len(data) + 1) != data:
        raise LibraryError("CONFLICT", "conflict")


class _Rename(ctypes.Structure):
    _fields_ = [("replace", w.BOOL), ("parent", w.HANDLE), ("length", w.DWORD),
                ("name", w.WCHAR * 1)]


_set_info = files._bind("SetFileInformationByHandle", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID, w.DWORD)
_DELETE = 0x10000
_FILE_RENAME_INFO = 3


@contextmanager
def _movable(path):
    # Open once. Hash and rename that same object, denying third-party writes and
    # path replacement across the otherwise vulnerable check-to-rename window.
    handle = files._open(str(files.native(path)), files._GENERIC_READ | _DELETE, files._SHARE_READ, None,
                         files._OPEN_EXISTING, files._OPEN_REPARSE_POINT, None)
    if handle == files._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = files._Info()
        if not files._info(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.links != 1 or info.flags & (stat.FILE_ATTRIBUTE_REPARSE_POINT |
                                            stat.FILE_ATTRIBUTE_DIRECTORY):
            raise files.UnsafePath
    except BaseException:
        files._close(handle)
        raise
    with files._stream(handle) as source:
        yield source


def _move(source, target):
    raw = str(files.native(target)).encode("utf-16-le")
    buf = ctypes.create_string_buffer(ctypes.sizeof(_Rename) + len(raw))
    info = _Rename.from_buffer(buf)
    info.length = len(raw)
    ctypes.memmove(ctypes.addressof(buf) + _Rename.name.offset, raw, len(raw))
    handle = msvcrt.get_osfhandle(source.fileno())
    # ReplaceIfExists and RootDirectory are both zero. This is a same-volume
    # NTFS rename, never a cross-device copy with source deletion.
    if not _set_info(handle, _FILE_RENAME_INFO, buf, len(buf)):
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def publishing(temp, target, data, *, retain=None):
    """Verify while excluding writers. Publish only if the caller exits normally."""
    with ExitStack() as local:
        # A commit still protects its name and bytes after it has been moved.
        # Retain the very same handle, with no close/reopen window.
        stack = local if retain is None else retain
        pending = stack.enter_context(_movable(temp))
        require(pending.read(len(data) + 1) == data)
        yield
        _move(pending, target)


def _intact(source, row, cancelled):
    if os.fstat(source.fileno()).st_size != row["size"]:
        return False
    source.seek(0)
    h = hashlib.sha256()
    while True:
        check_cancel(cancelled)
        chunk = source.read(2 ** 20)
        if not chunk:
            return source.tell() == row["size"] and h.hexdigest() == row["fingerprint"]
        h.update(chunk)


def _hold_video(stack, work, folder, row, staged, previous, cancelled):
    """Verify any existing copy. Never replace or silently downgrade it."""
    candidates = [folder / ("source" + ext) for ext in _EXTENSIONS]
    existing = [p for p in candidates if _existing(p)]
    already_managed = previous is not None and previous["mode"] == "managed"
    if already_managed:
        require(existing == [folder / previous["file"]])
        row["mode"], row["file"] = "managed", previous["file"]
    if row["mode"] == "reference":
        return
    if len(existing) > 1:
        raise LibraryError("CONFLICT", "conflict")
    if existing:
        target = existing[0]
        held = stack.enter_context(files._file(target))
        if not _intact(held, row, cancelled):
            raise LibraryError("CONFLICT", "conflict")
        row["file"] = target.name
        return

    part = Path(staged)
    stack.enter_context(files.pin(work / "staging"))
    stack.enter_context(files.pin(part.parent))
    target = folder / row["file"]
    with _movable(part) as locked:
        if not _intact(locked, row, cancelled):
            raise LibraryError("CONFLICT", "changed")
        check_cancel(cancelled)
        prior = os.fstat(locked.fileno())
        _move(locked, target)
    held = stack.enter_context(files._file(target))
    require(os.path.samestat(prior, os.fstat(held.fileno())))
    require(_intact(held, row, cancelled))


def annotation_hash(archive, item):
    return digest(encode(dict(op="library.annotate", archive=archive, body=item)))


def relink_hash(archive, selection, fingerprint):
    body = dict(selection=selection, fingerprint=fingerprint, mode="reference")
    return digest(encode(dict(op="library.relink", archive=archive, body=body)))


class Catalog:
    """Replay imports and manual changes without reordering edited recordings."""

    def __init__(self, root, *, editable_labels=False, editable_quality=False):
        self.root = root
        self.operations = {}
        self.rows = {}
        self.locations = {}
        self.editable_labels = editable_labels
        self.labels = labels.Labels()
        self.editable_quality = editable_quality
        self.quality = quality.History()
        self.cameras = None

    def apply(self, state, verify_copy, protect):
        require(state.keys() == {"archive", "format", "rev", "parent", "operation",
                                 "request", "fingerprint", "record"})
        op, request = state["operation"], state["request"]
        fp, record = state["fingerprint"], state["record"]
        require(valid_id(op) and op not in self.operations and valid_hash(request)
                and valid_hash(fp) and valid_hash(record))
        videos = protect(self.root / "videos", directory=True)
        folder = protect(videos / fp, directory=True)
        row, actual = read_json(protect(folder / (record + ".json")))
        require(record == actual and _metadata(row) and row["fingerprint"] == fp)
        previous = self.rows.pop(fp, None)
        if previous is not None:
            require(previous["size"] == row["size"])
            if previous["file"]:
                require(previous["file"] == row["file"])
        if row["mode"] == "managed":
            with files._file(protect(folder / row["file"])) as source:
                require(os.fstat(source.fileno()).st_size == row["size"])
                if verify_copy:
                    require(_intact(source, row, lambda: False))
        self.rows[fp] = row
        self.locations[fp] = op, request
        result = dict(fingerprint=fp, mode=row["mode"], duplicate=previous is not None,
                      recordings=len(self.rows))
        self.operations[op] = (request, state["rev"], result)

    def recording(self, fingerprint):
        if fingerprint not in self.rows:
            raise LibraryError("MISSING", "missing")
        row = self.rows[fingerprint]
        op, request = self.locations[fingerprint]
        return op, request, row.copy()

    def reference(self, fingerprint):
        entry = self.recording(fingerprint)
        if entry[2]["mode"] != "reference":
            raise LibraryError("DENIED", "denied")
        return entry

    def apply_annotation(self, state, protect):
        require(self.editable_labels and state.keys() == {
            "archive", "format", "rev", "parent", "operation", "request", "fingerprint", "annotation"})
        op, request = state["operation"], state["request"]
        fp, record = state["fingerprint"], state["annotation"]
        require(valid_id(op) and op not in self.operations and valid_hash(request)
                and valid_hash(fp) and fp in self.rows and valid_hash(record))
        videos = protect(self.root / "videos", directory=True)
        folder = protect(videos / fp, directory=True)
        items = protect(folder / "items", directory=True)
        body, actual = read_json(protect(items / (record + ".json")))
        require(actual == record and body.keys() == {"fingerprint", "version", "labels"}
                and body["fingerprint"] == fp and request == annotation_hash(state["archive"], body))
        self.labels.apply(fp, body["version"], body["labels"], state["rev"])
        result = dict(fingerprint=fp, version=state["rev"], recordings=len(self.rows))
        self.operations[op] = (request, state["rev"], result)

    def prepare_annotation(self, stack, state, body):
        if not self.editable_labels:
            raise LibraryError("DENIED", "denied")
        fp = body["fingerprint"]
        if fp not in self.rows:
            raise LibraryError("MISSING", "missing")
        version, current, _ = self.labels.current(fp)
        if version != body["version"]:
            raise LibraryError("STALE", "stale")
        argument(body["labels"] != current)
        target = _folder(stack, self.root, "videos", fp, "items")
        data = encode(body)
        state.update(fingerprint=fp, annotation=digest(data))
        _store(stack, target / (state["annotation"] + ".json"), data)
        return dict(fingerprint=fp, version=state["rev"], recordings=len(self.rows))

    def _quality_event(self, state, body):
        fp = state["fingerprint"]
        require(type(body) is dict and body.get("fingerprint") == fp and fp in self.rows)
        require(state["request"] == quality.request_hash(state["archive"], body))
        require(body.get("sample") != state["operation"])
        self.quality.append(body, state["rev"])
        return dict(state="saved", fingerprint=fp, version=state["rev"], recordings=len(self.rows))

    def apply_quality(self, state, protect):
        require(self.editable_quality and state.keys() == {
            "archive", "format", "rev", "parent", "operation", "request", "fingerprint", "quality"})
        op, request = state["operation"], state["request"]
        fp, record = state["fingerprint"], state["quality"]
        require(valid_id(op) and op not in self.operations and valid_hash(request)
                and valid_hash(fp) and fp in self.rows and valid_hash(record))
        videos = protect(self.root / "videos", directory=True)
        folder = protect(videos / fp, directory=True)
        items = protect(folder / "quality", directory=True)
        body, actual = read_json(protect(items / (record + ".json")))
        require(actual == record)
        result = self._quality_event(state, body)
        self.operations[op] = (request, state["rev"], result)

    def prepare_quality(self, stack, state, body):
        if not self.editable_quality:
            raise LibraryError("DENIED", "denied")
        fp = body["fingerprint"]
        if fp not in self.rows:
            raise LibraryError("MISSING", "missing")
        if self.quality.current(body) != body["version"]:
            raise LibraryError("STALE", "stale")
        data = encode(body)
        state.update(fingerprint=fp, quality=digest(data))
        try:
            # This catalog belongs only to the attempted write. A fresh replay
            # before publication still has to match the expected archive head.
            result = self._quality_event(state, body)
        except ValueError:
            raise LibraryError("INVALID", "invalid") from None
        target = _folder(stack, self.root, "videos", fp, "quality")
        _store(stack, target / (state["quality"] + ".json"), data)
        return result

    def find(self, op, request_hash, *, camera=False):
        argument(valid_id(op) and valid_hash(request_hash))
        if op in self.operations:
            request, rev, result = self.operations[op]
            if request != request_hash or (result.get("state") == "camera") != camera:
                raise LibraryError("CONFLICT", "conflict")
            return rev, result
        return None

    def page(self, offset, limit):
        argument(type(offset) is int and 0 <= offset <= 2147483647
                 and type(limit) is int and 1 <= limit <= 50)
        records = list(reversed(self.rows.values()))[offset:offset + limit]
        return [{k: row[k] for k in ("fingerprint", "mode", "name", "size")} for row in records]

    def prepare(self, stack, state, item, cancelled):
        work = self.root.parent
        row = _validate(item, work)
        fp = row["fingerprint"]
        previous = self.rows.get(fp)
        require(previous is None or previous["size"] == row["size"])
        check_cancel(cancelled)
        folder = _folder(stack, self.root, "videos", fp)
        _hold_video(stack, work, folder, row, item["staged"], previous, cancelled)
        check_cancel(cancelled)
        data = encode(row)
        state["fingerprint"], state["record"] = fp, digest(data)
        _store(stack, folder / (state["record"] + ".json"), data)
        # Only this device knows absolute paths. A missing mapping after migration
        # must never invalidate the portable recording or its history.
        origins = _folder(stack, work, "origins", state["archive"], fp)
        local = encode(dict(source=item["source"], request=state["request"], fingerprint=fp))
        _store(stack, origins / (state["operation"] + ".json"), local)
        return dict(fingerprint=fp, mode=row["mode"], duplicate=previous is not None,
                    recordings=len(self.rows) + int(previous is None))
