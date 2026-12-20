"""TEST-218A. Two reference recordings and a source-free archive copy for host tests."""
from contextlib import ExitStack, chdir, closing
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / name) for name in ("src/core", "components", "tests")]
from camera_archive import fixtures
from camera_history.test_journal import PLANE
import rl_files as files
import rl_media
from rl_archive import Archive
from rl_camera.intervals import Evidence, Level, Opinion, Risk, Span
from rl_camera_history import changes, legacy
from rl_library import LIMIT, digest, read_json, valid_hash, write_new


_LOCAL = ROOT / ".local"
_MEDIA = ROOT / "out/app/ddadca0cf491/core/media"
_A = (4, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16)
_B = (5, 7)
_EDGES = (0, 7, 10, 13, 20, 22, 25, 31, 34, 36, 41)
_SEEDED = {}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _pin(stack, folder):
    """Pin only local test directories. No traversal through directory links."""
    _require(folder.is_absolute() and folder.is_relative_to(_LOCAL) and folder != _LOCAL
             and ".." not in folder.parts, "test directory")
    files.require_local(folder)
    for part in (*reversed(folder.parents), folder):
        if part != Path(folder.anchor):
            stack.enter_context(files.pin(part))


def _running():
    return False


def _progress(*args):
    pass


def _populate(db, sources):
    rev, info = db.status()
    _require(rev == 0 and not info["readOnly"] and not info["recordings"], "fresh archive")
    archive = info["archive"]
    (_, a), (_, b) = sources
    for path, video in sources:
        op = uuid4().hex
        item = dict(fingerprint=video.fingerprint, name=path.name, source=str(path),
                    size=files.native(path).stat().st_size, mode="reference", staged=None)
        rev, result = db.library_commit(archive, rev, op, digest(op.encode()), item, _running)
        _require(result["fingerprint"] == video.fingerprint and not result["duplicate"], "import")
    clip = dict(stream=0, firstPts="9000", frames=41, startTicks="0", stopTicks="205000")
    body = dict(fingerprint=a.fingerprint, clip=clip, version=0, sample=uuid4().hex,
                answers=dict(court="good", feet="unknown", far="adjust", shake="good"),
                observed=True, restore=0)
    rev, check = db.quality_save(archive, rev, uuid4().hex, body)
    _require(rev == check["version"] == 3, "quality version")

    def append(n, video, change):
        nonlocal rev
        op, fp = uuid4().hex, video.fingerprint
        raw = db.camera_prepare(archive, rev, op, fp, change, _running, _progress)
        result = db.camera_save(archive, rev, op, fp, raw, _running, _progress)
        _require(result[0] == result[1]["version"] == n == rev+1, "global revision")
        _require(db.camera_find(archive, op, fp, raw) == result, "missing operation")
        rev = n

    def span(left, right):
        return Span.frames(a, left, right)

    whole = span(0, 41)
    params = digest(b"TEST-218A given camera evidence")
    append(4, a, changes.Scan("control", params, Level.NORMAL, Evidence(scans=(whole,))))
    alternate = Evidence(scans=(Span.frames(b, 0, 41),), opinions=tuple(
        Opinion(f"other-{i}", Span.frames(b, i, i+1), Level.NORMAL, b.key_at(i), "cut")
        for i in (7, 8)))
    append(5, b, changes.Scan("alternate", params, Level.NORMAL, alternate))
    append(6, a, changes.Adopt(4))
    append(7, b, changes.Adopt(5))
    append(8, a, changes.Confirm(whole))
    anchors = tuple(a.key_at(i) for i in (0, 7, 16, 32, 40))
    append(9, a, changes.Survey(whole, anchors, "left", "baseline-a", PLANE, params))
    court, = db.camera_history(archive, rev, a.fingerprint).courts
    scope, row_digest = legacy.resolve(a, archive, a.key_at(0), 3,
                                       lambda key, query: db.quality_history(key, rev, query))
    _require(scope == whole, "sample bounds")
    append(10, a, changes.Link(a.key_at(0), 3, row_digest, court))
    # The second scan deliberately contains three rows of each non-empty
    # subview. The original scan, manual change and undo must remain distinct.
    fine = Evidence(
        scans=(span(0, 14), span(12, 31), span(30, 41)),
        risks=(Risk(span(9, 12), "motion"), Risk(span(22, 25), "occlusion"),
               Risk(span(34, 36), "uncertain")),
        opinions=tuple(Opinion(f"boundary-{i}", span(i-1, i+3), Level.FINE, a.key_at(i), "cut")
                       for i in (7, 20, 31)))
    append(11, a, changes.Scan("refine", params, Level.FINE, fine))
    append(12, a, changes.Adopt(11))
    append(13, a, changes.Adjust(11, 0, span(10, 13)))
    append(14, a, changes.Edit(replace(fine.opinions[0], level=Level.MANUAL, cut=a.key_at(8))))
    append(15, a, changes.Undo(14))
    append(16, a, changes.Confirm(span(0, 7)))
    return archive, rev, a.fingerprint, b.fingerprint


def _verify(identity):
    archive, rev, first, other = identity
    with closing(Archive()) as db:
        _require(db.status() == (rev, dict(archive=archive, readOnly=False, recordings=2)), "reopen")
        a, b = (db.camera_history(archive, rev, fp) for fp in (first, other))
        for book, revisions, edges in ((a, _A, _EDGES), (b, _B, (0, 7, 8, 41))):
            _require(tuple(e.revision for e in book.events) == revisions
                     and book.head.revision == revisions[-1], "event order")
            _require([(p.start, p.stop) for p in book.sections] == list(zip(edges, edges[1:])),
                     "section bounds")
        _require(a.active_edits == (13,) and a.adopted == (4, 11) and b.adopted == (5,)
                 and not a.courts and not b.links and not a.sections[0].blocked, "review state")
        link, = a.links
        _require(link.version == 3 and link.court == a.events[3].detail.court, "historical association")
        row, = db.quality_history(archive, rev, dict(fingerprint=first, clip=None, offset=0))["rows"]
        _require(row["version"] == 3 and row["cameraVersion"] is row["courtVersion"] is None,
                 "unchanged d10 decision")


def _inventory(root, identity):
    """Only the freshly seeded chain can name objects. Never enumerate source mappings."""
    archive, rev, first, other = identity
    inventory = {}

    def record(path, expected=None):
        raw = files.read(root/path, LIMIT)
        actual = digest(raw)
        _require(expected is None or expected == actual, "unexpected object bytes")
        inventory[path] = actual

    record(Path("manifest.json"))
    record(Path("writer.lock"), digest(b"\x00"))
    for i in range(rev+1):
        name = f"{i:012}.json"
        commit = Path("commits")/name
        row, checksum = read_json(root/commit)
        record(commit, checksum)
        record(Path("receipts")/name)
        state = row["state"]
        _require(state["archive"] == archive and state["rev"] == i, "wrong commit")
        if not i:
            _require(state["format"] == 1, "unexpected initial state")
            continue
        fp = state["fingerprint"]
        _require(fp == (other if i in (2, *_B) else first), "cross-recording event")
        folder = Path("videos")/fp
        if i <= 2:
            _require(state["format"] == 2 and valid_hash(state["record"]), "import reference")
            metadata = folder/(state["record"]+".json")
            record(metadata, state["record"])
            item = read_json(root/metadata)[0]
            _require(item["mode"] == "reference" and item["file"] is None, "unexpected media")
        elif i == 3:
            _require(state["format"] == 4 and valid_hash(state["quality"]), "d10 reference")
            record(folder/"quality"/(state["quality"]+".json"), state["quality"])
        else:
            _require(state["format"] == 5 and valid_hash(state["event"]) and valid_hash(state["index"]),
                     "camera reference")
            record(folder/"camera"/(state["event"]+".json"), state["event"])
            record(folder/"camera"/(state["index"]+".axis"), state["index"])
    _require(len(inventory) == 54, "archive file count")
    return inventory


def seed(work: Path):
    """Populate an existing empty test directory. Return archive, revision and both fingerprints."""
    with ExitStack() as stack:
        _pin(stack, work)
        _require(not os.listdir(files.native(work)), "seed requires an empty directory")
        sources = fixtures.sources(stack)
        stack.enter_context(patch.object(rl_media, "_BIN", _MEDIA))
        with chdir(work):
            with closing(Archive(create_camera=True)) as db:
                identity = _populate(db, sources)
            _verify(identity)
        _SEEDED[work] = identity, _inventory(work/"archive", identity)
        return identity


def detached(work: Path, dest: Path):
    """Copy only pinned, allowlisted objects from this process's own fresh seed."""
    _require(work in _SEEDED and not dest.is_relative_to(work), "not a fresh seed or separate copy")
    identity, inventory = _SEEDED[work]
    with ExitStack() as stack:
        _pin(stack, work)
        _pin(stack, dest)
        _require(not os.listdir(files.native(dest)), "detached directory is not empty")
        source, target = work/"archive", dest/"archive"
        files.native(target).mkdir()
        for root in (source, target):
            stack.enter_context(files.pin(root))
        directories = {parent for path in inventory for parent in path.parents if parent.parts}
        for part in sorted(directories, key=lambda p: len(p.parts)):
            stack.enter_context(files.pin(source/part))
            files.native(target/part).mkdir()
            stack.enter_context(files.pin(target/part))
        for path, checksum in inventory.items():
            # The lease belongs to the new archive. Do not open a live writer's lock.
            raw = b"\x00" if path == Path("writer.lock") else files.read(source/path, LIMIT)
            _require(digest(raw) == checksum, "seed changed before copy")
            write_new(target/path, raw)
        with chdir(dest):
            _verify(identity)
        _require(os.listdir(files.native(dest)) == ["archive"]
                 and _inventory(target, identity) == inventory, "unexpected detached content")


if __name__ == "__main__":
    _require(Path.cwd() == ROOT and sys.flags.isolated and sys.dont_write_bytecode and len(sys.argv) == 1,
             "seed launcher")
    lab = _LOCAL/"218-seed"
    with ExitStack() as pins:
        pins.enter_context(files.pin(_LOCAL))
        lab.mkdir(exist_ok=True)
        _pin(pins, lab)
        batch = Path(tempfile.mkdtemp(dir=lab))
        pins.enter_context(files.pin(batch))
        print(batch.name, flush=True)
        work, dest = batch/"live", batch/"offline"
        work.mkdir()
        dest.mkdir()
        result = seed(work)
        detached(work, dest)
        print("OK", result[1], len(_A), len(_B), len(_SEEDED[work][1]))
