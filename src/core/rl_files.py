"""Windows-only handling of local directories, ordinary files and the writer lease."""
from contextlib import contextmanager, suppress
import ctypes
from ctypes import wintypes as w
import errno
import msvcrt
import os
from pathlib import Path
import re
import stat


class UnsafePath(Exception):
    """A directory, file, or volume could leave the trusted local scope."""


class _Info(ctypes.Structure):
    _fields_ = [("flags", w.DWORD), ("created", w.FILETIME), ("accessed", w.FILETIME),
                ("modified", w.FILETIME), ("volume", w.DWORD), ("high", w.DWORD),
                ("low", w.DWORD), ("links", w.DWORD), ("key_high", w.DWORD),
                ("key_low", w.DWORD)]


def _bind(name, result, *args):
    fn = getattr(_kernel, name)
    fn.argtypes = args
    fn.restype = result
    return fn


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_open = _bind("CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID,
              w.DWORD, w.DWORD, w.HANDLE)
_info = _bind("GetFileInformationByHandle", w.BOOL, w.HANDLE, ctypes.POINTER(_Info))
_close = _bind("CloseHandle", w.BOOL, w.HANDLE)
_type = _bind("GetDriveTypeW", w.UINT, w.LPCWSTR)
_volume = _bind("GetVolumeInformationW", w.BOOL, w.LPCWSTR, w.LPWSTR, w.DWORD,
                w.LPDWORD, w.LPDWORD, w.LPDWORD, w.LPWSTR, w.DWORD)

_INVALID = w.HANDLE(-1).value
_OPEN_REPARSE_POINT = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_OPEN_EXISTING = 3
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_TRAVERSE = 0x20
_SHARE_READ = 1
_SHARE_WRITE = 2
_DRIVE_FIXED = 3


def native(path):
    """Translate only canonical DOS paths at I/O boundaries, never grant access.

    The caller checks the volume, scope and parents separately. Keeping this
    prefix out of logical paths preserves identity, ancestry and stored names.
    """
    path = Path(path)
    raw = str(path)
    if (not re.match(r"^[A-Za-z]:\\", raw) or ":" in raw[2:]
            or any(part.endswith((".", " ")) for part in path.parts[1:])):
        raise UnsafePath
    units = len(raw.encode("utf-16le")) // 2
    if units + 4 >= 32767:
        raise UnsafePath
    return Path("\\\\?\\" + raw) if units >= 240 else path


def require_local(work):
    # Reject UNC paths before any metadata lookup. The host owns directory selection.
    if len(work.drive) != 2 or work.drive[1] != ":" or _type(work.anchor) != _DRIVE_FIXED:
        raise UnsafePath
    name = ctypes.create_unicode_buffer(64)
    if not _volume(work.anchor, None, 0, None, None, None, name, len(name)):
        raise ctypes.WinError(ctypes.get_last_error())
    if name.value != "NTFS":
        raise UnsafePath


def _acquire(path, *, directory=False, writable=False):
    # Never follow a reparse point. Check the opened handle itself before use.
    # A metadata-only directory handle does not participate in NTFS sharing.
    # Request traversal so denying FILE_SHARE_DELETE actually blocks renames.
    access = _FILE_TRAVERSE if directory else _GENERIC_READ
    share = _SHARE_READ
    flags = _OPEN_REPARSE_POINT
    if directory:
        flags |= _BACKUP_SEMANTICS
    if writable:
        access |= _GENERIC_WRITE
    if directory or writable:
        share |= _SHARE_WRITE
    handle = _open(str(native(path)), access, share, None, _OPEN_EXISTING, flags, None)
    if handle == _INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        result = _Info()
        if not _info(handle, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        if (result.flags & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or bool(result.flags & stat.FILE_ATTRIBUTE_DIRECTORY) != directory
                or not directory and result.links != 1):
            raise UnsafePath
        return handle
    except BaseException:
        _close(handle)
        raise


@contextmanager
def pin(directory):
    """Disallow deletion or renaming of a validated parent during access."""
    handle = _acquire(directory, directory=True)
    try:
        yield
    finally:
        _close(handle)


@contextmanager
def _cleanup(close, *args):
    """Report cleanup errors on success and preserve an active failure."""
    try:
        yield
    except BaseException:
        with suppress(OSError):
            close(*args)
        raise
    else:
        close(*args)


@contextmanager
def _stream(handle, *, writable=False):
    """Take ownership of one verified handle. Only the CRT closes it after transfer."""
    try:
        access = os.O_RDWR if writable else os.O_RDONLY
        fd = msvcrt.open_osfhandle(handle, access | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        _close(handle)
        raise
    # The descriptor outlives its unbuffered wrapper. Even if construction
    # or closing the wrapper fails, the CRT still owns exactly one close.
    with _cleanup(os.close, fd):
        stream = os.fdopen(fd, "r+b" if writable else "rb", buffering=0, closefd=False)
        with _cleanup(stream.close):
            yield stream


@contextmanager
def _file(path, *, writable=False):
    with _stream(_acquire(path, writable=writable), writable=writable) as stream:
        yield stream


def read(path, limit):
    with _file(path) as source:
        data = source.read(limit + 1)
        if len(data) > limit:
            raise ValueError("oversize")
        return data


@contextmanager
def lease(path):
    """A contending window keeps its read-only role until it closes."""
    with _file(path, writable=True) as lock:
        if os.fstat(lock.fileno()).st_size != 1:
            raise ValueError("writer lease")
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise
            yield False
        else:
            try:
                yield True
            finally:
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
