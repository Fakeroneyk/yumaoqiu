"""Typed requests. Frames always belong to the enclosing journal's source."""
from dataclasses import dataclass
import re

from rl_camera.intervals import Evidence, Level, Opinion, Span
from rl_camera.plane import Plane
from rl_timeline.index import FrameKey
from . import codec


@dataclass(frozen=True, slots=True)
class Scan:
    engine: str
    parameters: str
    level: Level
    evidence: Evidence


@dataclass(frozen=True, slots=True)
class Adopt:
    scan: int


@dataclass(frozen=True, slots=True)
class Edit:
    opinion: Opinion


@dataclass(frozen=True, slots=True)
class Adjust:
    """A replacement or dismissal of one particular raw risk, never all overlaps."""
    scan: int
    index: int
    span: Span | None


@dataclass(frozen=True, slots=True)
class Undo:
    edit: int


@dataclass(frozen=True, slots=True)
class Confirm:
    span: Span


@dataclass(frozen=True, slots=True)
class Survey:
    extent: Span
    anchors: tuple[FrameKey, ...]
    target: str
    direction: str
    plane: Plane
    parameters: str


@dataclass(frozen=True, slots=True)
class Remove:
    court: str


@dataclass(frozen=True, slots=True)
class Link:
    """Reference an existing quality decision without changing that decision."""
    first: FrameKey
    version: int
    row_digest: str
    court: str | None


def require(ok, why):
    if not ok:
        raise ValueError(why)


def hex_id(s, length=64):
    require(type(s) is str and len(s) == length and re.fullmatch("[0-9a-f]+", s), "identifier")
    return s


def number(n, minimum=1):
    require(type(n) is int and minimum <= n < 10**12, "revision")
    return n


def dump(video, action):
    if type(action) is Scan:
        require(type(action.engine) is str and re.fullmatch("[A-Za-z0-9_.-]{1,80}", action.engine)
                and type(action.level) is Level and action.level is not Level.MANUAL, "engine")
        return dict(kind="scan", engine=action.engine, parameters=hex_id(action.parameters),
                    level=action.level.name, evidence=codec.dump_evidence(video, action.evidence))
    if type(action) is Adopt:
        return dict(kind="adopt", scan=number(action.scan))
    if type(action) is Edit:
        return dict(kind="edit", opinion=codec.dump_opinion(video, action.opinion))
    if type(action) is Adjust:
        return dict(kind="adjust", scan=number(action.scan), index=number(action.index, 0),
                    span=None if action.span is None else codec.dump_span(video, action.span))
    if type(action) is Undo:
        return dict(kind="undo", edit=number(action.edit))
    if type(action) is Confirm:
        return dict(kind="confirm", span=codec.dump_span(video, action.span))
    if type(action) is Survey:
        require(type(action.anchors) is tuple and type(action.target) is str
                and 1 <= len(action.target) <= 128 and action.target.isprintable()
                and action.target.strip() == action.target and type(action.direction) is str
                and action.direction in ("baseline-a", "baseline-b", "sideline-a", "sideline-b"), "survey")
        return dict(kind="survey", extent=codec.dump_span(video, action.extent),
                    anchors=[codec.dump_key(video, k) for k in action.anchors],
                    target=action.target, direction=action.direction,
                    plane=codec.dump_plane(action.plane), parameters=hex_id(action.parameters))
    if type(action) is Remove:
        return dict(kind="remove", court=hex_id(action.court))
    if type(action) is Link:
        return dict(kind="link", first=codec.dump_key(video, action.first), version=number(action.version),
                    row=hex_id(action.row_digest), court=None if action.court is None else hex_id(action.court))
    raise ValueError("change")


def load(video, obj):
    """For decoded JSON only. The caller checks exact canonical re-encoding."""
    require(type(obj) is dict, "action")
    try:
        kind = obj["kind"]
        if kind == "scan":
            return Scan(obj["engine"], obj["parameters"], Level[obj["level"]],
                        codec.load_evidence(video, obj["evidence"]))
        if kind == "adopt":
            return Adopt(obj["scan"])
        if kind == "edit":
            return Edit(codec.load_opinion(video, obj["opinion"]))
        if kind == "adjust":
            span = None if obj["span"] is None else codec.load_span(video, obj["span"])
            return Adjust(obj["scan"], obj["index"], span)
        if kind == "undo":
            return Undo(obj["edit"])
        if kind == "confirm":
            return Confirm(codec.load_span(video, obj["span"]))
        if kind == "survey":
            require(type(obj["anchors"]) is list, "anchor list")
            return Survey(codec.load_span(video, obj["extent"]),
                          tuple(codec.load_key(video, k) for k in obj["anchors"]),
                          obj["target"], obj["direction"], codec.load_plane(obj["plane"]), obj["parameters"])
        if kind == "remove":
            return Remove(obj["court"])
        if kind == "link":
            return Link(codec.load_key(video, obj["first"]), obj["version"], obj["row"], obj["court"])
    except (KeyError, TypeError) as exc:
        raise ValueError("action schema") from exc
    raise ValueError("action kind")
