"""109B2 c01-c04. Local reference checks on new, invented files only."""
from contextlib import chdir, contextmanager
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import _winapi

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/core"))
import rl_files as files
import rl_ingest as ingest
from rl_library import LibraryError, digest, encode
from rl_sources import verified

ARCHIVE, OP, REQUEST = "a" * 32, "b" * 32, "c" * 64
CONTENT = b"109B2 artificial reference"
LINKS = "--links" in sys.argv
if LINKS:
    sys.argv.remove("--links")


class Sources(unittest.TestCase):
    def setUp(self):
        base = ROOT / ".local/109b2-files"
        base.mkdir(parents=True, exist_ok=True)
        self.assertFalse(any(p.is_junction() or p.is_symlink() for p in (base, base.parent)))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=base)))
        self.work = folder / "work"
        self.source = folder / "原地" / "外部 资料🏸.mp4"
        self.source.parent.mkdir()
        self.source.write_bytes(CONTENT)
        self.configure(CONTENT)
        self.enterContext(chdir(self.work))
        self.events = []

    def configure(self, data):
        fp = digest(data)
        self.row = dict(fingerprint=fp, size=len(data), name=self.source.name, mode="reference", file=None)
        self.record = dict(source=str(self.source), fingerprint=fp, request=REQUEST)
        self.mapping = self.work / "origins" / ARCHIVE / fp / (OP + ".json")
        files.native(self.mapping.parent).mkdir(parents=True, exist_ok=True)
        files.native(self.mapping).write_bytes(encode(self.record))

    def open(self, *, cancelled=lambda: False, progress=None, **changes):
        args = dict(work=self.work, archive=ARCHIVE, op=OP, request_hash=REQUEST,
                    row=self.row, cancelled=cancelled,
                    progress=progress or (lambda *step: self.events.append(step)))
        return verified(**dict(args, **changes))

    @contextmanager
    def rejected(self, code, hint):
        with self.assertRaises((ingest.IngestError, LibraryError)) as caught:
            yield
        self.assertEqual((caught.exception.code, caught.exception.hint), (code, hint))
        self.assertNotIn(str(self.work.parent), str(caught.exception))

    def refuse(self, code, hint, **changes):
        with self.rejected(code, hint), self.open(**changes):
            self.fail("yielded an unverified source")

    def test_mapping_and_source_held_across_snapshot(self):
        before = self.mapping.read_bytes()
        with self.open() as result:
            self.assertIsNone(result)
            for file in (self.mapping, self.source):
                with self.assertRaises(OSError):
                    with file.open("ab"):
                        self.fail("opened for writing")
                self.assertEqual(file.read_bytes(), before if file == self.mapping else CONTENT)
            for path in (self.mapping, self.mapping.parent, self.work / "origins", self.source, self.source.parent):
                with self.assertRaises(OSError):
                    path.rename(path.with_name("moved"))
        self.assertEqual(self.events, [("hash", len(CONTENT), len(CONTENT))])
        self.assertEqual(self.mapping.read_bytes(), before)
        self.assertEqual(self.source.read_bytes(), CONTENT)
        for file in (self.mapping, self.source):
            file.rename(file.with_name("moved"))

    def test_exact_committed_mapping_only(self):
        self.mapping.rename(self.mapping.with_name("d" * 32 + ".json"))
        self.refuse("MISSING", "origin")
        self.mapping.parent.rename(self.mapping.parent.with_name("old"))
        self.refuse("MISSING", "origin")
        self.assertFalse(self.mapping.parent.exists())
        self.assertFalse(self.events)

    def test_mapping_shape_canonical_bytes_and_binding(self):
        original = encode(self.record)
        for bad in (original + b" ", original[:-1], b"\xff", b"[" * 5000, b" " * (2 ** 20 + 1),
                    b'{"source":"bad",' + original[1:], encode(dict(self.record, version=1)),
                    encode(dict(self.record, request="f" * 64)), encode(dict(self.record, fingerprint="a" * 64)),
                    encode(dict(self.record, source=None)), encode(dict(self.record, source=str(self.source.with_name("x.mov"))))):
            self.mapping.write_bytes(bad)
            self.refuse("UNAVAILABLE", "origin")
            self.assertEqual(self.mapping.read_bytes(), bad)
        self.assertFalse(self.events)

    def test_reject_arguments_before_lookup(self):
        for change in (dict(archive="../a"), dict(op="A" * 32), dict(request_hash=None),
                       dict(work=self.work.parent), dict(row=dict(self.row, fingerprint="../")),
                       dict(row=dict(self.row, mode="managed", file="source.mp4")),
                       dict(row=dict(self.row, size=True)), dict(row=dict(self.row, other=1))):
            self.refuse("INVALID", "invalid", **change)

    def test_no_internal_or_network_lookup(self):
        for directory in (self.work, self.work.parent / "browser"):
            directory.mkdir(exist_ok=True)
            path = directory / self.source.name
            path.write_bytes(CONTENT)
            self.mapping.write_bytes(encode(dict(self.record, source=str(path))))
            self.refuse("DENIED", "denied")
        for path in ("\\\\server.invalid\\share\\" + self.source.name, "\\\\?\\" + str(self.source),
                     str(self.source) + ":stream.mp4", "..\\" + self.source.name):
            self.mapping.write_bytes(encode(dict(self.record, source=path)))
            with patch.object(ingest, "_parents", side_effect=AssertionError("unsafe lookup")):
                self.refuse("DENIED", "denied")
        self.assertFalse(self.events)

    def test_missing_or_changed_source(self):
        old = self.source.stat()
        self.source.rename(self.source.with_name("moved.mp4"))
        self.refuse("MISSING", "missing")
        for data in (b"", CONTENT + b"!"):
            self.source.write_bytes(data)
            self.refuse("CONFLICT", "changed")
        self.assertFalse(self.events)
        self.source.write_bytes(CONTENT[:10] + b"\x00" + CONTENT[11:])
        os.utime(self.source, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.refuse("CONFLICT", "changed")
        self.assertEqual(self.events[-1], ("hash", len(CONTENT), len(CONTENT)))

    def test_writers_and_release_on_exception(self):
        for path in (self.source, self.mapping):
            with path.open("ab"):
                self.refuse("BUSY", "busy")
        with self.rejected("STALE", "stale"), self.open():
            raise LibraryError("STALE", "stale")
        with self.mapping.open("ab"), self.source.open("ab"):
            pass

    def test_cancel_at_entry_during_hash_and_before_exit(self):
        data = b"x" * ingest._BLOCK + CONTENT
        self.source.write_bytes(data)
        self.configure(data)
        self.refuse("DENIED", "cancelled", cancelled=lambda: True)
        self.assertFalse(self.events)
        for count in (1, 2):
            self.events.clear()
            self.refuse("DENIED", "cancelled", cancelled=lambda: len(self.events) >= count)
            self.assertEqual(len(self.events), count)
        cancelled = False
        with self.rejected("DENIED", "cancelled"), self.open(cancelled=lambda: cancelled):
            cancelled = True
        self.events.clear()
        with self.open():
            pass
        self.assertEqual(self.events, [("hash", ingest._BLOCK, len(data)), ("hash", len(data), len(data))])

    def test_locked_identity_rechecked(self):
        snapshot = ingest._snapshot
        for changed in (self.source, self.mapping):
            def altered(path):
                identity = snapshot(path)
                return (identity[0] + 1, *identity[1:]) if path == changed else identity
            with self.rejected(*(("CONFLICT", "changed") if changed == self.source else ("UNAVAILABLE", "origin"))):
                with patch.object(ingest, "_snapshot", side_effect=snapshot) as fault:
                    with self.open():
                        fault.side_effect = altered

    def test_long_local_filename(self):
        self.source = self.source.parent / ("路" * 130) / ("长" * 125) / self.source.name
        # Remove only this test's files using the same long-path syntax as creation.
        for folder in (self.source.parent.parent, self.source.parent):
            files.native(folder).mkdir()
            self.addCleanup(files.native(folder).rmdir)
        owned = files.native(self.source)
        with owned.open("xb") as stream:
            self.addCleanup(owned.unlink)
            stream.write(CONTENT)
        self.configure(CONTENT)
        self.assertGreater(len(str(self.source)), 260)
        with self.open():
            pass

    @unittest.skipUnless(LINKS, "requires local NTFS links")
    def test_reject_file_links(self):
        for file in (self.mapping, self.source):
            target = self.work.parent / ("same-" + file.name)
            os.link(file, target)
            self.refuse("DENIED", "denied")
            target.unlink()
        self.assertFalse(self.events)

    @unittest.skipUnless(LINKS, "requires local NTFS junctions")
    def test_reject_parent_links(self):
        for folder in (self.source.parent, self.work / "origins"):
            actual = folder.rename(folder.with_name("other"))
            _winapi.CreateJunction(str(actual), str(folder))
            self.refuse("DENIED", "denied")
            folder.rmdir()
            actual.rename(folder)
        self.assertFalse(self.events)


if __name__ == "__main__":
    unittest.main(verbosity=2)
