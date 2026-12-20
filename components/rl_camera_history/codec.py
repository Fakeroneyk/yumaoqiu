"""Exact JSON values for camera events under an externally bound source timeline.

The caller authenticates the complete timeline and decides which levels may be
submitted. No coercion of millisecond times, enum aliases or rounded geometry.
"""
from fractions import Fraction
import re

from rl_camera.intervals import Evidence, Level, Opinion, Risk, Span, partition
from rl_camera.plane import Plane, valid_plane
from rl_timeline.index import FrameKey, Timeline


_PTS = re.compile(r"0|-?[1-9][0-9]{0,18}")
_RATIO = re.compile(r"(0|-?[1-9][0-9]*)/([1-9][0-9]*)")
_LEVELS = {level.name: level for level in Level}


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _object(obj, *fields):
    _require(type(obj) is dict and all(type(k) is str for k in obj)
             and obj.keys() == set(fields), "event fields")


def _array(obj, size=None):
    _require(type(obj) is list and (size is None or len(obj) == size), "event array")
    return obj


def dump_key(video: Timeline, key: FrameKey) -> str:
    _require(type(video) is Timeline, "source timeline")
    video.ordinal(key)
    return str(key.pts)


def load_key(video: Timeline, obj) -> FrameKey:
    _require(type(video) is Timeline and type(obj) is str and _PTS.fullmatch(obj), "frame PTS")
    key = FrameKey(video.fingerprint, video.stream, int(obj), video.time_base)
    video.ordinal(key)
    return key


def dump_span(video: Timeline, span: Span) -> list:
    Span.bounds(span, video)
    return [dump_key(video, span.start), None if span.stop is None else dump_key(video, span.stop)]


def load_span(video: Timeline, obj) -> Span:
    left, right = _array(obj, 2)
    span = Span(load_key(video, left), None if right is None else load_key(video, right))
    span.bounds(video)
    return span


def _opinion_obj(video, opinion):
    return dict(event=opinion.event, scope=dump_span(video, opinion.scope), level=opinion.level.name,
                cut=None if opinion.cut is None else dump_key(video, opinion.cut), reason=opinion.reason)


def _opinion(video, obj):
    _object(obj, "event", "scope", "level", "cut", "reason")
    _require(type(obj["level"]) is str and obj["level"] in _LEVELS, "opinion level")
    cut = None if obj["cut"] is None else load_key(video, obj["cut"])
    return Opinion(obj["event"], load_span(video, obj["scope"]), _LEVELS[obj["level"]],
                   cut, obj["reason"])


def dump_opinion(video: Timeline, opinion: Opinion) -> dict:
    partition(video, Evidence(opinions=(opinion,)))
    return _opinion_obj(video, opinion)


def load_opinion(video: Timeline, obj) -> Opinion:
    opinion = _opinion(video, obj)
    partition(video, Evidence(opinions=(opinion,)))
    return opinion


def dump_evidence(video: Timeline, evidence: Evidence) -> dict:
    # Validate all levels together so even a superseded claim must keep its scope.
    partition(video, evidence)
    return dict(scans=[dump_span(video, s) for s in evidence.scans],
                stable=[dump_span(video, s) for s in evidence.stable],
                risks=[dict(span=dump_span(video, r.span), reason=r.reason) for r in evidence.risks],
                opinions=[_opinion_obj(video, o) for o in evidence.opinions])


def load_evidence(video: Timeline, obj) -> Evidence:
    _object(obj, "scans", "stable", "risks", "opinions")
    risks = []
    for risk in _array(obj["risks"]):
        _object(risk, "span", "reason")
        risks.append(Risk(load_span(video, risk["span"]), risk["reason"]))
    evidence = Evidence(tuple(load_span(video, s) for s in _array(obj["scans"])),
                        tuple(load_span(video, s) for s in _array(obj["stable"])),
                        tuple(risks), tuple(_opinion(video, o) for o in _array(obj["opinions"])))
    partition(video, evidence)
    return evidence


def _ratio(value):
    # Always include the denominator, including zero and whole values.
    return f"{value.numerator}/{value.denominator}"


def _fraction(obj):
    match = _RATIO.fullmatch(obj) if type(obj) is str else None
    _require(match is not None, "fraction syntax")
    value = Fraction(int(match[1]), int(match[2]))
    _require(_ratio(value) == obj, "unreduced fraction")
    return value


def _rows_obj(rows):
    return [[_ratio(n) for n in row] for row in rows]


def _rows(obj, height, width):
    return tuple(tuple(_fraction(n) for n in _array(row, width)) for row in _array(obj, height))


def dump_plane(plane: Plane) -> dict:
    _require(valid_plane(plane), "invalid calibration plane")
    return dict(corners=_rows_obj(plane.corners), matrix=_rows_obj(plane.matrix),
                net=_rows_obj(plane.net), holdout=[_rows_obj(pair) for pair in plane.holdout],
                tolerance=_ratio(plane.tolerance))


def load_plane(obj) -> Plane:
    _object(obj, "corners", "matrix", "net", "holdout", "tolerance")
    plane = Plane(_rows(obj["corners"], 4, 2), _rows(obj["matrix"], 3, 3),
                  _rows(obj["net"], 2, 2), tuple(_rows(pair, 2, 2) for pair in _array(obj["holdout"])),
                  _fraction(obj["tolerance"]))
    _require(valid_plane(plane), "invalid calibration plane")
    return plane
