"""Bounded UTF-8 framing and strict decoding shared by the channel and archive."""
import json
import re

REQUEST_LIMIT = 65536
RESPONSE_LIMIT = 1048576
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _invalid_number(_text):
    # The protocol and archive currently allow integers only.
    raise ValueError("not integral")


def _canonical_integer(text):
    # JSON already rejects leading zeroes and plus signs. Do not lose -0
    # before a grammar which requires canonical integers can reject it.
    if text == "-0":
        raise ValueError("negative zero")
    return int(text)


def decode(data, *, canonical_integers=False):
    text = data.decode("utf-8", errors="strict")
    # Do not depend on Python's recursion limit for wire or disk input.
    depth = 0
    quoted = escaped = False
    for ch in text:
        if escaped:
            escaped = False
        elif quoted and ch == "\\":
            escaped = True
        elif ch == '"':
            quoted = not quoted
        elif not quoted:
            if ch in "[{":
                depth += 1
                if depth > 16:
                    raise ValueError("depth")
            elif ch in "]}":
                depth -= 1
                if depth < 0:
                    raise ValueError("closing delimiter")
    obj = json.loads(text, object_pairs_hook=_object, parse_float=_invalid_number,
                     parse_constant=_invalid_number, parse_int=_canonical_integer if canonical_integers else int)
    if not isinstance(obj, dict):
        raise ValueError("expected object")
    return obj


def status_id(data):
    request = decode(data)
    if (request.keys() != {"v", "op", "id", "archive", "rev", "body"}
            or type(request["v"]) is not int or request["v"] != 1
            or request["op"] != "archive.status"
            or not isinstance(request["id"], str) or TOKEN.fullmatch(request["id"]) is None
            or request["archive"] is not None or request["rev"] is not None
            or request["body"] != {}):
        raise ValueError("invalid status command")
    return request["id"]


def error(request_id, code):
    hint = {"INVALID": "invalid", "UNAVAILABLE": "archive", "NO_SPACE": "space",
            "BUSY": "busy", "DENIED": "denied"}[code]
    return {"id": request_id, "ok": False, "error": code,
            "retry": code in ("BUSY", "NO_SPACE"), "hint": hint}


def send(output, response):
    wire = json.dumps(response, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()
    if len(wire) > RESPONSE_LIMIT:
        raise ValueError("reply length")
    pending = memoryview(wire + b"\n")
    while pending:
        written = output.write(pending)
        if not written:
            raise BrokenPipeError
        pending = pending[written:]
    output.flush()
