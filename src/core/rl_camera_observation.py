"""Exact source frames acknowledged by one trusted holder. No paths or images retained."""
import json

import rl_media
from rl_library import LibraryError, argument, check_cancel, require
from rl_camera_history import changes
from rl_clip import preview
from rl_timeline import reader


_BATCH = 1024


def _allow(ok):
    if not ok:
        raise LibraryError("DENIED", "denied")


class Observed:
    """One bit per frame. At 20 million frames this is 2.5 MB, even out of order."""

    def __init__(self, scope, count, square_pixels):
        self.scope = scope
        self.square_pixels = square_pixels
        self.count = count
        self._bits = bytearray((count + 7) // 8)

    def mark(self, i):
        self._bits[i >> 3] |= 1 << (i & 7)

    def covers(self, start, stop):
        if not 0 <= start < stop <= self.count:
            return False
        # Only the two partial bytes need individual bit checks.
        while start < stop and start & 7:
            if not self._bits[start >> 3] & (1 << (start & 7)):
                return False
            start += 1
        while start < stop and stop & 7:
            stop -= 1
            if not self._bits[stop >> 3] & (1 << (stop & 7)):
                return False
        return start == stop or self._bits.count(255, start >> 3, stop >> 3) == (stop - start) // 8


def _square_pixels(source, stream, cancelled):
    rows = rl_media._run("ffprobe.exe", preview._STREAMS, source, preview._streams, cancelled)
    tracks = [r for r in rows if r["codec_type"] == "video" and not r["disposition"]["attached_pic"]]
    return (len(tracks) == 1 and tracks[0]["index"] == stream
            and tracks[0].get("sample_aspect_ratio") == "1:1")


def observe(source, recheck, video, scope, prior, keys, deliver, cancelled, current, survey):
    argument(type(keys) is tuple and 1 <= len(keys) <= _BATCH and callable(deliver))
    try:
        ordinals = tuple(video.ordinal(k) for k in keys)
    except (ValueError, TypeError, AttributeError):
        raise LibraryError("INVALID", "invalid") from None
    if prior is not None:
        _allow(prior.scope == scope and prior.count == len(video))
    square = survey and _square_pixels(source, video.stream, cancelled)
    seen = prior or Observed(scope, len(video), square)
    _allow(seen.square_pixels == square)
    count = 0
    with reader.open_video(source, video.fingerprint, cancelled) as live:
        actual = live.index
        require(actual.fingerprint == video.fingerprint and actual.stream == video.stream
                and actual.time_base == video.time_base and actual.duration == video.duration
                and actual._timestamps == video._timestamps and actual._anchors == video._anchors)
        for i in ordinals:
            check_cancel(cancelled)
            key = video.key_at(i)
            picture = live.read(key)
            require(type(picture) is reader.Picture and picture.key == key
                    and type(picture.width) is type(picture.height) is int
                    and 0 < picture.width <= 8192 and 0 < picture.height <= 8192
                    and type(picture.rgb24) is bytes and len(picture.rgb24) == picture.width * picture.height * 3)
            recheck()
            current()
            check_cancel(cancelled)
            accepted = deliver(picture)
            del picture
            argument(type(accepted) is bool)
            check_cancel(cancelled)
            recheck()
            if accepted:
                seen.mark(i)
                count += 1
    return seen, count


def _removed(seen, video, previous, replacement):
    if previous is None:
        return
    lo, hi = previous.bounds(video)
    if replacement is None:
        _allow(seen is not None and seen.covers(lo, hi))
        return
    left, right = replacement.bounds(video)
    for first, stop in ((lo, min(hi, left)), (max(lo, right), hi)):
        if first < stop:
            _allow(seen is not None and seen.covers(first, stop))


def validate(book, status, raw, read, scope, seen, cancelled):
    """Validate the frozen event on a private replay. Never publish its new view."""
    video = status.video
    if seen is not None:
        _allow(seen.scope == scope and seen.count == len(video))
    action = changes.load(video, json.loads(raw)["change"])
    prior = None
    if type(action) is changes.Adjust:
        prior = book.current_risk(action.scan, action.index)
    book.commit(raw, lambda: status, read_page=read, cancelled=cancelled)

    def covered(span):
        _allow(seen is not None and seen.covers(*span.bounds(video)))

    if type(action) is changes.Edit:
        if action.opinion.cut is None:
            covered(action.opinion.scope)
        else:
            i = video.ordinal(action.opinion.cut)
            _allow(seen is not None and seen.covers(i - 1, i + 1))
    elif type(action) is changes.Adjust:
        _removed(seen, video, prior, action.span)
    elif type(action) is changes.Confirm:
        covered(action.span)
    elif type(action) is changes.Survey:
        _allow(seen is not None and seen.square_pixels)
        for key in action.anchors:
            i = video.ordinal(key)
            _allow(seen.covers(i, i + 1))
    elif type(action) is changes.Link:
        covered(book.view.links[-1].sample)
    else:
        # These refer to validated history or a trusted analysis task. None
        # may turn a scanned range into a human confirmation of stability.
        _allow(type(action) in (changes.Adopt, changes.Undo, changes.Remove, changes.Scan))
