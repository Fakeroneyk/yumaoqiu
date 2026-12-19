"""109B3b. Exercise actual NTFS archive identities with a controllable renderer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from fractions import Fraction as F
import hashlib
import io
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("components", "src/core", "tests/relink")]
import test_relink as helpers
from rl_archive import Archive
from rl_library import LibraryError
from rl_media import IngestError
from rl_timeline.index import Timeline
from rl_sample import SampleSpan
import rl_capture


ERRORS = LibraryError, IngestError


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.h = h = helpers.Relink()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.source = self.output = None
        self.change = self.on_read = None
        self.cancelled = False
        self.payload = b"mp4-data" * 40000
        self.index = Timeline(h.fp, 0, F(1, 60000), [(0, True, 1), (30000, False, 600000)])
        self.enterContext(patch.object(rl_capture, "open_session", self.session))

    @contextmanager
    def session(self, source, fingerprint, cancel):
        self.source = source
        self.assertFalse(source.writable())
        self.assertEqual(source.read(), self.h.raw)
        self.assertEqual(fingerprint, self.h.fp)
        self.assertFalse(cancel())
        yield SimpleNamespace(sample=self.render)

    @contextmanager
    def render(self, position, scratch):
        self.assertEqual(scratch, self.h.work)
        span = SampleSpan(self.index, position)
        owner = self

        class Output(io.BytesIO):
            def read(self, n=-1):
                payload = super().read(n)
                if owner.on_read is not None:
                    owner.on_read()
                return payload

        with Output(self.payload) as stream:
            self.output = stream
            if self.change:
                self.change()
            clip = SimpleNamespace(stream=stream, duration=span.duration,
                                   fingerprint=hashlib.sha256(self.payload).hexdigest(),
                                   audio=SimpleNamespace(sample=span),
                                   mapping=SimpleNamespace(at=lambda t: self.index.seek(t)[1]))
            yield SimpleNamespace(clip=clip)

    def sample(self, db=None, rev=1, position=F(0), fp=None):
        h = self.h
        return rl_capture.open_sample(db or h.db, h.archive, rev, fp or h.fp, position, lambda: self.cancelled)

    def assert_released(self):
        self.assertTrue(self.source.closed and self.output.closed)
        with self.h.path.open("ab"):
            pass

    def test_ranges_lifetime_and_thread(self):
        h = self.h
        before = helpers.snapshot(h.work)
        with self.sample() as current:
            facts = current.info
            self.assertEqual((facts.start, facts.stop, facts.duration, facts.frames, facts.size),
                             (F(0), F(10), F(10), 2, len(self.payload)))
            for x, y in [(0, 0), (-1, 1), (False, 1), (0, True), (0, 2**18 + 1),
                         (len(self.payload), 1), (len(self.payload) - 1, 2), (2**63, 1), (0, F(1))]:
                with self.subTest(x=x, y=y), self.assertRaises(ERRORS):
                    current.read(x, y)
            self.assertEqual(current.read(0, 1), self.payload[:1])
            self.assertEqual(current.read(facts.size - 1, 1), self.payload[-1:])
            self.assertEqual(current.read(0, 2**18), self.payload[:2**18])
            with ThreadPoolExecutor(1) as pool, self.assertRaises(ERRORS):
                pool.submit(current.read, 0, 1).result(3)
            self.assertEqual(current.frame_at(F(10)), self.index.key_at(1))
            with self.assertRaises(OSError):
                h.path.rename(h.files / "changed.mp4")
        with self.assertRaises(ERRORS):
            current.read(0, 1)
        with self.assertRaises(ERRORS):
            _ = current.info
        self.assert_released()
        self.assertEqual(helpers.snapshot(h.work), before)

    def test_missing_receipt_and_stale_before_open(self):
        h = self.h
        with self.assertRaises(LibraryError) as stale, self.sample(rev=0):
            self.fail("stale")
        self.assertEqual(stale.exception.code, "STALE")
        receipt = h.work / "archive/receipts/000000000001.json"
        receipt.rename(h.files / "pending.json")
        before = helpers.snapshot(h.work)
        with self.assertRaises(LibraryError), self.sample():
            self.fail("repaired during sample")
        self.assertEqual(helpers.snapshot(h.work), before)
        self.assertIsNone(self.source)

    def test_writer_commit_before_publication(self):
        h = self.h
        with closing(Archive()) as reader:
            self.assertTrue(reader.status()[1]["readOnly"])
            self.change = lambda: h.add(h.files / "second.mp4", b"other")
            with self.assertRaises(LibraryError) as error, self.sample(reader):
                self.fail("unexpected handout")
            self.assertEqual(error.exception.code, "STALE")
            self.assert_released()
            self.change = None
            with self.sample(reader, 2) as new:
                self.assertEqual(new.read(0, 4), b"mp4-")

    def test_writer_commit_during_range(self):
        h = self.h
        with closing(Archive()) as reader:
            self.assertTrue(reader.status()[1]["readOnly"])
            with self.sample(reader) as active:
                self.on_read = lambda: h.add(h.files / "second.mp4", b"other")
                with self.assertRaises(LibraryError) as error:
                    active.read(0, 1)
                self.assertEqual(error.exception.code, "STALE")
                self.assert_released()
                with self.assertRaises(ERRORS):
                    active.read(0, 1)

    def test_change_during_final_replay(self):
        # Commit from the other window after the reader listed revisions but
        # before it has finished checking receipts and returning this block.
        h = self.h
        import rl_archive
        original = rl_archive._check_revision
        pending = False

        def arm():
            nonlocal pending
            pending = True

        def recheck(*args, **kwargs):
            nonlocal pending
            if pending:
                pending = False
                h.add(h.files / "second.mp4", b"other")
            return original(*args, **kwargs)

        with closing(Archive()) as reader:
            self.assertTrue(reader.status()[1]["readOnly"])
            with self.sample(reader) as old, patch.object(rl_archive, "_check_revision", recheck):
                self.on_read = arm
                with self.assertRaises(LibraryError) as error:
                    old.read(0, 1)
                self.assertEqual(error.exception.code, "STALE")
                self.assert_released()
            self.assertEqual(h.db.status()[0], 2)

    def test_history_pinned_until_last_check(self):
        h = self.h
        pending = False
        protected = []
        names = rl_capture._names

        def arm():
            nonlocal pending
            pending = True

        def attempt(path):
            nonlocal pending
            if pending:
                pending = False
                for kind in ("commits", "receipts"):
                    item = h.work / "archive" / kind / "000000000001.json"
                    try:
                        item.write_bytes(b"invalid")
                    except PermissionError:
                        protected.append(kind)
            return names(path)

        with closing(Archive()) as reader:
            self.assertTrue(reader.status()[1]["readOnly"])
            with self.sample(reader) as current, patch.object(rl_capture, "_names", attempt):
                self.on_read = arm
                self.assertEqual(current.read(0, 1), b"m")
                self.assertEqual(protected, ["commits", "receipts"])
            self.assertEqual(reader.status()[0], 1)

    def test_cancel_even_on_invalid_request(self):
        for request in (lambda clip: clip.read(0, 0), lambda clip: clip.frame_at(F(-1))):
            with self.subTest(request=request), self.sample() as old:
                self.cancelled = True
                try:
                    with self.assertRaises(ERRORS) as stopped:
                        request(old)
                    self.assertEqual(stopped.exception.hint, "cancelled")
                finally:
                    self.cancelled = False
                self.assert_released()
                with self.assertRaises(ERRORS):
                    old.read(0, 1)

    def test_info_is_a_snapshot(self):
        with self.sample() as clip:
            facts = clip.info
            object.__setattr__(facts, "duration", F(11))
            object.__setattr__(facts, "size", facts.size + 1)
            self.assertEqual(clip.info.duration, F(10))
            self.assertEqual(clip.info.size, len(self.payload))
            with self.assertRaises(LibraryError):
                clip.frame_at(F(11))
            self.assertEqual(clip.read(0, 1), b"m")

    def test_short_read_revokes(self):
        with self.sample() as old:
            self.output.truncate(2)
            with self.assertRaises(LibraryError) as failed:
                old.read(0, 3)
            self.assertEqual(failed.exception.code, "UNAVAILABLE")
            self.assert_released()
            with self.assertRaises(LibraryError):
                old.read(0, 1)

    def test_cancellation_and_new_sample(self):
        def cancel():
            self.cancelled = True

        self.on_read = cancel
        with self.sample() as old:
            with self.assertRaises(ERRORS) as error:
                old.read(0, 1)
            self.assertEqual(error.exception.hint, "cancelled")
            self.assert_released()
            self.cancelled = False
            self.on_read = None
            with self.assertRaises(ERRORS):
                old.read(0, 1)
        with self.sample() as new:
            self.assertEqual(new.read(0, 3), b"mp4")

    def test_directory_attributes_changed(self):
        parent = self.h.path.parent
        flags = parent.stat().st_file_attributes
        with self.sample() as current:
            try:
                self.assertTrue(helpers.set_flags(str(parent), flags | helpers.FILE_ATTRIBUTE_HIDDEN))
                with self.assertRaises(ERRORS):
                    current.read(0, 1)
                self.assert_released()
            finally:
                self.assertTrue(helpers.set_flags(str(parent), flags))

    def test_relink_without_fallback(self):
        h = self.h
        destination = h.path.rename(h.files / "other.mp4")
        with self.assertRaises(ERRORS), self.sample():
            self.fail("missing accepted")
        self.assertIsNone(self.source)
        self.assertEqual(h.finish(h.send("relink", h.pick(destination)))["rev"], 2)
        with self.sample(rev=2) as linked:
            self.assertEqual(linked.read(0, 4), b"mp4-")
        destination.rename(h.path)
        with self.assertRaises(ERRORS), self.sample(rev=2):
            self.fail("used superseded mapping")

    def test_managed_does_not_use_external(self):
        h = self.h
        h.add(h.path, h.raw, managed=True)
        with self.sample(rev=2) as managed:
            self.assertEqual(managed.read(0, 4), b"mp4-")
            with h.path.open("ab"):
                pass
        source = h.work / "archive/videos" / h.fp / "source.mp4"
        source.rename(h.files / "moved.mp4")
        with self.assertRaises(ERRORS), self.sample(rev=2):
            self.fail("external substituted")

    def test_consumer_error_propagates(self):
        marker = PermissionError("consumer")
        with self.assertRaises(PermissionError) as caught, self.sample():
            raise marker
        self.assertIs(marker, caught.exception)
        self.assert_released()


if __name__ == "__main__":
    unittest.main(verbosity=2)
