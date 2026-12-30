"""Strict native camera request syntax only. No dispatch, grant, file or observation."""
from decimal import Decimal
from math import gcd
import re

from rl_wire import REQUEST_LIMIT, decode


_ID = re.compile("[0-9a-f]{32}")
_HASH = re.compile("[0-9a-f]{64}")
_PTS = re.compile("0|-?[1-9][0-9]{0,18}")
_TIME = re.compile("[1-9][0-9]{0,9}")
_RATIO = re.compile("(0|[1-9][0-9]*)/([1-9][0-9]*)")
_LIMIT = 10**12
_BLOCK_END = 8192 * 4320 * 3
_ENVELOPE = {"v", "id", "op", "archive", "rev", "body"}
_SHARED = {"window", "session"}
_PAGE = {"offset", "limit"}
_FIELDS = {
    "camera.begin": {"window", "fingerprint", "head", "kind"},
    "camera.locate": _SHARED | {"ordinal"},
    "camera.options": _SHARED | _PAGE,
    "camera.choose": _SHARED | {"choice"},
    "camera.needs": _SHARED | _PAGE | {"selection"},
    "camera.frame": _SHARED | {"selection", "key"},
    "camera.block": _SHARED | {"selection", "frame", "offset"},
    "camera.presented": _SHARED | {"selection", "frame", "receipt", "sha256"},
    "camera.compare": _SHARED | {"selection"},
    "camera.page": _SHARED | _PAGE | {"selection", "comparison", "view", "side", "parent"},
    "camera.poll": _SHARED | {"job"},
    "camera.cancel": _SHARED | {"job"},
}
_CHOICES = {
    "adopt": {"kind", "scan"},
    "edit": {"kind", "option", "span", "cut", "reason"},
    "adjust": {"kind", "scan", "index", "span"},
    "undo": {"kind", "edit"},
    "confirm": {"kind", "span"},
    "survey": {"kind", "extent", "anchors", "target", "direction", "corners", "net", "holdout"},
    "remove": {"kind", "court"},
    "link": {"kind", "first", "version", "court"},
}


def _check(valid):
    if not valid:
        raise ValueError("invalid camera request")


def _object(obj, keys):
    _check(type(obj) is dict and obj.keys() == keys)


def _number(n, *, minimum=0, limit=_LIMIT):
    _check(type(n) is int and minimum <= n < limit)


def _text(value, pattern):
    _check(type(value) is str and pattern.fullmatch(value))


def _pts(text):
    _text(text, _PTS)
    value = int(text)
    _check(-(1 << 63) < value < (1 << 63))
    return value


def _key(key):
    _object(key, {"fingerprint", "stream", "pts", "numerator", "denominator"})
    _text(key["fingerprint"], _HASH)
    _number(key["stream"], limit=32)
    _pts(key["pts"])
    _text(key["numerator"], _TIME)
    _text(key["denominator"], _TIME)
    n, d = int(key["numerator"]), int(key["denominator"])
    _check(n < 2**31 and d < 2**31 and gcd(n, d) == 1)


def _span(span):
    _object(span, {"first", "stop"})
    first = _pts(span["first"])
    stop = None if span["stop"] is None else _pts(span["stop"])
    _check(stop is None or first < stop)
    return first, stop


def _inside(value, bounds):
    first, stop = bounds
    _check(first <= value and (stop is None or value < stop))


def _array(values, count=None):
    _check(type(values) is list and values and (count is None or len(values) == count))


def _points(points, count):
    _array(points, count)
    for point in points:
        _array(point, 2)
        for value in point:
            match = _RATIO.fullmatch(value) if type(value) is str else None
            _check(match)
            # Only unsigned decimal digits survive the grammar. Convert them
            # exactly within the request's byte budget, independent of the
            # process-wide int(str) digit setting. Keep the original strings.
            n, d = int(Decimal(match[1])), int(Decimal(match[2]))
            _check(n <= d and gcd(n, d) == 1)


def _survey(item):
    target = item["target"]
    _check(type(target) is str and 1 <= len(target) <= 128
           and target.isprintable() and target.strip() == target)
    _check(item["direction"] in ("baseline-a", "baseline-b", "sideline-a", "sideline-b"))
    bounds = _span(item["extent"])
    _array(item["anchors"])
    seen = set()
    for text in item["anchors"]:
        pts = _pts(text)
        _inside(pts, bounds)
        _check(pts not in seen)
        seen.add(pts)
    _points(item["corners"], 4)
    _points(item["net"], 2)
    _array(item["holdout"])
    for pair in item["holdout"]:
        _points(pair, 2)


def _choice(item):
    _check(type(item) is dict)
    kind = item.get("kind")
    _check(type(kind) is str and kind in _CHOICES)
    _object(item, _CHOICES[kind])
    if kind == "edit":
        bounds = _span(item["span"])
        if item["option"] is not None:
            _text(item["option"], _ID)
        if item["cut"] is None:
            _check(item["option"] is not None and item["reason"] == "dismiss")
        else:
            _check(item["reason"] in ("cut", "lines", "motion"))
            _inside(_pts(item["cut"]), bounds)
    elif kind in ("adjust", "adopt"):
        _number(item["scan"], minimum=1)
        if kind == "adjust":
            _number(item["index"])
            if item["span"] is not None:
                _span(item["span"])
    elif kind == "undo":
        _number(item["edit"], minimum=1)
    elif kind == "confirm":
        _span(item["span"])
    elif kind == "survey":
        _survey(item)
    elif kind == "remove":
        _number(item["court"], minimum=1)
    elif kind == "link":
        _pts(item["first"])
        _number(item["version"], minimum=1)
        if item["court"] is not None:
            _number(item["court"], minimum=1)


def _table(body):
    view, side, parent = body["view"], body["side"], body["parent"]
    if view in ("bands", "required", "scans", "coverage"):
        _check(side is None)
    else:
        _check(view in ("pending", "adopted", "stable", "risks", "choices", "courts", "links", "anchors")
               and side in ("before", "after"))
    if view in ("anchors", "coverage"):
        _number(parent)
    else:
        _check(parent is None)


def _validate(msg):
    _object(msg, _ENVELOPE)
    _check(type(msg["v"]) is int and msg["v"] == 1)
    _text(msg["id"], _ID)
    _text(msg["archive"], _ID)
    _number(msg["rev"])
    op, body = msg["op"], msg["body"]
    _check(type(op) is str and op in _FIELDS)
    _object(body, _FIELDS[op])
    _text(body["window"], _ID)
    if op == "camera.begin":
        _text(body["fingerprint"], _HASH)
        _number(body["head"])
        _check(type(body["kind"]) is str and body["kind"] in _CHOICES)
        return
    if op in ("camera.poll", "camera.cancel"):
        # A begin job can be revoked before its session handle is delivered.
        if body["job"] is None:
            _check(op == "camera.cancel")
            _text(body["session"], _ID)
        else:
            _text(body["job"], _ID)
            _check(body["job"] != msg["id"])
            if body["session"] is not None:
                _text(body["session"], _ID)
        return

    _text(body["session"], _ID)
    for field in ("selection", "comparison", "frame", "receipt"):
        if field in body:
            _text(body[field], _ID)
    if op in ("camera.options", "camera.needs", "camera.page"):
        _number(body["limit"], minimum=1, limit=21)
        _number(body["offset"])
        _check(body["offset"] % body["limit"] == 0)
        if op == "camera.page":
            _table(body)
    elif op == "camera.locate":
        _number(body["ordinal"], limit=20_000_000)
    elif op == "camera.choose":
        _choice(body["choice"])
    elif op == "camera.frame":
        _key(body["key"])
    elif op == "camera.block":
        _number(body["offset"], limit=_BLOCK_END)
    elif op == "camera.presented":
        _text(body["sha256"], _HASH)


def parse(raw):
    """Return a fresh, untrusted request. The owner must resolve all identities."""
    _check(type(raw) is bytes and 0 < len(raw) <= REQUEST_LIMIT and b"\n" not in raw and b"\r" not in raw)
    try:
        message = decode(raw, canonical_integers=True)
        _validate(message)
    except (ValueError, RecursionError):
        raise ValueError("invalid camera request") from None
    return message
