"""d10a. Version ownership, partial edits, precise identity and old archives on NTFS."""
from contextlib import chdir, closing
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/core"))
from rl_archive import Archive, _receipt
from rl_library import LibraryError, digest, encode, read_json


def token():
    return uuid4().hex


def clip(start=0, *, stream=0, pts=-120, frames=2, length=600000):
    return dict(stream=stream, firstPts=str(pts), startTicks=str(start), stopTicks=str(start+length),
                frames=frames)


def change(fp, previous=0, span=None, **fields):
    answers = dict.fromkeys(("court", "feet", "far", "shake"), "keep")
    answers.update(fields)
    return dict(fingerprint=fp, clip=span or clip(), version=previous,
                sample=token(), restore=0, answers=answers, observed=answers["shake"] in ("good", "adjust"))


class QualityArchive(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".local" / "147"
        parent.mkdir(exist_ok=True, parents=True)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=parent)))
        self.work = tmp / "隔离"
        self.work.mkdir()
        self.source = tmp / "同名.mp4"
        self.enterContext(chdir(self.work))
        self.root = self.work / "archive"
        self.reopen()
        self.archive = self.db.status()[1]["archive"]

    def reopen(self):
        if hasattr(self, "db"):
            self.db.close()
        self.db = self.enterContext(closing(Archive()))

    def add(self, data=b"test", managed=False):
        self.source.write_bytes(data)
        fp = digest(data)
        staged = None
        if managed:
            folder = self.work / "staging" / fp
            folder.mkdir(parents=True)
            part = folder / "source.part"
            part.write_bytes(data)
            staged = str(part)
        item = dict(fingerprint=fp, name=self.source.name, source=str(self.source), size=len(data),
                    mode="managed" if managed else "reference", staged=staged)
        key = token()
        self.db.library_commit(self.archive, self.rev(), key, digest(key.encode()), item, lambda: False)
        return fp

    def rev(self):
        return self.db.status()[0]

    def save(self, body, key=None, rev=None):
        return self.db.quality_save(self.archive, self.rev() if rev is None else rev, key or token(), body)

    def history(self, fp, span=None, offset=0):
        return self.db.quality_history(self.archive, self.rev(), dict(fingerprint=fp, clip=span, offset=offset))

    def failure(self, code, fn, *args):
        with self.assertRaises(LibraryError) as ctx:
            fn(*args)
        self.assertEqual(ctx.exception.code, code)

    def test_partial_revoke_restore_and_reopen(self):
        fp = self.add()
        initial = change(fp, court="good", shake="adjust")
        self.assertEqual(self.history(fp), dict(fingerprint=fp, supported=True, offset=0, total=0, rows=[]))
        self.assertEqual(self.save(initial), (2, dict(state="saved", version=2, fingerprint=fp, recordings=1)))
        self.save(change(fp, 2, feet="adjust"))
        self.reopen()
        two, one = self.history(fp)["rows"]
        self.assertEqual(two["answers"], dict(court="good", feet="adjust", far="unknown", shake="adjust"))
        self.assertEqual(two["origins"], dict(court=2, feet=3, far=0, shake=2))
        self.assertTrue(one["observed"])
        self.assertFalse(two["observed"])
        self.assertEqual((two["previous"], one["previous"]), (2, 0))
        self.assertIsNone(one["cameraVersion"])
        self.assertIsNone(one["courtVersion"])
        self.assertNotIn("sample", one)
        self.assertNotIn("source", one)
        self.save(change(fp, 3, court="unknown", feet="unknown", shake="unknown"))
        self.assertEqual(set(self.history(fp)["rows"][0]["origins"].values()), {0})
        self.source.rename(self.source.with_suffix(".mov"))
        self.save(dict(initial, answers=two["answers"], version=4, restore=3, sample=None, observed=False))
        self.reopen()
        head = self.history(fp)["rows"][0]
        self.assertEqual((head["previous"], head["restore"], head["version"]), (4, 3, 5))
        self.assertEqual(head["origins"], two["origins"])
        self.assertFalse(head["observed"])
        self.assertEqual(head["answers"], two["answers"])
        self.save(dict(initial, answers=one["answers"], version=5, restore=2, sample=None, observed=False))
        self.save(dict(initial, answers=head["answers"], version=6, restore=5, sample=None, observed=False))
        self.assertEqual(self.history(fp)["rows"][0]["origins"], two["origins"])
        self.assertEqual(self.history(fp)["total"], 6)

    def test_precision_filters_paging_and_interleaved_labels(self):
        a = self.add(managed=True)
        b = self.add(b"second")
        start = 2**53 + 1
        spans = [clip(start+i, pts=start+i+100) for i in range(21)]
        spans += [clip(start, pts=start+100, stream=1)]
        for item in spans:
            self.save(change(a, span=item, far="adjust"))
        self.db.library_annotate(self.archive, self.rev(), token(), dict(fingerprint=a, version=0,
                                 labels=dict(session="场次", opponent="", goal="步法")))
        self.save(change(a, 3, spans[0], court="good"))
        self.save(change(b, span=spans[0], far="good"))
        self.reopen()
        self.assertEqual(self.history(a)["total"], 23)
        self.assertEqual(len(self.history(a)["rows"]), 20)
        self.assertEqual([r["version"] for r in self.history(a, offset=20)["rows"]], [5, 4, 3])
        self.assertEqual(self.history(a, offset=40)["rows"], [])
        self.assertEqual([r["version"] for r in self.history(a, spans[0])["rows"]], [26, 3])
        self.assertEqual([r["version"] for r in self.history(a, spans[1])["rows"]], [4])
        self.assertEqual(self.history(b, spans[0])["rows"][0]["version"], 27)
        order = self.db.library_rows(self.archive, self.rev(), 0, 20)
        self.assertEqual([row["fingerprint"] for row in order], [b, a])
        labels = self.db.library_search(self.archive, self.rev(), 0, dict(session="", opponent="", goal="步法"))
        self.assertEqual(labels["rows"][0]["version"], 25)
        self.assertEqual((self.root / "videos" / a / "source.mp4").read_bytes(), b"test")

    def test_replay_conflicts_and_reader(self):
        fp = self.add()
        msg = change(fp, far="good")
        op = token()
        with closing(Archive()) as reader:
            self.assertTrue(reader.status()[1]["readOnly"])
            self.failure("DENIED", reader.quality_save, self.archive, 1, op, msg)
            self.assertIsNone(reader.quality_find(self.archive, op, msg))
            receipt = self.save(msg, op)
            self.assertEqual(reader.quality_find(self.archive, op, msg), receipt)
            self.failure("STALE", reader.quality_history, self.archive, 1, dict(fingerprint=fp, clip=None, offset=0))
            self.failure("DENIED", reader.quality_save, self.archive, 1, op, msg)
        self.save(change(fp, 2, far="adjust"))
        self.reopen()
        self.assertEqual(self.save(msg, op, 1), receipt)
        self.assertEqual(self.db.quality_find(self.archive, op, msg), receipt)
        self.failure("CONFLICT", self.save, dict(msg, sample=token()), op, 1)
        self.failure("STALE", self.save, change(fp, 2, feet="good"))
        self.failure("STALE", self.save, change(fp, 3, feet="good"), token(), 2)
        self.failure("DENIED", self.db.quality_save, token(), 3, token(), msg)
        self.failure("MISSING", self.history, "0"*64)
        self.failure("MISSING", self.save, change("0"*64, feet="good"))
        self.assertEqual(self.rev(), 3)

    def test_bad_restore_and_sample_reuse(self):
        fp = self.add()
        first = change(fp, court="good")
        self.save(first)
        other = change(fp, span=clip(1, pts=-119), far="good")
        self.save(other)
        self.save(change(fp, 2, court="adjust"))
        restore = dict(first, sample=None, restore=2, version=4, answers=self.history(fp, clip())["rows"][1]["answers"])
        for wrong in [dict(restore, restore=n) for n in (0, 1, 3, 4, 5)] + [
                dict(restore, answers=dict(restore["answers"], court="adjust")),
                dict(restore, observed=True), dict(restore, sample=token()),
                dict(restore, answers=first["answers"]), dict(first, version=4),
                change(fp, 4, court="adjust"), change(fp, 4), change(fp, 4, far="unknown")]:
            with self.subTest(wrong=wrong), self.assertRaises(LibraryError):
                self.save(wrong)
        self.assertEqual(self.rev(), 4)
        self.assertEqual(self.save(restore)[0], 5)

    def test_bad_bodies_are_not_disk_failures(self):
        fp = self.add()
        good = change(fp, court="good")
        invalid = [None, True, {}, change(fp), change(fp, feet="unknown"), dict(good, extra=0)]
        for k, values in dict(version=[True, -1, 10**12], restore=[True, -1, 10**12], sample=[None, "", [], "A"*32],
                              fingerprint=[None, "F"*64], observed=[1, True], clip=[None, [], {}],
                              answers=[1, dict(good["answers"], feet=[]), {"court":"good"}]).items():
            invalid.extend(dict(good, **{k:x}) for x in values)
        for k, values in dict(stream=[True, -1, 32], frames=[True, 0, 1025, 600001],
                              startTicks=[1, "0.0", "00", "-1", "٠", str(2**63)],
                              firstPts=[0, " 1", "-0", "+1", str(-2**63), str(2**63-1)],
                              stopTicks=["0", "1", "600001", "5\n", "0"*5000]).items():
            invalid.extend(dict(good, clip=dict(clip(), **{k:x})) for x in values)
        invalid += [change(fp, span=clip(frames=1), shake="good"), dict(good, clip=clip(12, pts=-2**63+1))]
        for bad in invalid:
            with self.subTest(value=str(bad)[:52]):
                self.failure("INVALID", self.save, bad)
        for n in (False, 1, 19, -20, 2**31):
            self.failure("INVALID", self.history, fp, None, n)
        self.assertEqual(self.rev(), 1)
        self.assertFalse((self.root / "videos" / fp / "quality").exists())

    def reset_capabilities(self, features):
        self.db.close()
        meta = dict(archive=self.archive, format=1)
        if features is not None:
            meta["features"] = features
        payload = encode(meta)
        first = "000000000000.json"
        path = self.root / "commits" / first
        data = read_json(path)[0]["state"]
        data["parent"] = digest(payload)
        raw = encode(dict(state=data, sha256=digest(encode(data))))
        (self.root / "manifest.json").write_bytes(payload)
        path.write_bytes(raw)
        (self.root / "receipts" / first).write_bytes(_receipt(self.archive, 0, digest(raw)))
        self.reopen()

    def test_old_archives_are_not_upgraded(self):
        self.assertEqual(read_json(self.root/"manifest.json")[0]["features"], ["recordingLabels","recordingQuality"])
        for features in (["recordingQuality"], ["recordingLabels"]*2, ["recordingLabels", "unknown"]):
            self.reset_capabilities(features)
            with self.assertRaises(ValueError):
                self.db.status()
        self.reset_capabilities(["recordingLabels"])
        before = (self.root/"manifest.json").read_bytes()
        fp = self.add()
        self.assertFalse(self.history(fp)["supported"])
        self.failure("DENIED", self.save, change(fp, feet="adjust"))
        self.db.library_annotate(self.archive, 1, token(), dict(fingerprint=fp, version=0,
                                 labels=dict(session="", opponent="", goal="步法")))
        self.assertEqual((self.root/"manifest.json").read_bytes(), before)

    def test_legacy_without_any_capability(self):
        self.reset_capabilities(None)
        fp = self.add()
        self.assertEqual(self.history(fp), dict(fingerprint=fp, supported=False, offset=0, total=0, rows=[]))
        self.failure("DENIED", self.save, change(fp, court="good"))
        self.assertEqual(self.rev(), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
