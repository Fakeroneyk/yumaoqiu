"""TEST-220. Reuse only a small detached read model after a fresh pinned replay."""
from contextlib import ExitStack, chdir, closing, contextmanager
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seed
from seed import Archive, ROOT, files
import rl_camera_archive as camera
import rl_camera_page
from rl_library import LibraryError


class PageReuse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pins = cls.enterClassContext(ExitStack())
        pins.enter_context(files.pin(ROOT))
        pins.enter_context(files.pin(ROOT/".local"))
        lab = ROOT/".local"/"220-reuse"
        lab.mkdir(exist_ok=True)
        pins.enter_context(files.pin(lab))
        cls.base = Path(tempfile.mkdtemp(dir=lab))
        pins.enter_context(files.pin(cls.base))
        print("reuse batch", cls.base.name, flush=True)
        cls.fixture = cls.base/"seed"
        cls.fixture.mkdir()
        cls.key, cls.rev, cls.fp, cls.other = seed.seed(cls.fixture)

    def setUp(self):
        work = self.base/self._testMethodName
        work.mkdir()
        self.enterContext(files.pin(work))
        seed.detached(self.fixture, work)
        self.enterContext(chdir(work))
        self.root = work/"archive"
        self.dir = self.root/"videos"/self.fp/"camera"
        self.axis, = self.dir.glob("*.axis")
        self.db = self.enterContext(closing(Archive()))
        self.assertEqual(self.db.status()[0], self.rev)
        self.restore = self.enterContext(patch.object(
            camera.detached, "read_history", wraps=camera.detached.read_history))

    def page(self, offset=0, *, fp=None, db=None, rev=None, archive=None, cancelled=lambda: False,
             view="events", event=None):
        query = dict(fingerprint=fp or self.fp, view=view, event=event, offset=offset, limit=2)
        return (db or self.db).camera_page(archive or self.key, rev or self.rev, query, cancelled)

    def rejects(self, code, **kwargs):
        with self.assertRaises(LibraryError) as caught:
            self.page(**kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_same_branch_rechecks_every_page_and_returns_fresh_rows(self):
        with patch.object(self.db, "_replay", wraps=self.db._replay) as replay, \
                patch.object(camera.axis, "read_object", wraps=camera.axis.read_object) as full:
            first = self.page()
            first["rows"][0]["revision"] = 999
            self.assertEqual([r["revision"] for r in self.page()["rows"]], [16, 15])
            self.assertEqual([r["revision"] for r in self.page(2)["rows"]], [14, 13])
            self.assertEqual(self.page(view="sections")["total"], 10)
            self.assertEqual(self.page(view="risks", event=11)["total"], 3)
            self.assertEqual(self.page(2, view="anchors", event=9)["total"], 5)
            self.assertEqual(replay.call_count, 6)
            self.assertEqual(self.restore.call_count, 1)
            self.assertEqual(full.call_count, 1)
        # The transactional lookup path must still perform an independent restore.
        self.assertEqual(self.db.camera_history(self.key, self.rev, self.fp).head.revision, 16)
        self.assertEqual(self.restore.call_count, 2)

    def test_no_shared_entry_between_sources_or_archive_instances(self):
        self.page()
        with closing(Archive()) as other:
            self.assertTrue(other.status()[1]["readOnly"])
            self.assertEqual(self.page(db=other)["total"], 11)
            self.assertEqual(self.page(2, db=other)["total"], 11)
        self.assertEqual(self.page(fp=self.other)["total"], 2)
        self.assertEqual(self.page()["total"], 11)
        self.assertEqual(self.restore.call_count, 4)

    def test_interleaved_global_revision_invalidates_even_unchanged_camera(self):
        with closing(Archive()) as reader:
            self.assertTrue(reader.status()[1]["readOnly"])
            self.page(db=reader)
            self.page(2, db=reader)
            self.db.library_annotate(self.key, self.rev, uuid4().hex, dict(
                fingerprint=self.other, version=0, labels=dict(session="new", opponent="", goal="")))
            self.rejects("STALE", db=reader)
            current = self.page(db=reader, rev=self.rev+1)
            self.assertEqual(current["summary"]["head"], self.rev)
            self.assertEqual(self.restore.call_count, 2)

    def test_invalid_archive_cancellation_and_late_cancellation_discard_entry(self):
        self.page()
        self.rejects("DENIED", archive=uuid4().hex)
        self.page()
        self.rejects("DENIED", cancelled=lambda: True)
        self.page()
        stop = False
        original = rl_camera_page.page

        def interrupt(*args):
            nonlocal stop
            data = original(*args)
            stop = True
            return data

        with patch.object(rl_camera_page, "page", interrupt):
            self.rejects("DENIED", cancelled=lambda: stop)
        self.page()
        self.assertEqual(self.restore.call_count, 4)

    def test_inflight_replacement_cannot_deliver_old_page(self):
        self.page()
        replacement = []

        def nested():
            if not replacement:
                replacement.append(self.page(fp=self.other))
            return False

        self.rejects("DENIED", cancelled=nested)
        self.assertEqual(replacement[0]["fingerprint"], self.other)

    def test_close_during_projection_drops_all_retained_state(self):
        self.page()
        original = rl_camera_page.page

        def close(*args):
            data = original(*args)
            self.db.close()
            return data

        with patch.object(rl_camera_page, "page", close):
            self.rejects("UNAVAILABLE")
        self.assertIsNone(self.db._page_cache)

    def test_same_size_axis_damage_is_detected_while_warm(self):
        self.page()
        self.page(2)
        with files._file(self.axis, writable=True) as stream:
            byte = stream.read(1)
            stream.seek(0)
            stream.write(bytes([byte[0] ^ 1]))
        self.rejects("UNAVAILABLE")
        self.assertIsNone(self.db._page_cache)
        self.assertEqual(self.restore.call_count, 1)

    def test_warm_axis_checked_in_chunks_and_cancellable_between_reads(self):
        self.page()
        original = files._file
        chunks = []
        handles = []

        @contextmanager
        def observe(path, **kwargs):
            with original(path, **kwargs) as stream:
                if path != self.axis:
                    yield stream
                    return
                handles.append(stream)
                probe = Mock(wraps=stream)

                def read(n):
                    chunks.append(n)
                    return stream.read(n)

                probe.read.side_effect = read
                yield probe

        with patch.object(camera, "_PAGE_CHUNK", 97), patch.object(files, "_file", observe):
            self.page(2)
            count, remainder = divmod(files.native(self.axis).stat().st_size, 97)
            self.assertEqual(chunks, [97]*count + ([remainder] if remainder else []) + [1])
            chunks.clear()
            self.rejects("DENIED", cancelled=lambda: bool(chunks))
            self.assertEqual(chunks, [97])
            self.assertIsNone(self.db._page_cache)
        self.assertEqual(len(handles), 2)
        self.assertTrue(all(handle.closed for handle in handles))
        self.page()
        self.assertEqual(self.restore.call_count, 2)

    def test_missing_axis_after_first_page(self):
        self.page()
        files.native(self.axis).rename(self.root.parent/"retained.axis")
        self.rejects("UNAVAILABLE")
        self.assertIsNone(self.db._page_cache)

    def test_role_invalidated_before_return(self):
        self.page()
        original = rl_camera_page.page

        def lost(*args):
            result = original(*args)
            self.db._writer = False
            return result

        with patch.object(self.db, "_writer", True), patch.object(rl_camera_page, "page", lost):
            self.rejects("DENIED")
        self.assertIsNone(self.db._page_cache)
        self.page()
        self.assertEqual(self.restore.call_count, 2)

    def test_same_size_event_damage_is_detected_while_warm(self):
        self.page()
        event = next(self.dir.glob("*.json"))
        with files._file(event, writable=True) as stream:
            stream.write(b"!")
        self.rejects("UNAVAILABLE")
        self.assertIsNone(self.db._page_cache)

    def test_missing_receipt_never_repaired_by_a_page(self):
        self.page()
        path = self.root/"receipts"/f"{self.rev:012}.json"
        path.rename(self.root.parent/"retained-receipt.json")
        self.rejects("UNAVAILABLE")
        self.assertFalse(path.exists())
        self.assertIsNone(self.db._page_cache)

    def test_oversize_history_is_returned_but_not_retained(self):
        with patch.object(camera, "_PAGE_BYTES", 1):
            self.assertEqual(self.page()["total"], 11)
            self.assertIsNone(self.db._page_cache)
            self.assertEqual(self.page(2)["total"], 11)
            self.assertEqual(self.restore.call_count, 2)
        model = self.db.camera_history(self.key, self.rev, self.fp)
        self.assertTrue(camera._small_history(model))
        self.assertFalse(camera._small_history(replace(model, events=model.events*1000)))
        for forbidden in (self.axis, b"payload", files, object(), {}, seed.PLANE):
            self.assertFalse(camera._small_history(replace(model, camera=forbidden)))
