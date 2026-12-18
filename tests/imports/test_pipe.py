"""Unprivileged protocol checks. Always use a fresh, isolated workspace."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
TEMP = ROOT/".local/109a-control"
COMMAND = ([os.environ["RL_TEST_CORE"]] if os.environ.get("RL_TEST_CORE") else
           [sys.executable, "-B", "-X", "utf8", str(ROOT/"src/core/main.py")])
STATUS = dict(v=1, id="open", op="archive.status", archive=None, rev=None, body={})


def request(op, body, archive="0"*32, rev=0):
    return dict(v=1, id="1"*32, op="library."+op, archive=archive, rev=rev, body=body)


class Protocol(unittest.TestCase):
    def setUp(self):
        TEMP.mkdir(exist_ok=True, parents=True)
        self.work = Path(tempfile.mkdtemp(dir=TEMP))

    def run_commands(self, *items):
        raw = b"".join(json.dumps(v).encode("ascii")+b"\n" for v in items)
        proc = subprocess.run(COMMAND, cwd=self.work, input=raw, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stderr, b"")
        result = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(result), len(items))
        return result

    def test_no_library_before_ready(self):
        reply, = self.run_commands(request("query", {"offset":0}))
        self.assertFalse(reply["ok"])
        self.assertFalse((self.work/"archive").exists())

    def test_cross_archive_and_invalid_entry(self):
        _, denied, malformed, after = self.run_commands(
            STATUS, request("prepare", {"path":"RDpcdGVzdC5tcDQ="}),
            request("import", {"mode":"reference","path":"D:\\private.mp4"}), STATUS)
        self.assertEqual(denied["error"], "DENIED")
        self.assertEqual(malformed["error"], "INVALID")
        self.assertNotIn("private", str(malformed))
        self.assertEqual(after["result"]["recordings"], 0)

    def test_query_and_stale(self):
        state, = self.run_commands(STATUS)
        archive = state["result"]["archive"]
        _, first, stale, unknown = self.run_commands(
            STATUS, request("query", {"offset":0}, archive),
            request("query", {"offset":0}, archive, 1),
            request("cancel", {"operation":"2"*32}, archive))
        self.assertEqual(first["result"], dict(recordings=0,offset=0,rows=[]))
        self.assertEqual(stale["error"], "STALE")
        self.assertEqual(unknown["error"], "DENIED")
