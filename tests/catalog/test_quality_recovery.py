"""TEST-190. Evidence boundaries for the isolated packaged recovery test."""
from base64 import b64encode
from hashlib import sha256
import unittest

from quality_recovery import check_change, check_status_reply, check_transfer, exchange_log, validate_pending


OLD = b'{"op":"quality.save","id":"old"}\n'
NEW = b'{"op":"quality.save","id":"new"}\n'
LOOK = NEW.replace(b"quality.save", b"quality.lookup")
OLD_LOOK = OLD.replace(b"quality.save", b"quality.lookup")


def digest(b):
    return sha256(b).hexdigest()


def transcript(*lines):
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


REQUEST = "request " + b64encode(NEW).decode("ascii")
PRIOR = ["enter lookup " + digest(OLD_LOOK), "done lookup absent"]
WRITE = ["enter save " + digest(NEW), "done save saved"]
CHECK = ["enter lookup " + digest(LOOK), "done lookup saved"]


class Recovery(unittest.TestCase):
    def test_two_distinct_exits(self):
        for kind, code, calls in (("before", 73, PRIOR), ("reply", 74, PRIOR + WRITE)):
            lines = calls + [REQUEST, "cut " + kind]
            self.assertEqual(exchange_log(kind, "transfer", False, code, transcript(*lines), NEW, OLD), calls)
            for bad in (calls[1:] + lines, lines[::-1], lines[:-1], lines + ["ok"],
                        calls + WRITE + lines[-2:], PRIOR + [REQUEST, "ok"],
                        CHECK + lines[2:], calls + [REQUEST, REQUEST, lines[-1]]):
                with self.subTest(kind=kind, bad=bad), self.assertRaises(AssertionError):
                    exchange_log(kind, "transfer", False, code, transcript(*bad), NEW, OLD)
            for bad_code in (0, 1, 147 - code):
                with self.subTest(exit=bad_code), self.assertRaises(AssertionError):
                    exchange_log(kind, "transfer", False, bad_code, transcript(*lines), NEW, OLD)
            with self.assertRaises(AssertionError):
                exchange_log(kind, "transfer", False, code, transcript(*lines), NEW, NEW)

    def test_no_duplicate_saved_or_absent_lookup(self):
        for mode, state, reader in (("incomplete", "failed", True), ("absent", "absent", True),
                                    ("restored", "saved", True), ("hold-saved", "saved", False),
                                    ("hold-absent", "absent", False), ("absent", "absent", False),
                                    ("restored", "saved", False)):
            calls = [CHECK[0], "done lookup " + state]
            tail = (["rejected Acknowledge"] if reader else []) + [REQUEST, "ok"]
            data = transcript(*calls, *tail)
            self.assertEqual(exchange_log("trace", mode, reader, 0, data, NEW), calls)
            for bad in (transcript(*tail), transcript(*WRITE, *tail), transcript(*calls, *calls, *tail),
                        transcript(*PRIOR, *tail), transcript(*calls, "rejected Commit", *tail),
                        transcript(*calls, *tail[:-1], "cut before"), data[:-2]):
                with self.subTest(mode=mode), self.assertRaises(AssertionError):
                    exchange_log("trace", mode, reader, 0, bad, NEW)
            with self.assertRaises(AssertionError):
                exchange_log("trace", mode, not reader, 0, data, NEW)

    def test_witness_and_predecessor(self):
        header = b"RLQ3" + b"0" * 32 + (2).to_bytes(4, "little")
        prefix = header + sha256(OLD).digest() + NEW
        record = prefix + sha256(b"file" + prefix).digest()
        witness = sha256(b"RLA1guard" + record).digest()
        expected = (header, digest(OLD), NEW, b"file", b"guard", record, witness)
        validate_pending(*expected)
        for i, value in enumerate((header[:-1], digest(NEW), OLD, b"other", b"new", record[:-1], witness[::-1])):
            with self.subTest(field=i), self.assertRaises(AssertionError):
                validate_pending(*expected[:i], value, *expected[i + 1:])

    def test_status_requires_exact_success(self):
        for reader in (True, False):
            reply = dict(id="a", rev=44, ok=True, result=dict(archive="b", recordings=2, readOnly=reader))
            check_status_reply(reply, "b", 44, 2, reader)
            for change in (dict(ok=False), dict(rev=44.0), dict(rev=43), dict(ok=1), dict(extra="x"),
                           dict(result=dict(reply["result"], readOnly=not reader))):
                with self.subTest(change=change), self.assertRaises(AssertionError):
                    check_status_reply(reply | change, "b", 44, 2, reader)

    def test_only_the_expected_restore_is_appended(self):
        import json

        def sha(value):
            return digest(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii"))

        archive = "a" * 32
        token = "b" * 32
        fp = "c" * 64
        item = dict(fingerprint=fp, version=23, restore=4)
        base = {"archive/commits/000000000043.json": "e" * 64}
        state = dict(archive=archive, rev=44, parent="e" * 64, format=4, operation=token,
                     request=sha(dict(op="quality.save", archive=archive, body=item)),
                     fingerprint=fp, quality=sha(item))
        commit = sha(dict(state=state, sha256=sha(state)))
        added = {"archive/commits/000000000044.json": commit,
                 "archive/receipts/000000000044.json": sha(dict(archive=archive, rev=44, sha256=commit)),
                 "archive/videos/" + fp + "/quality/" + sha(item) + ".json": sha(item)}
        check_transfer(base, base | added, archive, token, item)
        wrong = {k.replace("0044.json", "0045.json"): v for k, v in added.items()}
        for extra in (wrong, added | {"archive/stray.bin": "d" * 64},
                      added | {"archive/videos/" + fp + "/extra.json": "d" * 64}):
            with self.subTest(files=list(extra)), self.assertRaises(AssertionError):
                check_transfer(base, base | extra, archive, token, item)
        for path in base | added:
            with self.subTest(path=path), self.assertRaises(AssertionError):
                check_transfer(base, base | added | {path: "0" * 64}, archive, token, item)
        with self.assertRaises(AssertionError):
            check_transfer(base, base | added, archive, "f" * 32, item)

    def test_writer_repairs_only_one_file(self):
        held = dict(pending="p", active="a", commit="c")
        fixed = dict(held, receipt="r")
        check_change(held, held)
        check_change(held, fixed, added={"receipt": "r"})
        check_change(fixed, dict(commit="c", receipt="r"), removed={"pending", "active"})
        for actual in (held, dict(fixed, active="x"), dict(fixed, pending="q"),
                       dict(fixed, receipt="z"), dict(fixed, commit="f"), dict(fixed, extra="x")):
            with self.subTest(after=actual), self.assertRaises(AssertionError):
                check_change(held, actual, added={"receipt": "r"})
        with self.assertRaises(AssertionError):
            check_change(fixed, fixed, added={"receipt": "r"})
        with self.assertRaises(AssertionError):
            check_change(held, dict(commit="c"), removed={"pending", "active", "receipt"})
        with self.assertRaises(AssertionError):
            check_change(fixed, dict(commit="c", receipt="r"))


if __name__ == "__main__":
    unittest.main()
