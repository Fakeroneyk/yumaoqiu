"""Read one exact d10 quality row from an externally verified archive snapshot."""
from fractions import Fraction
import hashlib
import json
import re
from typing import NamedTuple

from rl_camera.intervals import Span
from rl_sample import SampleSpan
from rl_timeline.index import FrameKey, Timeline


_FIELDS = ("court", "feet", "far", "shake")
_PAGE = ("fingerprint", "supported", "total", "offset", "rows")
_ROW = ("clip", "version", "previous", "restore", "answers", "origins", "observed",
        "cameraVersion", "courtVersion")
_CLOCK = Fraction(1, 60000)
_LIMIT = 10**12
_PAGE_SIZE = 20
_MAX_OFFSET = 2**31-1


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _fields(obj, keys):
    _require(type(obj) is dict and all(type(k) is str for k in obj)
             and obj.keys() == set(keys), "quality fields")


def _clip(video, first):
    _require(type(video) is Timeline and video.time_base == _CLOCK, "quality clock")
    sample = SampleSpan(video, video.elapsed(first))
    sample.validate(video, first, sample.last)
    start = first.pts - video.key_at(0).pts
    stop = sample.end_pts - video.key_at(0).pts
    _require(0 <= start < stop < 2**63 and stop-start <= 600000, "quality ticks")
    clip = dict(stream=video.stream, startTicks=str(start), stopTicks=str(stop),
                firstPts=str(first.pts), frames=sample.frames)
    # Preserve the original clip ticks in the query. A partial last frame still
    # participates in the whole-span camera decision.
    span = Span.frames(video, video.ordinal(first), video.ordinal(sample.last)+1)
    return clip, span


class _Entry(NamedTuple):
    version: int
    previous: int
    restore: int
    answers: tuple[str, ...]
    origins: tuple[int, ...]


def _entry(row, clip):
    _fields(row, _ROW)
    _fields(row["clip"], clip)
    _require(all(type(row["clip"][key]) is type(value) and row["clip"][key] == value
                 for key, value in clip.items()), "quality clip")
    _require(row["cameraVersion"] is None and row["courtVersion"] is None, "existing association")
    version, previous, restore = row["version"], row["previous"], row["restore"]
    # Revision zero creates the archive. Import precedes every camera check.
    _require(all(type(v) is int and (v == 0 or 2 <= v < _LIMIT) for v in (version, previous, restore))
             and previous < version and (not restore or restore < previous), "quality versions")
    for field in ("answers", "origins"):
        _fields(row[field], _FIELDS)
    answers = tuple(row["answers"][k] for k in _FIELDS)
    origins = tuple(row["origins"][k] for k in _FIELDS)
    for answer, origin in zip(answers, origins):
        _require(type(answer) is str and answer in ("good", "adjust", "unknown")
                 and type(origin) is int and (origin == 0 or 2 <= origin <= version)
                 and (origin == 0) == (answer == "unknown"), "quality origin")
    _require(row["observed"] is (origins[-1] == version) and (clip["frames"] > 1 or not origins[-1]),
             "quality motion")
    if not previous:
        _require(any(origins) and all(v in (0, version) for v in origins), "initial answers")
    return _Entry(version, previous, restore, answers, origins)


def _check_previous(newer, older):
    _require(newer.previous == older.version and newer.answers != older.answers, "quality chain")
    if not newer.restore:
        for i, origin in enumerate(newer.origins):
            if origin not in (0, newer.version):
                _require(origin == older.origins[i] and newer.answers[i] == older.answers[i],
                         "inherited answer")


def _rows(archive, fingerprint, clip, read_page):
    offset, total = 0, None
    while total is None or offset < total:
        _require(offset <= _MAX_OFFSET, "quality history offset")
        body = dict(fingerprint=fingerprint, clip=clip.copy(), offset=offset)
        page = read_page(archive, body)
        _fields(page, _PAGE)
        _require(page["supported"] is True and type(page["fingerprint"]) is str
                 and page["fingerprint"] == fingerprint, "quality recording")
        _require(type(page["offset"]) is int and page["offset"] == offset
                 and type(page["total"]) is int and 0 < page["total"] < _LIMIT
                 and (total is None or total == page["total"]), "quality pagination")
        total = page["total"]
        rows = page["rows"]
        _require(type(rows) is list and len(rows) == min(_PAGE_SIZE, total-offset), "quality page size")
        for i, row in enumerate(rows):
            entry = _entry(row, clip)
            _require(entry.version >= total-offset-i+1, "impossible quality revision")
            yield entry, row
        offset += _PAGE_SIZE


def resolve(video: Timeline, archive: str, first: FrameKey, version: int, read_page) -> tuple[Span, str]:
    """Validate a complete clip history, including restores crossing page boundaries.

    The caller pins the archive revision and source timeline for all page reads.
    Only the requested original row contributes to the canonical digest.
    """
    _require(type(archive) is str and re.fullmatch("[0-9a-f]{32}", archive)
             and type(version) is int and 0 < version < _LIMIT and callable(read_page),
             "quality binding")
    clip, span = _clip(video, first)
    newer, digest = None, None
    restores = {}
    for entry, row in _rows(archive, video.fingerprint, clip, read_page):
        if newer is not None:
            _check_previous(newer, entry)
        # A restore must reproduce all four answers and their original revisions.
        # Keep only unresolved references across calls, never mutable page data.
        evidence = entry.answers, entry.origins
        if entry.version in restores:
            _require(restores.pop(entry.version) == evidence, "restored answers")
        if entry.restore:
            _require(restores.setdefault(entry.restore, evidence) == evidence, "inconsistent restores")
        if entry.version == version:
            raw = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
            digest = hashlib.sha256(raw).hexdigest()
        newer = entry
    _require(newer is not None and newer.previous == 0 and not restores and digest is not None,
             "incomplete quality history or missing version")
    return span, digest
