"""Native request grammar. Session authority is deliberately out of scope."""
from copy import deepcopy
import json
import unittest

from channel import request
from rl_camera_commands import parse
from rl_wire import REQUEST_LIMIT, decode

WINDOW, SESSION, SELECT, FRAME, RECEIPT, COMPARE, JOB, ID, ARCHIVE = (c * 32 for c in "0123456ab")
SHA = "d1" * 32
FRAME_KEY = dict(fingerprint=SHA, stream=31, pts="-9223372036854775807",
                 numerator="1", denominator="2147483647")
CATEGORIES = ("adopt", "edit", "adjust", "undo", "confirm", "survey", "remove", "link")


def command(op, **body):
    if op != "begin":
        body.setdefault("session", SESSION)
    body["window"] = WINDOW
    return request(ARCHIVE, 10**12 - 1, body, "camera." + op, ID)


def wires():
    page = dict(offset=20, limit=20)
    yield command("begin", fingerprint=SHA, head=0, kind="adopt")
    yield command("locate", ordinal=0)
    yield command("options", **page)
    yield command("choose", choice=dict(kind="confirm", span=dict(first="0", stop=None)))
    yield command("needs", selection=SELECT, **page)
    yield command("frame", selection=SELECT, key=FRAME_KEY)
    yield command("block", selection=SELECT, frame=FRAME, offset=0)
    yield command("presented", selection=SELECT, frame=FRAME, receipt=RECEIPT, sha256=SHA)
    yield command("compare", selection=SELECT)
    yield command("page", selection=SELECT, comparison=COMPARE, view="anchors",
                  side="before", parent=0, **page)
    yield command("poll", job=JOB)
    yield command("cancel", job=None)


def encode(value):
    return json.dumps(value, separators=(",", ":")).encode()


def objects(node, path=()):
    if type(node) is dict:
        yield path
        for key, item in node.items():
            yield from objects(item, path+(key,))


def at(root, path):
    for key in path:
        root = root[key]
    return root


class Commands(unittest.TestCase):
    def accept(self, req):
        self.assertEqual(parse(encode(req)), req)

    def invalid(self, req):
        with self.assertRaises(ValueError):
            parse(encode(req))

    def test_exact_objects(self):
        messages = list(wires())
        self.assertEqual(len({msg["op"] for msg in messages}), 12)
        for original in messages:
            self.accept(original)
            for path in objects(original):
                changed = deepcopy(original)
                at(changed, path)["unexpected"] = None
                self.invalid(changed)
                for key in at(original, path):
                    changed = deepcopy(original)
                    del at(changed, path)[key]
                    self.invalid(changed)
                    for bad in ([], {}, False, 1.25):
                        changed = deepcopy(original)
                        at(changed, path)[key] = bad
                        self.invalid(changed)

    def test_envelope(self):
        req = next(wires())
        self.accept(dict(req, rev=0))
        for op in ("archive.status", "camera.history", "camera.prepare", "camera.save", "camera.commit",
                   "camera.cancel ", "begin", "CAMERA.begin", "camera.scan", "camera.begin\n", None):
            self.invalid(dict(req, op=op))
        for field, bad in (("rev", 10**12), ("rev", -1), ("v", 0), ("v", True), ("v", "1"), ("v", 2)):
            self.invalid(dict(req, **{field: bad}))
        for name in CATEGORIES:
            self.accept(command("begin", kind=name, fingerprint=SHA, head=10**12 - 1))
        for bad in ("scan", None, "", "ADOPT", "edit\n"):
            self.invalid(command("begin", kind=bad, fingerprint=SHA, head=1))
        for bad in (-1, 10**12, "0"):
            self.invalid(command("begin", kind="link", fingerprint=SHA, head=bad))
        self.invalid(command("begin", kind="link", fingerprint=SHA, head=0, session=None))

    def test_types_encoding_and_size(self):
        req = command("locate", ordinal=0)
        raw = encode(req)
        exact = raw.ljust(REQUEST_LIMIT)
        self.assertEqual(parse(exact), req)
        negzero = raw.replace(b'"ordinal":0', b'"ordinal":-0')
        self.assertEqual(decode(negzero), req)  # Ordinary v1 decoding is unchanged.
        for bad in (None, raw.decode(), bytearray(raw), memoryview(raw), b"", b"[]", b"null",
                    b"\xef\xbb\xbf"+raw, exact+b" ", raw+b"\r", raw+b"\n", b"\xff", raw+raw,
                    b"["*17+b"]"*17, raw.replace(b'"v":1', b'"v":1,"v":1'), negzero,
                    raw.replace(b'"ordinal":0', b'"ordinal":0,"\\u006frdinal":0'),
                    raw+b"\x00"):
            with self.assertRaises(ValueError):
                parse(bad)
        for number in (b"0.0", b"0e0", b"NaN", b"Infinity", b"-Infinity", b"7"*5000):
            with self.assertRaises(ValueError):
                parse(raw.replace(b'"ordinal":0', b'"ordinal":'+number))

    def test_identifiers_and_hashes(self):
        for original in wires():
            for path in objects(original):
                for key in at(original, path):
                    if key in ("id", "window", "session", "job", "archive", "selection", "frame",
                               "comparison", "receipt"):
                        length = 32
                    elif key in ("fingerprint", "sha256"):
                        length = 64
                    else:
                        continue
                    for bad in ("", "a"*(length-1), "a"*(length+1), "A"*length, "g"*length,
                                "０"*length, "f"*length+"\n", "f"*(length-1)+"\ud800"):
                        changed = deepcopy(original)
                        at(changed, path)[key] = bad
                        self.invalid(changed)

    def test_control(self):
        for op in ("poll", "cancel"):
            self.accept(command(op, session=None, job=JOB))
            self.accept(command(op, job=JOB))
            self.invalid(command(op, session=None, job=None))
            self.invalid(command(op, job=ID))
            self.invalid(command(op, session=None, job=ID))
        self.accept(command("cancel", job=None))
        self.invalid(command("poll", job=None))
        self.invalid(command("compare", session=None, selection=SELECT))

    def test_raw_key(self):
        def frame(**fields):
            return command("frame", selection=SELECT, key=dict(FRAME_KEY, **fields))
        for pts in ("-1", "0", "1", "9223372036854775807"):
            self.accept(frame(pts=pts, stream=0))
        for bad in ("-9223372036854775808", "9223372036854775808", "-0", "+1", "", "١", "1.2",
                    "1\n", "1 ", "01", "-02", 1, None, "9"*5000):
            self.invalid(frame(pts=bad))
        for bad in (-1, 32, "0"):
            self.invalid(frame(stream=bad))
        for bad in (0, "-1", "0", "2147483648", "01", "١", "1\n", None, "1"*5000):
            self.invalid(frame(numerator=bad))
            self.invalid(frame(denominator=bad))
        self.invalid(frame(numerator="2", denominator="1000"))
        self.accept(frame(numerator="2147483647", denominator="2147483646"))
        self.invalid(frame(ordinal=0))
        self.invalid(command("frame", selection=SELECT, positionMs=0))

    def test_frame_restrictions(self):
        def block(offset):
            return command("block", frame=FRAME, selection=SELECT, offset=offset)
        self.accept(command("locate", ordinal=19_999_999))
        self.accept(block(106_168_319))
        for bad in (-1, 20_000_000, "0", None):
            self.invalid(command("locate", ordinal=bad))
        for bad in (-1, 106_168_320, "0", None):
            self.invalid(block(bad))
        for key in ("visible", "observed", "ordinal", "ticket", "operation", "path", "ready"):
            self.invalid(command("presented", frame=FRAME, selection=SELECT,
                                 receipt=RECEIPT, sha256=SHA, **{key: True}))

    def test_page_limits(self):
        for op, args in (("options", {}), ("needs", {"selection": SELECT}),
                         ("page", dict(selection=SELECT, comparison=COMPARE, view="bands", side=None, parent=None))):
            for start, limit in ((0, 1), (0, 20), (10**12 - 1, 1)):
                self.accept(command(op, offset=start, limit=limit, **args))
            for start, limit in ((0, 0), (0, 21), (0, False), (0, "1"), (1, 2), (10**12, 1), (-1, 1)):
                self.invalid(command(op, offset=start, limit=limit, **args))

    def test_table_sides(self):
        common = ("bands", "required", "scans")
        states = ("pending", "adopted", "stable", "risks", "choices", "courts", "links")
        for name in (*common, *states, "coverage", "anchors", "other", None):
            for side in (None, "before", "after", "both"):
                for parent in (None, 0, 1, 10**12-1, 10**12, -1, False, "0"):
                    req = command("page", comparison=COMPARE, selection=SELECT, offset=0,
                                  limit=20, view=name, side=side, parent=parent)
                    child = type(parent) is int and 0 <= parent < 10**12
                    sided = side in ("before", "after")
                    ok = (name in common and side is parent is None
                          or name in states and sided and parent is None
                          or name == "anchors" and sided and child
                          or name == "coverage" and side is None and child)
                    (self.accept if ok else self.invalid)(req)
