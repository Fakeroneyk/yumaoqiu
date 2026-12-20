"""Only a new association may connect a verified d10 record to a camera."""
from dataclasses import replace
from pathlib import Path
import sys

from test_journal import ARCHIVE, Fixture, VIDEO, key, span, claim, scan, court
from rl_camera_history.changes import Adopt, Confirm, Edit, Link
from rl_camera_history import legacy
from rl_camera_history.journal import Journal
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"src/core"))
import rl_quality


class Links(Fixture):
    def setUp(self):
        super().setUp()
        self.quality = rl_quality.History()
        self.history = dict(fingerprint=VIDEO.fingerprint, clip=None, offset=0)
        for i, rev in ((0, 2), (3, 5)):
            clip = dict(stream=1, startTicks=str(key(i).pts+6000), stopTicks="21000",
                        firstPts=str(key(i).pts), frames=6-i)
            self.quality.append(dict(fingerprint=VIDEO.fingerprint, sample=f"{rev:032x}", observed=False,
                                     answers=dict(court="good", feet="adjust", far="keep", shake="keep"),
                                     version=0, restore=0, clip=clip), rev)
        self.before = self.read(ARCHIVE, self.history)

    def read(self, archive, query):
        self.assertEqual(archive, ARCHIVE)
        rl_quality.query(query)
        return self.quality.page(query, True)

    def link(self, first, rev, binding):
        _, digest = legacy.resolve(VIDEO, ARCHIVE, key(first), rev, self.read)
        return Link(key(first), rev, digest, binding and binding.court)

    def save(self, link):
        self.book.commit(self.request(link), self.context, read_page=self.read)
        self.revision += 1

    def test_legacy_unchanged_and_not_split(self):
        b = self.ready()
        link = self.link(0, 2, b)
        self.save(link)
        original = self.book.view.links
        self.assertEqual(original[0].sample, span())
        self.assertEqual((original[0].camera, original[0].court), (b.camera, b.court))
        self.assertRaises(ValueError, self.save, link)
        self.send(Edit(claim(3)))
        self.send(Confirm(span(0, 3)))
        self.send(Confirm(span(3, 6)))
        self.send(court(3, 6))
        selected = self.book.view.courts[0].binding
        self.assertRaises(ValueError, self.save, replace(link, court=selected.court))
        self.assertRaises(ValueError, self.save, replace(link, court=None))
        self.assertEqual(original, self.book.view.links)
        self.save(self.link(3, 5, selected))
        self.assertEqual(self.book.view.links[1].sample, span(3, 6))
        reopened = Journal.replay(VIDEO, ARCHIVE, 90, self.book.records(), self.book.head, read_page=self.read)
        self.assertEqual(reopened.view, self.book.view)
        self.assertEqual(self.before, self.read(ARCHIVE, self.history))
        for row in self.before["rows"]:
            self.assertIsNone(row["cameraVersion"])
            self.assertIsNone(row["courtVersion"])

    def test_no_auto_calibration_from_a_quality_review(self):
        self.send(Adopt(self.send(scan())))
        self.send(Confirm(span()))
        link = self.link(0, 2, None)
        self.save(link)
        self.assertEqual(self.book.view.courts, ())
        self.assertTrue(self.book.refusals(self.context(), None, span()))
        self.assertRaises(ValueError, self.save, replace(link, row_digest="0"*64))
        self.assertRaises(ValueError, self.save, replace(link, first=key(3)))
        self.assertRaises(ValueError, self.save, replace(link, version=self.revision+1))
        self.assertRaises(ValueError, self.save, replace(link, version=5))
        self.assertRaises(ValueError, self.save, replace(link, court="f"*64))
        self.assertRaises(ValueError, Journal.replay, VIDEO, ARCHIVE, 90, self.book.records(), self.book.head)
        self.assertEqual(self.before, self.read(ARCHIVE, self.history))

    def test_reentrant_callback_cannot_edit_head(self):
        self.ready()
        request = self.request(self.link(0, 2, None))
        other = self.request(Edit(claim(3)))
        before = self.book.head

        def malicious(archive, query):
            self.book.commit(other, self.context)
            return self.read(archive, query)

        self.assertRaises(ValueError, self.book.commit, request, self.context, read_page=malicious)
        self.assertEqual(before, self.book.head)
        self.assertIsNone(self.book.find(request))
        self.assertIsNone(self.book.find(other))
