"""TASK-012 / TEST-201b,c,d. Exercise the actual process and bytes on disk."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

PROJECT = Path(__file__).resolve().parents[2]
BASE = PROJECT / ".local" / "m0core"
COMMAND = ([str(Path(os.environ["RL_TEST_CORE"]).resolve(strict=True))]
           if "RL_TEST_CORE" in os.environ
           else [sys.executable, "-B", "-X", "dev", "-W", "error", str(PROJECT / "src/core/main.py")])
REQUEST = {"v": 1, "op": "archive.status", "id": "startup-1", "archive": None,
           "rev": None, "body": {}}
INVALID = {"id": None, "ok": False, "error": "INVALID", "retry": False, "hint": "invalid"}
FAILED = {"id": "startup-1", "ok": False, "error": "UNAVAILABLE", "retry": False,
          "hint": "archive"}
ZERO = "000000000000.json"
ONE = "000000000001.json"


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def make_revision(root, revision=1, parent=None, media=None):
    """Synthetic metadata independent of the application's storage serializer."""
    archive = json.loads((root / "manifest.json").read_bytes())["archive"]
    if parent is None:
        parent = sha((root / "commits" / f"{revision - 1:012}.json").read_bytes())
    state = dict(archive=archive, format=1, rev=revision, parent=parent,
                 operation=f"fixture-{revision}", recordings=media or [sha(b'1'), sha(b'2')])
    payload = encode(dict(sha256=sha(encode(state)), state=state))
    name = f"{revision:012}.json"
    (root / "commits" / name).write_bytes(payload)
    (root / "receipts" / name).write_bytes(encode(dict(archive=archive, rev=revision,
                                                       sha256=sha(payload))))


@unittest.skipUnless(sys.platform == "win32", "Windows archive")
class Service(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=BASE, prefix="隔离 档案-")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.archive = self.work / "archive"

    @contextmanager
    def running(self, work=None):
        directory = work or self.work
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR")}
        env.update(TEMP=str(directory), TMP=str(directory), PATH=str(Path(env["WINDIR"]) / "System32"))
        with subprocess.Popen(COMMAND, cwd=directory, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                              creationflags=subprocess.CREATE_NO_WINDOW) as child:
            timeout = threading.Timer(20, child.kill)
            timeout.start()
            try:
                yield child
                if child.poll() is None:
                    child.stdin.close()
                child.wait(timeout=10)
                self.assertEqual(child.stderr.read(), b"")
                self.assertEqual(child.stdout.read(), b"")
            finally:
                timeout.cancel()
                if child.poll() is None:
                    child.kill()

    def ask(self, child, payload=REQUEST, end=b"\n"):
        data = payload if isinstance(payload, bytes) else encode(payload)
        child.stdin.write(data + end)
        child.stdin.flush()
        line = child.stdout.readline(1048578)
        self.assertTrue(line.endswith(b"\n"))
        self.assertLessEqual(len(line), 1048577)
        self.assertNotIn(str(self.work), line.decode())
        return json.loads(line.decode("utf-8"))

    def single(self, expected_exit=0):
        with self.running() as child:
            reply = self.ask(child)
        self.assertEqual(child.returncode, expected_exit)
        return reply

    def valid(self, reply, read_only=False, count=0, rev=0, request_id="startup-1"):
        token = reply["result"]["archive"]
        self.assertRegex(token, r"^[0-9a-f]{32}$")
        self.assertEqual(reply, dict(id=request_id, ok=True, rev=rev,
                                     result=dict(archive=token, readOnly=read_only, recordings=count)))
        self.assertIs(reply["ok"], True)
        self.assertIs(reply["result"]["readOnly"], read_only)
        self.assertIs(type(reply["result"]["recordings"]), int)
        self.assertIs(type(reply["rev"]), int)
        return token

    def assert_fault_preserved(self):
        before = snapshot(self.work)
        self.assertEqual(self.single(), FAILED)
        self.assertEqual(snapshot(self.work), before)

    def test_first_start_reopen_and_new_directory(self):
        token = self.valid(self.single())
        self.assertTrue((self.archive / "manifest.json").is_file())
        self.assertTrue((self.archive / "writer.lock").is_file())
        self.assertTrue((self.archive / "commits" / ZERO).is_file())
        self.assertTrue((self.archive / "receipts" / ZERO).is_file())
        before = snapshot(self.work)
        self.assertEqual(token, self.valid(self.single()))
        self.assertEqual(before, snapshot(self.work))
        other = self.work / "另一处"
        other.mkdir()
        with self.running(other) as child:
            self.assertNotEqual(token, self.valid(self.ask(child)))

    def test_writer_reader_force_stop_and_restart(self):
        with self.running() as owner, self.running() as reader:
            token = self.valid(self.ask(owner))
            self.assertEqual(token, self.valid(self.ask(reader), read_only=True))
            owner.kill()
            self.assertNotEqual(owner.wait(timeout=5), 0)
            self.assertEqual(token, self.valid(self.ask(reader), read_only=True))
            self.assertEqual(token, self.valid(self.single()))

    def test_empty_or_unfamiliar_archive_never_reset(self):
        self.archive.mkdir()
        self.assert_fault_preserved()
        (self.archive / "notes.txt").write_bytes(b"retain")
        self.assert_fault_preserved()

    def test_failed_manifest_kept(self):
        self.valid(self.single())
        path = self.archive / "manifest.json"
        initial = path.read_bytes()
        for bad in [b"{}", b"{", b"\xff", b"x" * 1048577,
                    encode(dict(json.loads(initial), format=2)),
                    encode(dict(json.loads(initial), format=True)),
                    encode(dict(json.loads(initial), archive="f" * 32)),
                    initial.replace(b'"format":1', b'"format":1,"format":1')]:
            with self.subTest(prefix=bad[:20]):
                self.assertNotEqual(initial, bad)
                path.write_bytes(bad)
                self.assert_fault_preserved()
        path.rename(self.work / "retained.json")
        self.assert_fault_preserved()

    def test_middle_or_latest_revision_missing(self):
        self.valid(self.single())
        make_revision(self.archive)
        make_revision(self.archive, revision=2)
        self.valid(self.single(), count=2, rev=2)
        middle = self.archive / "commits" / ONE
        middle.rename(self.work / "middle")
        self.assert_fault_preserved()
        (self.work / "middle").rename(middle)
        (self.archive / "commits" / "000000000002.json").rename(self.work / "last")
        self.assert_fault_preserved()

    def test_unexpected_receipt_bad_commit_and_unsupported_generation(self):
        self.valid(self.single())
        receipt = self.archive / "receipts" / ZERO
        payload = receipt.read_bytes()
        receipt.write_bytes(b'{}')
        self.assert_fault_preserved()
        receipt.write_bytes(payload)
        make_revision(self.archive, parent="b" * 64)
        self.assert_fault_preserved()
        make_revision(self.archive, media=[sha(b"1")] * 2)
        self.assert_fault_preserved()
        make_revision(self.archive, media=["../elsewhere"])
        self.assert_fault_preserved()
        make_revision(self.archive)
        latest = self.archive / "commits" / ONE
        value = json.loads(latest.read_bytes())
        value["state"]["recordings"] = []
        latest.write_bytes(encode(value))
        self.assert_fault_preserved()
        latest.rename(self.archive / "commits" / "not-a-generation.json")
        self.assert_fault_preserved()

    def test_live_refresh_does_not_return_stale_counts(self):
        with self.running() as owner, self.running() as reader:
            original = self.valid(self.ask(owner))
            self.valid(self.ask(reader), read_only=True)
            make_revision(self.archive)
            self.assertEqual(original, self.valid(self.ask(reader), True, 2, 1))
            self.assertEqual(original, self.valid(self.ask(owner), False, 2, 1))
            (self.archive / "commits" / ONE).rename(self.work / "broken")
            self.assertEqual(self.ask(owner), FAILED)
            self.assertEqual(self.ask(reader), FAILED)

    def test_missing_last_receipt_verified_before_repair(self):
        self.valid(self.single())
        make_revision(self.archive)
        latest = self.archive / "commits" / ONE
        raw = latest.read_bytes()
        receipt = self.archive / "receipts" / ONE
        expected = receipt.read_bytes()
        receipt.rename(self.work / "prior")
        latest.write_bytes(raw + b" ")
        self.assert_fault_preserved()
        latest.write_bytes(raw)
        self.valid(self.single(), count=2, rev=1)
        self.assertEqual(receipt.read_bytes(), expected)

    def test_bad_requests_do_not_touch_disk(self):
        raw = encode(REQUEST)
        attack = [
            b"", b"{", b"\xff", b"null", [], {}, 1, "x", b"\xef\xbb\xbf" + raw,
            raw.decode().encode("utf-16"), raw + b" garbage", raw + raw,
            b"[" * 20000 + b"]" * 20000, b"9" * 65000, b"\x00", b"{}" + b"\r" + raw,
            raw.replace(b'"v":1', b'"v":2,"\\u0076":1'),
            raw.replace(b'"body":{}', b'"body":{"x":1,"x":2}'),
            raw.replace(b'"v":1', b'"v":NaN'), raw.replace(b'"v":1', b'"v":Infinity'),
            raw.replace(b'"v":1', b'"v":1e9999'), raw.replace(b'"v":1', b'"v":1.0'),
            dict(REQUEST, v=True), dict(REQUEST, v=2), dict(REQUEST, v=None),
            dict(REQUEST, op="archive.restore"), dict(REQUEST, op=[]), dict(REQUEST, body=None),
            dict(REQUEST, rev=0), dict(REQUEST, archive="a" * 32), dict(REQUEST, extra=0),
            dict(REQUEST, body={"path": str(self.work)}), dict(REQUEST, body=[]),
            *[dict(REQUEST, id=x) for x in (None, False, 9, "", "x" * 65, "a.b", "a\n", "a\\b",
                                            "\udfff", "../p", "名字", [])],
            *[{k: v for k, v in REQUEST.items() if k != omit} for omit in REQUEST],
        ]
        with self.running() as child:
            for case, bad in enumerate(attack):
                with self.subTest(case=case):
                    self.assertEqual(self.ask(child, bad), INVALID)
            self.assertFalse(self.archive.exists())
            for token in ["0", "A" * 64, "abc-Z_01"]:
                self.valid(self.ask(child, dict(REQUEST, id=token)), request_id=token)

    def test_exact_request_limit(self):
        with self.running() as child:
            for end in [b"\n", b"\r\n"]:
                self.valid(self.ask(child, encode(REQUEST).ljust(65536), end))
            self.assertEqual(self.ask(child, encode(REQUEST).ljust(65537)), INVALID)
            self.assertEqual(child.wait(timeout=5), 4)

    def test_unterminated_line_is_not_a_command(self):
        with self.running() as child:
            child.stdin.write(encode(REQUEST))
            child.stdin.close()
            self.assertEqual(json.loads(child.stdout.readline()), INVALID)
            self.assertEqual(child.wait(timeout=5), 4)
        self.assertFalse(self.archive.exists())

    def test_no_input_no_archive(self):
        with self.running() as child:
            child.stdin.close()
        self.assertEqual(child.returncode, 0)
        self.assertFalse(self.archive.exists())

    def test_disconnected_response_pipe_exits_quietly(self):
        with subprocess.Popen(COMMAND, cwd=self.work, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=subprocess.CREATE_NO_WINDOW) as child:
            child.stdout.close()
            child.stdin.write(encode(REQUEST) + b"\n")
            child.stdin.close()
            self.assertEqual((child.wait(timeout=10), child.stderr.read()), (3, b""))
        self.valid(self.single())

    def test_oversized_without_terminator_never_waits_for_another_byte(self):
        with self.running() as child:
            child.stdin.write(encode(REQUEST).ljust(65537))
            child.stdin.flush()
            self.assertEqual(child.wait(timeout=4), 4)
            self.assertEqual(json.loads(child.stdout.readline()), INVALID)
        self.assertFalse(self.archive.exists())

    def test_simultaneous_initialization(self):
        with self.running() as a, self.running() as b, self.running() as c:
            processes = (a, b, c)
            for child in processes:
                child.stdin.write(encode(REQUEST) + b"\n")
                child.stdin.flush()
            responses = [json.loads(child.stdout.readline()) for child in processes]
            readers = [r["result"]["readOnly"] for r in responses]
            self.assertEqual(sorted(readers), [False, True, True])
            tokens = {self.valid(reply, read_only=ro) for reply, ro in zip(responses, readers)}
            self.assertEqual(len(tokens), 1)
        self.assertIn(self.valid(self.single()), tokens)

    def test_reject_rewind_even_if_both_receipt_and_commit_disappear(self):
        with self.running() as owner:
            self.valid(self.ask(owner))
            make_revision(self.archive)
            self.valid(self.ask(owner), count=2, rev=1)
            for kind in ("commits", "receipts"):
                (self.archive / kind / ONE).rename(self.work / kind)
            self.assertEqual(self.ask(owner), FAILED)


if __name__ == "__main__":
    unittest.main()
