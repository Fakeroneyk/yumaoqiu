"""A lossless, bounded index object. Never an assertion that a source is live."""
from dataclasses import dataclass
from fractions import Fraction
import hashlib
from math import gcd
from struct import Struct
import sys

from rl_camera_history.changes import hex_id, require
from rl_camera_history.journal import _axis, _poll
from rl_timeline.index import Timeline


_MAGIC = b"RLAXIS01"
_HEADER = Struct("<8s16s32sBHIIIIQ")
_MAX_FRAMES = 20_000_000
MAX_BYTES = _HEADER.size + _MAX_FRAMES * 12


@dataclass(frozen=True, slots=True)
class Scope:
    """From the independently verified source registration, never the index header."""
    archive: str
    fingerprint: str
    stream: int
    rotation: int
    seal: str


@dataclass(frozen=True, slots=True)
class Reference:
    size: int
    sha256: str


def _checksum(body, cancelled):
    data = memoryview(body)
    result = hashlib.sha256()
    for offset in range(0, len(body), 2**20):
        _poll(cancelled)
        result.update(data[offset:offset + 2**20])
    return result.hexdigest()


def pack(video: Timeline, archive: str, rotation: int, *, cancelled=None):
    """The live owner calls this once on a verified source with a known presentation."""
    _poll(cancelled)
    seal = _axis(video, archive, rotation)
    scope = Scope(archive, video.fingerprint, video.stream, rotation, seal)
    clock = video.time_base
    last = video.duration / clock - (video._pts[-1] - video._pts[0])
    anchors = memoryview(video._anchors).cast("I")
    require(anchors.itemsize == 4 and 1 <= len(anchors) <= len(video) <= _MAX_FRAMES
            and last.denominator == 1 and 0 < last < 2**63, "axis limits")
    header = _HEADER.pack(_MAGIC, bytes.fromhex(archive), bytes.fromhex(video.fingerprint),
                          video.stream, rotation, clock.numerator, clock.denominator,
                          len(video), len(anchors), last.numerator)
    _poll(cancelled)
    body = b"".join((header, video._timestamps, video._anchors))
    ref = Reference(len(body), _checksum(body, cancelled))
    _poll(cancelled)
    return scope, ref, body


def _check_reference(ref):
    require(type(ref) is Reference and type(ref.size) is int
            and _HEADER.size + 12 <= ref.size <= MAX_BYTES, "axis object length")
    hex_id(ref.sha256)


def read_object(ref, bounded_read, *, cancelled=None):
    """Validate before any allocation or read. The owner supplies a pinned, bounded reader."""
    _check_reference(ref)
    require(callable(bounded_read), "axis reader")
    _poll(cancelled)
    body = bounded_read(ref.size)
    require(type(body) is bytes and len(body) == ref.size, "axis object length")
    require(_checksum(body, cancelled) == ref.sha256, "axis checksum")
    _poll(cancelled)
    return body


def _rows(times, anchors, last, cancelled):
    # Never sort, deduplicate, or infer a missing anchor from a frame position.
    require(anchors[0] == 0, "first anchor")
    position = 0
    for i, pts in enumerate(times):
        if i % 8192 == 0:
            _poll(cancelled)
        key = position < len(anchors) and i == anchors[position]
        if key:
            position += 1
        yield pts, key, last if i + 1 == len(times) else None
    require(position == len(anchors), "anchor order or bounds")


def _restore(scope, ref, body, *, cancelled=None):
    """Only for the internal replay step. The returned timeline has no live session."""
    _poll(cancelled)
    _check_reference(ref)
    require(type(scope) is Scope and type(body) is bytes and ref.size == len(body), "axis object length")
    require(sys.byteorder == "little" and type(scope.stream) is int and 0 <= scope.stream < 32
            and type(scope.rotation) is int and scope.rotation in (0, 90, 180, 270), "axis scope")
    hex_id(scope.seal)
    magic, archive, fp, stream, rotation, num, den, count, keys, last = _HEADER.unpack_from(body)
    require(magic == _MAGIC and archive.hex() == hex_id(scope.archive, 32)
            and fp.hex() == hex_id(scope.fingerprint) and stream == scope.stream
            and rotation == scope.rotation, "axis binding")
    require(0 < num < 2**31 and 0 < den < 2**31 and gcd(num, den) == 1
            and 1 <= keys <= count <= _MAX_FRAMES and 0 < last < 2**63
            and _HEADER.size + 8*count + 4*keys == len(body), "axis layout")
    require(ref.sha256 == _checksum(body, cancelled), "axis checksum")
    data = memoryview(body)
    offset = _HEADER.size + count*8
    times = data[_HEADER.size:offset].cast("q")
    anchors = data[offset:].cast("I")
    require(times.itemsize == 8 and anchors.itemsize == 4, "axis packing")
    video = Timeline(scope.fingerprint, stream, Fraction(num, den), _rows(times, anchors, last, cancelled))
    _poll(cancelled)
    require(_axis(video, scope.archive, rotation) == scope.seal, "axis registration")
    _poll(cancelled)
    return video
