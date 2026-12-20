"""Windows manual import. A selected file is never opened for write or by the renderer."""
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes as w
from dataclasses import dataclass, replace
import errno
import hashlib
import msvcrt
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import sys
import time
from uuid import uuid4

import rl_files as files
import rl_media as media
from rl_media import IngestError


_BLOCK = 4 * 1024 * 1024
_SAFE = (1 << 53) - 1
_DEVICE = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])", re.I)
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]')
_REJECT = (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE |
           stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM |
           0x40000 | 0x400000)  # RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS
_NO_RECALL = 0x00100000
_READ_ATTR = 0x80
_READ_FILE_USN_DATA = 0x000900EB  # FSCTL_READ_FILE_USN_DATA, single open file only
_ioctl = files._bind("DeviceIoControl", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID, w.DWORD,
                     w.LPVOID, w.DWORD, w.LPDWORD, w.LPVOID)
_DELETE = 0x10000
_CREATE_NEW = 1
_info_ex = files._bind("GetFileInformationByHandleEx", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID, w.DWORD)
_set_info = files._bind("SetFileInformationByHandle", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID, w.DWORD)


class _Basic(ctypes.Structure):
    _fields_ = [("created", ctypes.c_int64), ("accessed", ctypes.c_int64),
                ("modified", ctypes.c_int64), ("changed", ctypes.c_int64), ("flags", w.DWORD)]


@dataclass(frozen=True, repr=False)
class _Selection:
    path: Path
    identity: tuple
    size: int
    free: int
    name: str
    copy_bytes: int
    usn: int | None
    expected: str | None


@contextmanager
def _translate(*, staging=False):
    try:
        yield
    except files.UnsafePath:
        raise IngestError("DENIED", "denied") from None
    except OSError as exc:
        winerror = getattr(exc, "winerror", None)
        if winerror in (32, 33):
            raise IngestError("BUSY", "busy") from None
        if exc.errno == errno.ENOSPC or winerror in (39, 112):
            raise IngestError("NO_SPACE", "space") from None
        if isinstance(exc, FileNotFoundError):
            if staging:
                raise IngestError("UNAVAILABLE", "partial") from None
            raise IngestError("MISSING", "missing") from None
        if isinstance(exc, PermissionError):
            raise IngestError("DENIED", "denied") from None
        raise IngestError("UNAVAILABLE", "archive") from None


def _stop(cancelled):
    if cancelled():
        raise IngestError("DENIED", "cancelled")


def _wait(seconds, cancelled):
    target = time.monotonic() + seconds
    while True:
        _stop(cancelled)
        left = target - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(0.05, left))


def _available():
    return min(_SAFE, shutil.disk_usage(files.native(Path.cwd())).free)


def _canonical(raw):
    # Lexical checks precede even volume queries. Reject UNC, DOS devices,
    # alternate streams, normalized aliases and trailing-dot or space segments.
    if (type(raw) is not str or not re.match(r"^[A-Za-z]:\\", raw)
            or len(raw) >= 32768 or _INVALID.search(raw[3:].replace("\\", ""))):
        raise files.UnsafePath
    path = Path(raw)
    if str(path) != raw or not path.name or len(raw.encode("utf-16-le")) // 2 + 4 >= 32767:
        raise files.UnsafePath
    for name in path.parts[1:]:
        if (len(name.encode("utf-16-le")) > 510 or name[-1] in ". "
                or _DEVICE.fullmatch(name.split(".", 1)[0].rstrip(" "))):
            raise files.UnsafePath
    if path.suffix.lower() not in (".mp4", ".mov"):
        raise IngestError("INVALID", "format")
    return path


def _handle(stream):
    return msvcrt.get_osfhandle(stream.fileno())


def _details(handle):
    info = files._Info()
    if not files._info(handle, ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    return info


def _key(info):
    return info.volume, info.key_high, info.key_low


def _identity(handle):
    info = _details(handle)
    if info.flags & (_REJECT | stat.FILE_ATTRIBUTE_DIRECTORY) or info.links != 1:
        raise files.UnsafePath
    basic = _Basic()
    if not _info_ex(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
        raise ctypes.WinError(ctypes.get_last_error())
    # A fast same-length edit can leave even ChangeTime indistinguishable.
    return (*_key(info), basic.created, basic.modified, basic.changed, info.high << 32 | info.low)


def _parse_usn(raw, identity):
    # USN_RECORD_V2. Never decode or retain the file name returned by NTFS.
    if len(raw) >= 60:
        size, major, minor, number, usn, length, offset = struct.unpack_from("<IHHQ8xq24xHH", raw)
        if (size == len(raw) and (major, minor) == (2, 0)
                and number == (identity[1] << 32 | identity[2]) and usn > 0
                and offset == 60 and 0 < length <= 510 and length % 2 == 0
                and size == (offset + length + 7) & ~7):
            return usn
    raise IngestError("UNAVAILABLE", "unverified")


def _read_usn(handle, identity):
    buf = ctypes.create_string_buffer(4096)
    count = w.DWORD()
    if not _ioctl(handle, _READ_FILE_USN_DATA, None, 0, buf, len(buf), ctypes.byref(count), None):
        code = ctypes.get_last_error()
        if code in (2, 3, 5, 32, 33):
            raise ctypes.WinError(code)
        raise IngestError("UNAVAILABLE", "unverified")
    if count.value > len(buf):
        raise IngestError("UNAVAILABLE", "unverified")
    return _parse_usn(buf.raw[:count.value], identity)


def _selected_identity(handle, expected):
    value = _identity(handle)
    if expected is not None:
        # A relink is authorized solely for the archived content, never a new video.
        return value, None
    serial = _read_usn(handle, value)
    if _identity(handle) != value:
        raise IngestError("CONFLICT", "changed")
    return value, serial


@contextmanager
def _attributes(path):
    handle = files._open(str(files.native(path)), _READ_ATTR, 7, None, files._OPEN_EXISTING,
                         files._OPEN_REPARSE_POINT | _NO_RECALL, None)
    if handle == files._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        files._close(handle)


def _snapshot(path):
    with _attributes(path) as handle:
        return _identity(handle)


def _pin(path, stack):
    handle = files._acquire(path, directory=True)
    stack.callback(files._close, handle)
    return _details(handle)


def _parents(path, stack):
    work = Path.cwd()
    files.require_local(path)
    files.require_local(work)
    internals = [work, work.parent / "browser"]
    if getattr(sys, "frozen", False):
        internals.append(Path(sys.executable).parent.parent)
    forbidden = set()
    for internal in internals:
        if path.is_relative_to(internal):
            raise files.UnsafePath
        try:
            forbidden.add(_key(_pin(internal, stack)))
        except FileNotFoundError:
            if internal != work.parent / "browser":
                raise
    for parent in reversed(path.parents):
        if parent == Path(path.anchor):
            continue
        info = _pin(parent, stack)
        if info.flags & _REJECT or _key(info) in forbidden:
            raise files.UnsafePath


def prepare(path, *, expected=None):
    """Snapshot source metadata and estimate from local checkpoints without writing."""
    with _translate(), ExitStack() as stack:
        path = _canonical(path)
        _parents(path, stack)
        if expected is not None and (type(expected) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected)):
            raise IngestError("INVALID", "invalid")
        with _attributes(path) as handle:
            identity, usn = _selected_identity(handle, expected)
        size = identity[-1]
        if not 0 < size <= _SAFE:
            raise IngestError("INVALID", "format")
        selected = _Selection(path, identity, size, _available(), path.name, size, usn, expected)
        return replace(selected, copy_bytes=_estimate(selected))


def _unchanged(selection, source=None):
    original = selection.identity, selection.usn
    with _attributes(selection.path) as handle:
        if _selected_identity(handle, selection.expected) != original:
            raise IngestError("CONFLICT", "changed")
    if source is not None and _selected_identity(_handle(source), selection.expected) != original:
        raise IngestError("CONFLICT", "changed")


def _stable(selection, cancelled, progress, stack):
    _parents(selection.path, stack)
    _unchanged(selection)
    for _ in range(2):
        progress("waiting", 0, 0)
        _wait(3, cancelled)
        _stop(cancelled)
        _unchanged(selection)
    for backoff in (3, 6, 12, None):
        _stop(cancelled)
        _unchanged(selection)
        try:
            with ExitStack() as attempt, _translate():
                source = attempt.enter_context(files._file(selection.path))
                _unchanged(selection, source)
                progress("probe", 0, 0)
                _stop(cancelled)
                media.check(source, cancelled)
                _unchanged(selection, source)
                stack.enter_context(attempt.pop_all())
                return source
        except IngestError as exc:
            if backoff is None or exc.hint not in ("busy", "format", "timeout"):
                raise
        progress("retry", 0, 0)
        _wait(backoff, cancelled)


def _write(stream, data):
    view = memoryview(data)
    while view:
        count = stream.write(view)
        if not count:
            raise IngestError("UNAVAILABLE", "partial")
        view = view[count:]


@contextmanager
def _private(path, create, *, read_only=False):
    # All staged reads and writes use the same exclusive, non-inheritable
    # handle. No open-for-write call ever truncates an existing file.
    if read_only and create:
        raise ValueError("read-only staging")
    access = files._GENERIC_READ
    if not read_only:
        access |= files._GENERIC_WRITE | _DELETE
    handle = files._open(str(files.native(path)), access, 0, None, _CREATE_NEW if create else files._OPEN_EXISTING,
                         files._OPEN_REPARSE_POINT | _NO_RECALL, None)
    if handle == files._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        _identity(handle)
    except BaseException:
        files._close(handle)
        raise
    with files._stream(handle, writable=not read_only) as stream:
        yield stream


def _part(selection, stack, *, create=True):
    # The directory name reveals neither the source name nor its full path.
    staging = Path.cwd() / "staging"
    folder = staging / hashlib.sha256(str(selection.path).casefold().encode("utf8")).hexdigest()
    for directory in (staging, folder):
        # mkdir(exist_ok=True) would call is_dir and follow a planted link.
        if create:
            try:
                files.native(directory).mkdir()
            except FileExistsError:
                pass
        if _pin(directory, stack).flags & _REJECT:
            raise files.UnsafePath
    names = set(os.listdir(files.native(folder)))
    # Even a case-variant quarantine marker must prevent adoption on NTFS.
    markers = {name.casefold() for name in names if name.casefold().endswith(".invalid")}
    parts = [name for name in names if re.fullmatch(r"[0-9a-f]{32}\.part", name)
             and name + ".invalid" not in markers]
    if len(parts) > 1:
        raise IngestError("CONFLICT", "partial")
    return folder / (parts[0] if parts else uuid4().hex + ".part"), not parts


def _mark_invalid(path):
    # Never move, delete or append to an untrusted prefix. A new attempt can
    # create a sibling generation without adopting the rejected bytes.
    with _private(path.with_suffix(".part.invalid"), True) as marker:
        _write(marker, b"invalid\n")
        os.fsync(marker.fileno())
    raise IngestError("CONFLICT", "partial")


def _proof(selection, part, proof):
    return hashlib.sha256(repr(("rl1", _BLOCK, selection.identity,
                               _identity(_handle(part))[:4], _identity(_handle(proof))[:4])).encode()).digest()


def _checkpoint(size, header, part, proof):
    """Validate record shape and identities, leaving the proof just past its header."""
    length = os.fstat(part.fileno()).st_size
    recorded = os.fstat(proof.fileno()).st_size - len(header)
    count = (length + _BLOCK - 1) // _BLOCK
    if (length > size or recorded < 0 or recorded % 32
            or recorded // 32 not in (count, count - 1) or proof.read(len(header)) != header
            or (length < size and length % _BLOCK and recorded // 32 == count)):
        return None
    return length, count, recorded // 32


def _has_proof(part):
    # An open by name on NTFS can also succeed for a noncanonical alias.
    return part.with_suffix(".blocks").name in os.listdir(files.native(part.parent))


def _estimate(selection):
    # Credit only an identifiable, structurally plausible generation. Never
    # trust bytes until _resume compares them with the locked source.
    try:
        with ExitStack() as stack:
            path, fresh = _part(selection, stack, create=False)
            if not fresh and _has_proof(path):
                part = stack.enter_context(_private(path, False, read_only=True))
                proof = stack.enter_context(_private(path.with_suffix(".blocks"), False, read_only=True))
                state = _checkpoint(selection.size, _proof(selection, part, proof), part, proof)
                if state is not None:
                    length = state[0]
                    if length < selection.size:
                        length -= length % _BLOCK
                    return selection.size - length
    except (OSError, files.UnsafePath, IngestError):
        pass
    return selection.size


def _check_space(remaining):
    if _available() < remaining + 262144:
        raise IngestError("NO_SPACE", "space")


def _read_exact(stream, n):
    data = stream.read(n)
    if len(data) != n:
        raise IngestError("UNAVAILABLE", "partial")
    return data


def _digest(stream, size, cancelled, progress, phase):
    stream.seek(0)
    total = 0
    result = hashlib.sha256()
    while total < size:
        _stop(cancelled)
        data = _read_exact(stream, min(_BLOCK, size - total))
        result.update(data)
        total += len(data)
        progress(phase, total, size)
    _stop(cancelled)
    if stream.read(1):
        raise IngestError("CONFLICT", "changed")
    return result.hexdigest()


def _resume(path, selection, source, part, proof, fresh, digest, cancelled, progress):
    """Verify the entire prefix, including possible uncheckpointed bytes."""
    header = _proof(selection, part, proof)
    if fresh:
        _write(proof, header)
        os.fsync(proof.fileno())
        return 0
    state = _checkpoint(selection.size, header, part, proof)
    if state is None:
        _mark_invalid(path)
    size, count, recorded = state
    offset = 0
    for index in range(count):
        _stop(cancelled)
        chunk = min(_BLOCK, size - offset)
        previous = _read_exact(part, chunk)
        if previous != _read_exact(source, chunk):
            _mark_invalid(path)
        checksum = hashlib.sha256(previous).digest()
        if index < recorded:
            if proof.read(32) != checksum:
                _mark_invalid(path)
        elif chunk < _BLOCK and size != selection.size:
            # An interrupted short write has no completed block yet. Re-read
            # its verified prefix with the remainder at the next write.
            source.seek(offset)
            part.seek(offset)
            return offset
        else:
            _write(proof, checksum)
            os.fsync(proof.fileno())
        digest.update(previous)
        offset += chunk
        progress("verify", offset, selection.size)
    return offset


def _managed(selection, source, stack, cancelled, progress):
    path, fresh = _part(selection, stack)
    proof_path = path.with_suffix(".blocks")
    if fresh:
        _check_space(selection.size)
    elif not _has_proof(path):
        _mark_invalid(path)
    digest = hashlib.sha256()
    source.seek(0)
    with _private(path, fresh) as part, _private(proof_path, fresh) as proof:
        size = selection.size
        if not fresh:
            _check_space(0)
        offset = _resume(path, selection, source, part, proof, fresh, digest, cancelled, progress)
        if offset == size:
            _check_space(0)
        while offset < size:
            _stop(cancelled)
            _check_space(size - offset)
            chunk = _read_exact(source, min(_BLOCK, size - offset))
            digest.update(chunk)
            _write(part, chunk)
            os.fsync(part.fileno())
            _write(proof, hashlib.sha256(chunk).digest())
            os.fsync(proof.fileno())
            offset += len(chunk)
            progress("copy", offset, size)
        _stop(cancelled)
        if source.read(1):
            raise IngestError("CONFLICT", "changed")
        part_id = _identity(_handle(part))[:4]
        proof_id = _identity(_handle(proof))[:4]
        proof.seek(0)
        proof_hash = hashlib.file_digest(proof, "sha256").hexdigest()
    # NTFS finalizes write times at writer close. Pin a fresh read handle
    # and its full identity (including ChangeTime) across both final reads.
    with files._file(path) as target:
        staged_stamp = _identity(_handle(target))
        if staged_stamp[:4] != part_id:
            raise IngestError("CONFLICT", "partial")
        if _digest(target, size, cancelled, progress, "verify") != digest.hexdigest():
            _mark_invalid(path)
        if _digest(source, size, cancelled, progress, "hash") != digest.hexdigest():
            raise IngestError("CONFLICT", "changed")
    return path, digest.hexdigest(), staged_stamp, proof_id, proof_hash


def _discard_adopted(path, key, expected):
    # Called only after successful publication. If the archive moved the
    # staged file, or if its identity changed, leave the path untouched.
    try:
        with _private(path, False) as stream:
            handle = _handle(stream)
            if (_identity(handle)[:4] == key
                    and hashlib.file_digest(stream, "sha256").hexdigest() == expected):
                remove = w.BOOL(True)
                _set_info(handle, 4, ctypes.byref(remove), ctypes.sizeof(remove))
    except (OSError, files.UnsafePath):
        pass


def ingest(selection, mode, cancelled, progress, publish):
    """Hold directory and input locks through the caller's single commit."""
    if (not isinstance(selection, _Selection) or mode not in ("reference", "managed")
            or selection.expected is not None and mode != "reference"):
        raise IngestError("INVALID", "invalid")
    with ExitStack() as stack:
        with _translate():
            _stop(cancelled)
            source = _stable(selection, cancelled, progress, stack)
            staged = None
            if mode == "managed":
                with _translate(staging=True):
                    staged, fingerprint, stamp, proof_id, proof_hash = _managed(
                        selection, source, stack, cancelled, progress)
            else:
                fingerprint = _digest(source, selection.size, cancelled, progress, "hash")
                if selection.expected is not None and fingerprint != selection.expected:
                    raise IngestError("CONFLICT", "changed")
            progress("commit", 0, 0)
            _stop(cancelled)
            _unchanged(selection, source)
            if staged:
                with _translate(staging=True):
                    if _snapshot(staged) != stamp:
                        _mark_invalid(staged)
            item = dict(name=selection.name, size=selection.size, mode=mode, fingerprint=fingerprint,
                        source=str(selection.path), staged=str(staged) if staged else None)
        # A failed publication must propagate as-is. Never retry from here.
        result = publish(item)
        if staged:
            _discard_adopted(staged, stamp[:4], fingerprint)
            _discard_adopted(staged.with_suffix(".blocks"), proof_id, proof_hash)
        return result
