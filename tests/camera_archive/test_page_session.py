"""TEST-234. Only the current comparison may supply a page to its original holder."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import copy
from unittest.mock import patch

from test_transactions import (
    Case, Level, Opinion, Span, changes, files, label, progress, running, token,
)
from rl_imports import ImportSession


class PageSession(Case):
    def setUp(self):
        super().setUp()
        source = self.base / (self._testMethodName + ".mp4")
        with source.open("xb") as out:
            out.write(files.read(self.source, self.source.stat().st_size))
        self.source = source
        self.create()
        self.now = 100.
        self.s = self.session()
        self.ticket = self.begin(self.s)
        self.body = dict(view="bands", side=None, parent=None, offset=0, limit=1)
        self.observe(2, 3, 4)
        self.result = self.compare(3)

    def session(self):
        return self.enterContext(closing(ImportSession(self.db, clock=lambda: self.now)))

    def begin(self, session):
        return session.camera_begin(self.archive, 1, self.fp, 0, "edit", running)

    def observe(self, *positions):
        keys = tuple(self.video.key_at(i) for i in positions)
        count = self.s.camera_observe(self.ticket, keys, lambda _: True, running, progress)
        self.assertEqual(count, len(keys))

    def change(self, i):
        scope = Span.frames(self.video, 0, len(self.video))
        return changes.Edit(Opinion("edge", scope, Level.MANUAL, self.video.key_at(i), "cut"))

    def compare(self, i):
        return self.s.camera_impact(self.ticket, self.change(i), running, progress)

    def page(self, offset=0, *, cancelled=running):
        return self.s.camera_impact_page(self.ticket, self.result, dict(self.body, offset=offset), cancelled)

    def test_pages_are_detached_repeatable_and_keep_preparation_available(self):
        self.assertEqual(len(self.result.bands), 2)
        first, last = self.page(), self.page(1)
        self.assertEqual(first["total"], 2)
        self.assertEqual(first["summary"], last["summary"])
        self.assertEqual(first["summary"]["fingerprint"], self.fp)
        self.assertEqual((first["summary"]["revision"], first["summary"]["head"]), (1, 0))
        a, b = first["rows"][0], last["rows"][0]
        self.assertEqual((a["position"], a["start"], a["stop"]), (0, 0, 3))
        self.assertEqual((b["position"], b["start"], b["stop"]), (1, 3, len(self.video)))
        self.assertEqual(a["span"]["stop"], str(self.video.key_at(3).pts))
        self.assertEqual(b["span"]["first"], a["span"]["stop"])
        self.assertIsNone(b["span"]["stop"])
        self.assertEqual(b["after"]["cuts"], ["cut"])
        b["after"]["cuts"].clear()
        self.assertEqual(self.page(1)["rows"][0]["after"]["cuts"], ["cut"])
        self.assertEqual(first, self.page())
        self.assertFalse(self.s.issued)
        op = token()
        expected = self.db.camera_prepare(self.archive, 1, op, self.fp, self.change(3), running, progress)
        self.assertEqual(self.s.camera_prepare(self.ticket, op, self.change(3), running, progress), expected)
        self.reject("DENIED", self.page)
        self.assertIsNone(self.find(op, expected))
        self.assertIsNone(self.rows(1))
        self.assertEqual(self.db.status()[0], 1)

    def test_wrong_connection_thread_and_ticket_never_consume_original(self):
        other = self.session()
        self.reject("DENIED", other.camera_impact_page, self.ticket, self.result, self.body, running)
        self.reject("DENIED", self.s.camera_impact_page, object(), self.result, self.body, running)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(self.reject, "DENIED", self.page).result(timeout=10)
        self.assertEqual(self.page()["total"], 2)

    def test_exact_copy_is_not_the_delivered_object(self):
        other = copy(self.result)
        self.assertIsNot(other, self.result)
        self.assertEqual(other, self.result)
        self.reject("DENIED", self.s.camera_impact_page, self.ticket, other, self.body, running)

    def test_identical_new_comparison_invalidates_prior_object(self):
        replacement = self.compare(3)
        self.assertIsNot(replacement, self.result)
        self.assertEqual(replacement, self.result)
        self.reject("DENIED", self.page)

    def test_changed_choice_replaces_result_and_rows(self):
        old = self.result
        self.result = self.compare(4)
        self.assertEqual(self.page()["rows"][0]["stop"], 4)
        self.reject("DENIED", self.s.camera_impact_page, self.ticket, old, self.body, running)

    def test_observing_again_invalidates_previous_pages(self):
        self.page()
        self.observe(3)
        self.reject("DENIED", self.page, 1)

    def test_index_outside_result_is_invalid(self):
        self.reject("INVALID", self.page, len(self.result.bands))

    def test_page_at_119_seconds_does_not_extend_expiry(self):
        self.now += 119
        self.page()
        self.now += 1
        self.reject("DENIED", self.page, 1)

    def test_cancel_invalidates_request(self):
        self.page()
        self.reject("DENIED", lambda: self.page(1, cancelled=lambda: True))
        self.reject("DENIED", self.page)

    def test_different_global_revision_with_same_camera_head(self):
        self.page()
        self.db.library_annotate(self.archive, 1, token(), label(self.fp))
        self.reject("STALE", self.page, 1)
        self.assertIsNone(self.rows(2))

    def test_same_size_rewrite_between_pages(self):
        self.page()
        size = self.source.stat().st_size
        with self.source.open("r+b") as stream:
            b = stream.read(1)
            stream.seek(0)
            stream.write(bytes([b[0] ^ 1]))
        self.assertEqual(size, self.source.stat().st_size)
        self.reject("CONFLICT", self.page, 1)

    def at_delivery(self, action):
        # Arm only after the operation has produced the page, before the
        # connection checks expiry and ownership for the last time.
        original = self.db._camera_delivery
        phase = []

        def delivery(*args, **kwargs):
            if not phase:
                phase.append("computed")
            return original(*args, **kwargs)

        def cancelled():
            if phase == ["computed"]:
                phase.append("delivery")
                action()
            return False

        with patch.object(self.db, "_camera_delivery", delivery):
            try:
                return self.page(1, cancelled=cancelled)
            finally:
                self.assertEqual(phase, ["computed", "delivery"])
                with self.source.open("r+b") as stream:
                    self.assertTrue(stream.writable())

    def test_source_held_through_last_callback_then_released(self):
        def attempt_write():
            with self.assertRaises(PermissionError):
                self.source.open("r+b").close()

        self.assertEqual(self.at_delivery(attempt_write)["rows"][0]["position"], 1)

    def test_another_connection_replaces_owner_before_delivery(self):
        other = self.session()

        def replace():
            self.reject("BUSY", self.page)
            self.begin(other)

        self.reject("DENIED", self.at_delivery, replace)
        self.reject("DENIED", self.page)

    def test_expiry_at_delivery_releases_source(self):
        def expire():
            self.now += 120

        self.reject("DENIED", self.at_delivery, expire)

    def test_exception_at_delivery_releases_source_and_retires_ticket(self):
        def fail():
            raise RuntimeError("controlled interruption")

        self.assertRaises(RuntimeError, self.at_delivery, fail)
        self.assertFalse(self.s.busy)
        self.reject("DENIED", self.page)
