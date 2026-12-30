"""TEST-238. Protect the registered origin through frame delivery and acknowledgement."""
from contextlib import closing
from hashlib import sha256
from unittest.mock import patch

from test_transactions import Case, encode, files, progress, read_json, running
from rl_imports import ImportSession
from rl_timeline import reader
import rl_ingest


class FrameSource(Case):
    def setUp(self):
        super().setUp()
        # All edits below target a fresh fixture in this test's own directory.
        copy = self.base / (self._testMethodName + ".mp4")
        with copy.open("xb") as output:
            output.write(files.read(self.source, self.source.stat().st_size))
        self.source = copy
        self.window, self.choice = object(), object()

    def start(self, managed=False):
        self.create(managed=managed)
        self.mapping = self.work / "origins" / self.archive / self.fp / (self.import_op + ".json")
        self.managed = self.root / "videos" / self.fp / "source.mp4"
        self.protected = (self.managed,) if managed else (self.source, self.mapping)
        self.session = self.enterContext(closing(ImportSession(self.db)))
        self.ticket = self.session.camera_begin(self.archive, 1, self.fp, 0, "edit", running)

    def fetch(self, stop=running):
        self.frame = self.session.camera_frame(self.ticket, self.video.key_at(7), self.window,
                                               self.choice, stop, progress)

    def block(self, stop=running):
        part = self.session.camera_block(self.ticket, self.frame, 0, stop)
        self.assertEqual(len(part.data), self.frame.size)
        self.assertIsNotNone(part.receipt)
        self.receipt = part.receipt
        self.digest = sha256(part.data).hexdigest()

    def present(self, stop=running):
        return self.session.camera_presented(self.ticket, self.receipt, self.window, self.choice,
                                             self.digest, True, stop)

    def rewrite(self, path):
        size = path.stat().st_size
        with path.open("r+b") as stream:
            old = stream.read(1)
            stream.seek(0)
            stream.write(bytes([old[0] ^ 1]))
        self.assertEqual(path.stat().st_size, size)

    def released(self):
        for path in self.protected:
            with files.native(path).open("r+b") as stream:
                self.assertTrue(stream.writable())
        self.assertFalse(self.session.busy)

    def at_delivery(self, action, fail=False):
        original = self.db._camera_delivery
        stages = []

        def delivery(*args, **kwargs):
            stages.append("computed")
            return original(*args, **kwargs)

        def stop():
            if stages == ["computed"]:
                stages.append("checked")
                for path in self.protected:
                    with self.assertRaises(PermissionError):
                        files.native(path).open("r+b").close()
                if fail:
                    raise RuntimeError("injected interruption")
            return False

        with patch.object(self.db, "_camera_delivery", delivery):
            try:
                result = action(stop)
            finally:
                self.released()
        self.assertEqual(stages, ["computed", "checked"])
        return result

    def test_origin_held_only_during_each_delivery(self):
        self.start()
        self.at_delivery(self.fetch)
        self.at_delivery(self.block)
        self.assertIs(self.at_delivery(self.present), True)
        self.assertEqual(self.db.status()[0], 1)

    def test_exception_at_presentation_releases_both_files(self):
        self.start()
        self.fetch()
        self.block()
        with self.assertRaisesRegex(RuntimeError, "injected interruption"):
            self.at_delivery(self.present, fail=True)
        self.reject("DENIED", self.present)

    def test_same_length_edit_before_next_block(self):
        self.start()
        with patch("rl_camera_frame.BLOCK_BYTES", 49153):
            self.fetch()
            part = self.session.camera_block(self.ticket, self.frame, 0, running)
            self.assertIsNone(part.receipt)
            self.released()
            self.rewrite(self.source)
            self.reject("CONFLICT", self.session.camera_block, self.ticket, self.frame,
                        len(part.data), running)
        self.released()

    def test_same_length_edit_before_receipt(self):
        self.start()
        self.fetch()
        self.block()
        self.rewrite(self.source)
        self.reject("CONFLICT", self.present)
        self.reject("DENIED", self.present)
        self.released()

    def redirect(self, directory, expected):
        self.start()
        self.fetch()
        self.block()
        mapping, _ = read_json(self.mapping)
        other = directory / self.source.name
        with other.open("xb") as output:
            output.write(files.read(self.source, self.source.stat().st_size))
        mapping["source"] = str(other)
        files.native(self.mapping).write_bytes(encode(mapping))
        self.reject(expected, self.present)
        with other.open("r+b") as stream:
            self.assertTrue(stream.writable())
        self.released()

    def test_mapping_redirect_to_identical_bytes_is_not_same_file(self):
        sibling = self.base / "other"
        sibling.mkdir()
        self.redirect(sibling, "CONFLICT")

    def test_mapping_redirect_inside_archive_workspace_is_forbidden(self):
        self.redirect(self.work, "DENIED")

    def test_managed_frame_ignores_old_reference_but_checks_managed_copy(self):
        self.start(managed=True)
        self.fetch()
        self.rewrite(self.source)
        self.at_delivery(self.block)
        self.assertIs(self.at_delivery(self.present), True)
        self.fetch()
        self.block()
        self.rewrite(self.managed)
        self.reject("CONFLICT", self.present)
        self.released()

    def test_same_serial_avoids_digest_probe_and_decode(self):
        self.start()
        self.fetch()
        with patch.object(rl_ingest, "_digest", side_effect=AssertionError), \
                patch("rl_inspection.describe", side_effect=AssertionError), \
                patch.object(reader, "open_video", side_effect=AssertionError):
            self.block()
            self.assertIs(self.present(), True)

    def test_serial_only_changes_at_receipt(self):
        self.start()
        self.fetch()
        self.block()
        original = rl_ingest._read_usn
        with patch.object(rl_ingest, "_read_usn", lambda *args: original(*args) + 1):
            self.reject("CONFLICT", self.present)
        self.released()

    def test_serial_absent_only_at_first_read(self):
        self.start()
        with patch.object(rl_ingest, "_read_usn", side_effect=PermissionError):
            self.fetch()
        with patch.object(rl_ingest, "_digest", wraps=rl_ingest._digest) as digest:
            self.block()
            self.assertEqual(digest.call_count, 1)
            self.assertIs(self.present(), True)
            self.assertEqual(digest.call_count, 2)

    def test_serial_absent_only_at_receipt(self):
        self.start()
        self.fetch()
        self.block()
        with patch.object(rl_ingest, "_read_usn", side_effect=PermissionError), \
                patch.object(rl_ingest, "_digest", wraps=rl_ingest._digest) as digest:
            self.assertIs(self.present(), True)
            self.assertEqual(digest.call_count, 1)

    def test_cancel_during_full_digest_releases_both_files(self):
        self.start()
        self.fetch()
        self.block()
        size = self.source.stat().st_size
        with patch.object(rl_ingest, "_read_usn", side_effect=PermissionError), \
                patch.object(rl_ingest, "_BLOCK", size // 2), \
                patch.object(rl_ingest, "_read_exact", wraps=rl_ingest._read_exact) as reads:
            self.reject("DENIED", self.present, lambda: reads.called)
            self.assertEqual(reads.call_count, 1)
            self.assertEqual(reads.call_args.args[1], size // 2)
        self.released()
        self.reject("DENIED", self.present)
