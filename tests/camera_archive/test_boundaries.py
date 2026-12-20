"""Source loss, critical-section cancellation, and structurally inconsistent records."""
from contextlib import chdir, closing
import json
from unittest.mock import patch

from test_transactions import (
    Archive, Case, LibraryError, changes, digest, encode, files, label, prepared, progress, running, scan, token,
)
import rl_camera_archive as camera
import rl_library


class Boundaries(Case):
    def setUp(self):
        super().setUp()
        self.create()
        self.op = token()
        self.raw = prepared(self.video, self.archive, 1, self.op)

    def test_origin_absent_history_still_viewable(self):
        result = self.save(self.op, self.raw, 1)
        next_op = token()
        raw = self.db.camera_prepare(self.archive, 2, next_op, self.fp, changes.Adopt(2), running, progress)
        original = self.rows(2)
        self.db.close()
        target = self.work/"without-origins"
        target.mkdir()
        with files.pin(target):
            copied = 0
            for p in self.root.rglob("*"):
                copy = target/"archive"/p.relative_to(self.root)
                if files.native(p).is_file():
                    files.native(copy.parent).mkdir(exist_ok=True, parents=True)
                    rl_library.write_new(copy, files.read(p, 1048576))
                    copied += 1
            self.assertEqual(copied, 11)
            with chdir(target), closing(Archive()) as db:
                self.assertEqual(db.status()[0], 2)
                self.assertEqual(db.camera_history(self.archive, 2, self.fp), original)
                self.assertEqual(db.camera_find(self.archive, self.op, self.fp, self.raw), result)
                self.reject("MISSING", db.camera_save, self.archive, 2, next_op, self.fp, raw, running, progress)
                self.reject("MISSING", db.camera_prepare, self.archive, 2, next_op, self.fp,
                            changes.Adopt(2), running, progress)
                self.assertIsNone(db.camera_find(self.archive, next_op, self.fp, raw))
                self.assertEqual(db.status()[0], 2)

    def test_reentry_during_real_probe(self):
        seen = []

        def update(phase, *args):
            if phase == "probe":
                seen.append(phase)
                self.reject("BUSY", self.db.library_annotate, self.archive, 1, token(), label(self.fp))
                self.reject("BUSY", self.save, self.op, self.raw, 1)

        self.db.camera_save(self.archive, 1, self.op, self.fp, self.raw, running, update)
        self.assertEqual(seen, ["probe"])
        self.assertEqual(self.reopen(), 2)

    def test_cancel_when_both_publications_are_prepared(self):
        def final():
            return bool(list((self.root/"receipts").glob(".*.tmp")))

        self.reject("DENIED", self.save, self.op, self.raw, 1, self.fp, final)
        self.assertTrue(final())
        self.assertEqual(self.reopen(), 1)
        self.assertIsNone(self.find(self.op, self.raw))
        self.assertIsNone(self.rows(1))
        self.save(self.op, self.raw, 1)
        self.assertEqual(self.reopen(), 2)

    def test_retry_different_outer_revision_is_not_same_request(self):
        saved = self.save(self.op, self.raw, 1)
        self.reject("CONFLICT", self.save, self.op, self.raw, 2)
        self.assertEqual(self.find(self.op, self.raw), saved)
        self.assertEqual(self.reopen(), 2)

    def test_source_changed_at_last_check(self):
        import rl_sources

        hold = rl_sources._hold
        seen = []

        def acquire(stack, path, changed):
            source, size, recheck = hold(stack, path, changed)

            def check():
                recheck()
                if path == self.source and list((self.root/"receipts").glob(".*.tmp")):
                    seen.append(True)
                    raise LibraryError("CONFLICT", "changed")

            return source, size, check

        with patch.object(rl_sources, "_hold", acquire):
            self.reject("CONFLICT", self.save, self.op, self.raw, 1)
        self.assertEqual(seen, [True])
        self.assertEqual(self.reopen(), 1)
        self.assertIsNone(self.find(self.op, self.raw))

    def _cancel_at_source(self, *, closing_writer=False, preparing=False):
        import rl_sources

        seen = []
        hold = rl_sources._hold

        def acquire(stack, path, changed):
            source, size, recheck = hold(stack, path, changed)

            def check():
                recheck()
                if path == self.source:
                    seen.append(True)
                    if len(seen) == 2 and preparing:
                        stopped.append(True)
                    if not preparing and list((self.root/"receipts").glob(".*.tmp")):
                        if closing_writer:
                            self.db.close()
                        else:
                            stopped.append(True)

            return source, size, check

        stopped = []
        with patch.object(rl_sources, "_hold", acquire):
            with self.assertRaises(LibraryError):
                if preparing:
                    self.db.camera_prepare(self.archive, 1, self.op, self.fp, scan(self.video),
                                           lambda: bool(stopped), progress)
                else:
                    self.save(self.op, self.raw, 1, self.fp, lambda: bool(stopped))
        self.assertTrue(self.db._closed if closing_writer else stopped)
        self.assertEqual(self.reopen(), 1)
        self.assertIsNone(self.find(self.op, self.raw))

    def test_cancel_during_last_source_check(self):
        self._cancel_at_source()

    def test_writer_closed_during_last_source_check(self):
        self._cancel_at_source(closing_writer=True)

    def test_prepare_cancel_during_last_source_check(self):
        self._cancel_at_source(preparing=True)

    def test_new_core_is_a_required_input(self):
        import sys
        from test_transactions import ROOT

        with patch.object(sys, "path", [str(ROOT/"build-support"), *sys.path]):
            import production_inputs
        other = self.work/"inputs"
        omitted = other/"src/core/rl_camera_archive.py"
        for f in production_inputs.required_sample(other):
            if f != omitted:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"sample")
        with self.assertRaises(ValueError):
            production_inputs.snapshot(other, lambda p: digest(p.read_bytes()))
        omitted.write_bytes(b"sample")
        self.assertIn("src/core/rl_camera_archive.py",
                      production_inputs.snapshot(other, lambda p: digest(p.read_bytes())))

    def test_writer_closed_at_publication(self):
        closed = []

        def final():
            if list((self.root/"receipts").glob(".*.tmp")) and not closed:
                self.db.close()
                closed.append(True)
            return False

        with self.assertRaises(LibraryError):
            self.save(self.op, self.raw, 1, self.fp, final)
        self.assertTrue(closed)
        self.assertEqual(self.reopen(), 1)
        self.assertIsNone(self.find(self.op, self.raw))

    def test_prepared_request_never_rebinds_after_another_commit(self):
        self.db.library_annotate(self.archive, 1, token(), label(self.fp))
        self.reject("STALE", self.save, self.op, self.raw, 1)
        self.reject("INVALID", self.save, self.op, self.raw, 2)
        self.assertIsNone(self.find(self.op, self.raw))
        self.assertEqual(self.reopen(), 2)

    def test_large_or_invalid_input(self):
        for raw in (b"", b"x"*1048577, bytearray(self.raw), None, b"[]", b"{", self.raw+b" "):
            self.reject("INVALID", self.save, self.op, raw, 1)
        self.assertEqual(self.reopen(), 1)

    def test_listing_skips_index_but_history_rechecks_and_can_cancel(self):
        self.save(self.op, self.raw, 1)
        with patch.object(camera.axis, "read_object", side_effect=AssertionError("bulk index read")):
            self.assertEqual(self.reopen(), 2)
            self.assertEqual(self.db.library_rows(self.archive, 2, 0, 1)[0]["fingerprint"], self.fp)
        self.reject("DENIED", self.db.camera_history, self.archive, 2, self.fp, lambda: True)
        self.assertEqual(self.rows(2).pending, (2,))

    def _replace_last(self, change):
        self.save(self.op, self.raw, 1)
        self.db.close()
        path = self.root/"commits/000000000002.json"
        receipt = self.root/"receipts"/path.name
        previous = files.read(path, 1048576)
        state = json.loads(previous)["state"]
        rl_library.write_new(self.work/"original.json", previous)
        rl_library.write_new(self.work/"original-receipt.json", files.read(receipt, 1048576))
        folder = self.root/"videos"/self.fp/"camera"
        change(state, folder)
        data = encode(dict(state=state, sha256=digest(encode(state))))
        self.assertNotEqual(previous, data)
        path.write_bytes(data)
        receipt.write_bytes(encode(dict(archive=self.archive, rev=2, sha256=digest(data))))

    def test_rehashed_wrong_tick_not_loaded_or_extended(self):
        def replace(state, folder):
            body = bytearray(files.read(folder/(state["index"]+".axis"), 1048576))
            body[83+8] ^= 1
            state["index"] = digest(body)
            rl_library.write_new(folder/(state["index"]+".axis"), bytes(body))

        self._replace_last(replace)
        self.assertEqual(self.reopen(), 2)
        self.reject("UNAVAILABLE", self.rows, 2)
        self.reject("UNAVAILABLE", self.find, self.op, self.raw)
        self.reject("UNAVAILABLE", self.db.camera_prepare, self.archive, 2, token(), self.fp,
                    changes.Adopt(2), running, progress)
        self.assertEqual(self.db.status()[0], 2)

    def test_rehashed_illegal_event_not_loadable(self):
        def replace(state, folder):
            row = json.loads(self.raw)
            row["change"] = dict(kind="adopt", scan=1)
            raw = encode(row)
            state.update(event=digest(raw), request=camera.request(self.archive, self.fp, raw))
            rl_library.write_new(folder/(state["event"]+".json"), raw)

        self._replace_last(replace)
        self.assertEqual(self.reopen(), 2)
        self.reject("UNAVAILABLE", self.rows, 2)
        self.assertEqual(self.db.status()[0], 2)

    def test_disagreement_on_previous_local_revision(self):
        self._replace_last(lambda state, _: state.update(previous=1))
        with closing(Archive()) as db:
            self.reject("UNAVAILABLE", db.camera_history, self.archive, 2, self.fp)
