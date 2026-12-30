"""Single private delivery. No archive handles, callbacks or wire commands."""
from fractions import Fraction
from typing import NamedTuple

import rl_media
from rl_library import LibraryError, argument, digest, require
from rl_timeline.index import FrameKey


BLOCK_BYTES = 256 * 1024


def size_for(width, height):
    # The reader already gates the original probe before decoding. Apply its
    # pixel budget again to the result before retaining any ownership of it.
    require(type(width) is type(height) is int and 0 < width <= 8192 and 0 < height <= 8192
            and width * height <= rl_media._MAX_PIXELS)
    return width * height * 3


class FrameInfo(NamedTuple):
    """All scalar values. Identity, not value equality, binds subsequent reads."""
    archive: str
    revision: int
    ordinal: int
    rotation: int
    fingerprint: str
    stream: int
    pts: int
    numerator: int
    denominator: int
    width: int
    height: int
    size: int
    sha256: str

    @property
    def key(self):
        # Never expose the timeline's own frame key or time base.
        return FrameKey(self.fingerprint, self.stream, self.pts, Fraction(self.numerator, self.denominator))


class Block(NamedTuple):
    offset: int
    data: bytes
    receipt: object | None


class Transfer:
    """One immutable image, at most one pass. Only the holder sees its receipt."""

    def __init__(self, archive, revision, ordinal, rotation, picture):
        size = size_for(picture.width, picture.height)
        pixels = picture.rgb24
        require(type(pixels) is bytes and len(pixels) == size)
        require(type(rotation) is int and rotation in (0, 90, 180, 270))
        key = picture.key
        self.info = FrameInfo(archive, revision, ordinal, rotation, key.fingerprint, key.stream, key.pts,
                              key.time_base.numerator, key.time_base.denominator, picture.width, picture.height,
                              size, digest(pixels))
        self.pixels = pixels
        self.offset = 0
        self._receipt = None

    def take(self, info, offset):
        if info is not self.info or self.pixels is None:
            raise LibraryError("DENIED", "denied")
        argument(type(offset) is int and 0 <= offset < self.info.size)
        if offset != self.offset:
            raise LibraryError("DENIED", "denied")
        end = min(self.info.size, offset + BLOCK_BYTES)
        data = self.pixels[offset:end]
        self.offset = end
        if end == self.info.size:
            self.pixels = None
            self._receipt = object()
        return Block(offset, data, self._receipt)

    def confirm(self, receipt, checksum, visible):
        if (self._receipt is None or receipt is not self._receipt or visible is not True
                or type(checksum) is not str or checksum != self.info.sha256):
            raise LibraryError("DENIED", "denied")
        self._receipt = None
        return self.info.ordinal
