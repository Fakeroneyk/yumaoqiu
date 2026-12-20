"""TEST-227A. Bit boundaries and the separate calibration geometry requirement."""
from contextlib import closing
from dataclasses import replace
import unittest
from unittest.mock import patch

from test_transactions import Case, Level, Opinion, PLANE, Span, changes, digest, progress, running, scan, token
from rl_imports import ImportSession
import rl_camera_observation as target


class Ranges(unittest.TestCase):
    def test_all_subranges_with_each_possible_hole(self):
        for length in (1, 7, 8, 9, 16, 25, 41):
            for hole in range(length + 1):
                seen = target.Observed(None, length, False)
                for i in reversed(range(length)):
                    if i != hole:
                        seen.mark(i)
                        seen.mark(i)
                for start in range(-1, length + 1):
                    for stop in range(length + 2):
                        expected = 0 <= start < stop <= length and not start <= hole < stop
                        self.assertIs(seen.covers(start, stop), expected, (length, hole, start, stop))

    def test_storage_at_maximum_frame_count(self):
        length = 20_000_000
        seen = target.Observed(None, length, False)
        self.assertEqual(len(seen._bits), 2_500_000)
        seen.mark(length - 1)
        self.assertTrue(seen.covers(length - 1, length))
        self.assertFalse(seen.covers(0, length))

    def test_geometry_selects_only_one_matching_non_cover_video_track(self):
        track = dict(codec_type="video", disposition={"attached_pic": 0}, index=1,
                     sample_aspect_ratio="1:1")
        cover = dict(track, index=0, disposition={"attached_pic": 1})
        for rows, ok in (([cover, track], True), ([track, track], False), ([cover], False),
                         ([dict(track, index=0)], False), ([dict(track, sample_aspect_ratio="2:1")], False)):
            with patch.object(target.rl_media, "_run", return_value=rows):
                self.assertIs(target._square_pixels(None, 1, running), ok)


class Calibration(Case):
    def test_all_anchors_with_controlled_geometry(self):
        # Override only parsed aspect ratio. File and decoded pixels are unchanged.
        self.create()
        whole = Span.frames(self.video, 0, len(self.video))
        for rev, action in enumerate((scan(self.video), changes.Adopt(2), changes.Confirm(whole)), 1):
            op = token()
            raw = self.db.camera_prepare(self.archive, rev, op, self.fp, action, running, progress)
            self.save(op, raw, rev)
        keys = tuple(self.video.key_at(i) for i in (1, 40))
        survey = changes.Survey(whole, keys, "left", "baseline-a", PLANE, digest(b"v1"))
        session = self.enterContext(closing(ImportSession(self.db)))
        original = target.preview._streams

        def square(output):
            rows = original(output)
            for row in rows:
                if row["index"] == self.video.stream:
                    self.assertNotEqual(row.get("sample_aspect_ratio"), "1:1")
                    row["sample_aspect_ratio"] = "1:1"
            return rows

        with patch.object(target.preview, "_streams", square):
            for batch in (keys[1:], keys[::-1]):
                ticket = session.camera_begin(self.archive, 4, self.fp, 4, "survey", running)
                count = session.camera_observe(ticket, batch, lambda picture: True, running, progress)
                self.assertEqual(count, len(batch))
                op = token()
                if len(batch) < 2:
                    self.reject("DENIED", session.camera_prepare, ticket, op, survey, running, progress)
                else:
                    expected = self.db.camera_prepare(self.archive, 4, op, self.fp, survey, running, progress)
                    self.assertTrue(session.camera_prepare(ticket, op, survey, running, progress) == expected)
        self.assertEqual(self.db.status()[0], 4)


class ManualEvent(Case):
    def test_cannot_shorten_the_original_scope_when_dismissing_manual_cut(self):
        self.create()
        scope = Span.frames(self.video, 1, 4)
        cut = changes.Edit(Opinion("manual", scope, Level.MANUAL, self.video.key_at(3), "cut"))
        op = token()
        raw = self.db.camera_prepare(self.archive, 1, op, self.fp, cut, running, progress)
        self.save(op, raw, 1)
        self.assertEqual(self.reopen(), 2)
        session = self.enterContext(closing(ImportSession(self.db)))
        for interval, indices, code in ((Span.frames(self.video, 3, 4), (3,), "INVALID"),
                                        (scope, (3,), "DENIED"), (scope, (3, 1, 2), None)):
            ticket = session.camera_begin(self.archive, 2, self.fp, 2, "edit", running)
            batch = tuple(self.video.key_at(i) for i in indices)
            count = session.camera_observe(ticket, batch, lambda picture: True, running, progress)
            self.assertEqual(count, len(indices))
            dismiss = changes.Edit(Opinion("manual", interval, Level.MANUAL, None, "dismiss"))
            if code:
                self.reject(code, session.camera_prepare, ticket, token(), dismiss, running, progress)
            else:
                self.assertIs(type(session.camera_prepare(ticket, token(), dismiss, running, progress)), bytes)
        self.assertEqual(self.db.status()[0], 2)
