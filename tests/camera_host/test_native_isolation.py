"""TEST-244. Recognizing a native request must not enable it on the public pipe."""
from contextlib import ExitStack, chdir, closing
import json
import os
import subprocess
import sys
import unittest

from channel import ROOT, batch, request
from legacy_check import snapshot
from rl_archive import Archive
from rl_imports import parse as ordinary


def wire(message):
    return json.dumps(message, separators=(",", ":")).encode("utf-8")


def native(archive):
    window, session, selection, frame, receipt, comparison, job = (digit * 32 for digit in "1234567")
    fp = "a" * 64
    key = dict(fingerprint=fp, stream=0, pts="-11", numerator="1", denominator="90000")
    page = dict(offset=0, limit=1)
    bodies = {
        "begin": dict(fingerprint=fp, head=0, kind="confirm"),
        "locate": dict(ordinal=0),
        "options": page,
        "choose": dict(choice=dict(kind="confirm", span=dict(first="-11", stop="22"))),
        "needs": dict(selection=selection, **page),
        "frame": dict(selection=selection, key=key),
        "block": dict(selection=selection, frame=frame, offset=0),
        "presented": dict(selection=selection, frame=frame, receipt=receipt, sha256="b" * 64),
        "compare": dict(selection=selection),
        "page": dict(selection=selection, comparison=comparison, view="required",
                     side=None, parent=None, **page),
        "poll": dict(job=job),
        "cancel": dict(job=job),
    }
    for name, fields in bodies.items():
        body = dict(window=window, **fields)
        if name != "begin":
            body["session"] = session
        yield request(archive, 0, body, "camera." + name)


def forbidden(archive):
    receipt = next(item["body"] for item in native(archive) if item["op"] == "camera.presented")
    yield request(archive, 0, dict(receipt, visible=True), "camera.presented")
    yield request(archive, 0, dict(sha256=receipt["sha256"]), "camera.presented")
    yield request(archive, 0, dict(selection=receipt["selection"], seen=[0, 1]), "camera.observe")
    for op in ("camera.prepare", "camera.save"):
        yield request(archive, 0, dict(receipt, confirmed=True), op)


class NativeIsolation(unittest.TestCase):
    def test_native_parser_only(self):
        from rl_camera_commands import parse

        messages = list(native("c" * 32))
        self.assertEqual(len(messages), 12)
        for item in messages:
            with self.subTest(op=item["op"]):
                self.assertEqual(parse(wire(item)), item)
        for item in forbidden("c" * 32):
            with self.subTest(op=item["op"]), self.assertRaises(ValueError):
                parse(wire(item))

    def test_ordinary_parser_rejects_native_and_self_reported_actions(self):
        for item in (*native("c" * 32), *forbidden("c" * 32)):
            with self.subTest(op=item["op"]), self.assertRaises(ValueError):
                ordinary(wire(item))

    def test_public_pipe_before_and_after_handshake(self):
        work = batch(self.enterContext(ExitStack()))
        with chdir(work), closing(Archive(create_camera=True)) as db:
            rev, state = db.status()
            self.assertEqual(rev, 0)
            self.assertIs(state["readOnly"], False)
        before = snapshot(work)
        self.assertIn("archive/writer.lock", before)

        # Client() sends the handshake immediately. Exercise the entire line
        # protocol here so the first group is sent before any status request.
        messages = []
        for _ in range(2):
            messages.extend(native(state["archive"]))
            messages.extend(forbidden(state["archive"]))
            messages.append(request(None, None, {}, "archive.status"))
        probe = subprocess.run(
            [sys.executable, "-B", "-X", "dev", "-W", "error", str(ROOT/"src/core/main.py")],
            input=b"".join(wire(item) + b"\n" for item in messages), cwd=work,
            env={name: os.environ[name] for name in ("SystemRoot", "WINDIR")},
            capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(probe.returncode, 0)
        self.assertEqual(probe.stderr, b"")
        self.assertEqual(snapshot(work), before)
        replies = probe.stdout.splitlines()
        self.assertEqual(len(replies), len(messages))
        for index, (item, line) in enumerate(zip(messages, replies)):
            with self.subTest(index=index, op=item["op"]):
                if item["op"] == "archive.status":
                    expected = dict(id=item["id"], ok=True, rev=rev, result=state)
                else:
                    expected = dict(id=None, ok=False, error="INVALID", retry=False, hint="invalid")
                self.assertEqual(json.loads(line), expected)
