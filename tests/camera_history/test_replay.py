"""Publication boundaries and recovery with an externally verified chain tip."""
from dataclasses import replace
import json
from threading import Barrier, Thread

from test_journal import ARCHIVE, Fixture, VIDEO, claim, scan, timeline
from rl_camera_history.changes import Adopt, Edit
from rl_camera_history.journal import Head, Journal
from rl_camera.intervals import Cancelled


class Replay(Fixture):
    def replay(self, records=None, head=None, video=VIDEO, archive=ARCHIVE, rotation=90):
        return Journal.replay(video, archive, rotation,
                              self.book.records() if records is None else records,
                              self.book.head if head is None else head)

    def test_replay_has_history_but_no_authority(self):
        old = self.ready()
        records = self.book.records()
        new = self.replay()
        self.assertEqual(self.book.view, new.view)
        self.assertEqual(self.book.head, new.head)
        self.assertEqual(records, new.records())
        for raw in records:
            self.assertEqual(self.book.find(raw), new.find(raw))
        self.assertIsNone(self.project(old, access=self.context(video=None)))
        self.assertIsNone(self.project(old, access=self.context(video=timeline())))
        self.assertIsNone(self.project(old, access=self.context(archive="b"*32)))
        self.assertIsNone(self.project(old, access=self.context(rotation=0)))
        self.assertIsNone(self.project(old, access=self.context(head=Head(0, "0"*64))))
        self.send(Edit(claim(3)))
        self.assertIsNone(new.project(self.context(), old, VIDEO.key_at(0), "foot", ()))
        self.assertEqual(records, new.records())

    def test_cross_archive_axis_and_duplicate_key(self):
        self.ready()
        records = self.book.records()
        for video in (timeline(last=3001), timeline(anchor=1), timeline(pts=(-6000,-3000,0,2,6000,12000))):
            self.assertRaises(ValueError, self.replay, video=video)
        self.assertRaises(ValueError, self.replay, archive="2"*32)
        self.assertRaises(ValueError, self.replay, rotation=0)
        r = records[0]
        key, value = next(iter(json.loads(r).items()))
        duplicate = b"{" + json.dumps(key).encode() + b":" + json.dumps(value).encode() + b"," + r[1:]
        for bad in (records[:-1], records[::-1], records+records, records[1:], (),
                    (r+b" ",)+records[1:], (duplicate,)+records[1:]):
            self.assertRaises(ValueError, self.replay, records=bad)
        self.assertRaises(ValueError, self.replay, head=replace(self.book.head, seal="0"*64))
        self.assertRaises(ValueError, self.replay, head=replace(self.book.head, revision=True))

    def test_cancel_at_publication_or_authority_change(self):
        raw = self.request(scan())
        before = self.book.head
        statuses = iter((self.context(), self.context(writable=False)))
        self.assertRaises(ValueError, self.book.commit, raw, lambda: next(statuses))
        self.assertEqual(self.book.head, before)
        for bad in (dict(writable=1), dict(writable=False), dict(revision=True), dict(rotation=90.0),
                    dict(video=None), dict(archive="1"*32), dict(revision=13)):
            self.assertRaises(ValueError, self.book.commit, raw, lambda: self.context(**bad))
        self.assertRaises(Cancelled, self.book.commit, raw, self.context, cancelled=lambda: True)
        self.assertRaises(ValueError, self.book.commit, raw, self.context, cancelled=lambda: 0)
        self.assertEqual(self.book.records(), ())
        self.assertIsNone(self.book.find(raw))

    def test_operation_conflict_and_repeated_lookup(self):
        original = self.request(scan())
        self.operation -= 1
        changed = self.request(Edit(claim(3)))
        stale = self.request(scan())
        receipt = self.book.commit(original, self.context)
        self.revision += 1
        self.assertEqual(receipt, self.book.find(original))
        self.assertRaises(ValueError, self.book.find, changed)
        self.assertRaises(ValueError, self.book.commit, stale, self.context)
        self.assertRaises(ValueError, self.book.commit, original, self.context)
        self.assertEqual(len(self.book.records()), 1)
        self.revision += 7
        self.send(Adopt(receipt.revision))
        self.assertEqual(self.replay().find(original), receipt)

    def test_one_winner_for_simultaneous_edits(self):
        self.ready()
        gate, results = Barrier(2), []
        snapshot = self.context()

        def submit(raw):
            gate.wait()
            try:
                self.book.commit(raw, lambda: snapshot)
            except ValueError:
                results.append("stale")
            else:
                results.append("written")

        jobs = [Thread(target=submit, args=(self.request(Edit(claim(i))),)) for i in (2, 3)]
        for child in jobs:
            child.start()
        for child in jobs:
            child.join(5)
        self.assertEqual(sorted(results), ["stale", "written"])
        self.assertEqual(len(self.book.records()), 5)
        self.assertEqual(self.replay().view, self.book.view)

    def test_invalid_envelopes_are_rejected_without_publication(self):
        original = self.request(scan())
        for raw in (b"", b"[]", bytearray(original), original[:-1], b"NaN", b"{}",
                    b"["*2000+b"]"*2000, original+b"\n", b"\xff"):
            self.assertRaises(ValueError, self.book.commit, raw, self.context)
        self.assertEqual(self.book.records(), ())
