"""Run a cold read-only process on a temporary archive copied without its source mapping."""
from contextlib import ExitStack, chdir, closing
from dataclasses import asdict
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
LAB = ROOT / ".local"
BASE = LAB / "214-detached"
sys.path[:0] = [str(ROOT / "components"), str(ROOT / "src/core")]

import rl_files as files
from rl_archive import Archive
from rl_camera_history.changes import require
from rl_camera_history.journal import Head
from rl_camera_store import axis, detached
from rl_library import LibraryError, LIMIT, digest, encode, write_new


def inventory(work, fp):
    """Read exactly the known synthetic d10 layout once both database handles are closed."""
    objects = {}
    with ExitStack() as pins:
        for folder, number, names in (("", 5, {"manifest.json", "writer.lock", "videos", "commits", "receipts"}),
                                      ("commits", 5, {f"{i:012}.json" for i in range(5)}),
                                      ("receipts", 5, {f"{i:012}.json" for i in range(5)}),
                                      ("videos", 1, {fp}),
                                      (f"videos/{fp}", 2, None), (f"videos/{fp}/quality", 3, None)):
            root = work/"archive"/folder
            pins.enter_context(files.pin(root))
            observed = {p.name for p in root.iterdir()}
            require(len(observed) == number and (names is None or names == observed), "archive layout")
            for name in observed:
                if name in ("commits", "receipts", "videos", "quality", fp):
                    continue
                if names is None:
                    require(re.fullmatch("[a-f0-9]{64}\\.json", name), "object name")
                objects[(Path(folder)/name).as_posix()] = files.read(root/name, LIMIT)
    require(len(objects) == 16 and objects["writer.lock"] == b"\x00", "archive object count")
    return objects


def verify(db, scope):
    return db.library_verify(scope.archive, 4, scope.fingerprint, lambda: False, lambda *_: None)


def disconnected(db, work, stamp):
    scope = axis.Scope(**stamp["scope"])
    ref = axis.Reference(**stamp["ref"])
    tip = Head(**stamp["head"])
    rev, status = db.status()
    require(rev == 4 and status == dict(archive=scope.archive, readOnly=True, recordings=1)
            and not (work/"origins").exists(), "detached reader")
    try:
        verify(db, scope)
    except LibraryError as exc:
        require((exc.code, exc.hint) == ("MISSING", "origin"), "unexpected source status")
    else:
        raise AssertionError("source was accessible")
    body = axis.read_object(ref, lambda size: files.read(work/"index.bin", size))
    records = tuple(files.read(work/f"event-{i}.json", LIMIT) for i in range(11))

    def read(identity, query):
        return db.quality_history(identity, rev, query)

    old = read(scope.archive, dict(fingerprint=scope.fingerprint, offset=0, clip=None))
    require(digest(encode(old)) == stamp["page"] and [r["version"] for r in old["rows"]] == [4, 3, 2]
            and all(r["cameraVersion"] is None and r["courtVersion"] is None for r in old["rows"]),
            "old quality history")
    h = detached.read_history(scope, ref, body, records, tip, read_page=read)
    require(h.frames == 41 and h.first_pts == 9000 and h.end_pts == 214000
            and [row.version for row in h.links] == [2, 3, 4]
            and [row.row_digest for row in h.links] == stamp["links"]
            and [e.kind for e in h.events] == ["scan", "adopt", "confirm", "survey", "link", "link",
                                              "link", "edit", "confirm", "confirm", "undo"]
            and not h.courts and not h.active_edits and not hasattr(h, "project"), "offline review")
    require(h.events[-1].detail.edit == h.events[7].revision and h.events[7].detail.opinion.cut.pts
            == stamp["cut"], "original manual cut")

    def changed(identity, query):
        result = read(identity, query)
        result["rows"][0]["answers"]["court"] = "adjust"
        return result

    try:
        detached.read_history(scope, ref, body, records, tip, read_page=changed)
    except ValueError:
        pass
    else:
        raise AssertionError("changed old review accepted")
    return dict(source="MISSING", read_only=True, events=len(h.events), links=len(h.links),
                frames=h.frames, active_courts=len(h.courts), changed_rejected=True,
                first_pts=h.first_pts, end_pts=h.end_pts, cut_pts=stamp["cut"], index_bytes=ref.size)


def root_pins(stack):
    files.require_local(ROOT)
    for folder in (ROOT, LAB, BASE):
        stack.enter_context(files.pin(folder))


def child(stack, name, expected):
    require(re.fullmatch(r"tmp[a-z0-9_]{8}", name) and re.fullmatch("[0-9a-f]{64}", expected), "batch")
    root_pins(stack)
    folder = BASE/name
    work = folder/"detached"
    for path in (folder, work, work/"archive"):
        stack.enter_context(files.pin(path))
    raw = files.read(work/"snapshot.json", LIMIT)
    require(digest(raw) == expected, "external test receipt")
    with chdir(work), closing(Archive()) as db:
        return disconnected(db, work, json.loads(raw))


def prepare(stack, live, work):
    # Only the online parent imports the fixed experiment and consults its source.
    sys.path.insert(0, str(ROOT/"tests/camera_history"))
    import archive_check as fixture

    s = fixture.s
    pinned = s.inputs(stack)
    key = "cross-gop"
    video = fixture.challenge.timeline(pinned["media"][key])
    source = s.BATCH / s.rig.path(key)
    with chdir(live):
        archive, _, _, _ = fixture.seed(video, source)
        scope, ref, body = axis.pack(video, archive, 0)
        with closing(Archive()) as db:
            require(verify(db, scope) == dict(fingerprint=video.fingerprint, mode="reference",
                                              recordings=1), "live reference")
            book = fixture.exercise(video, db, archive)
            old = db.quality_history(archive, 4, dict(fingerprint=video.fingerprint, offset=0, clip=None))
        records = book.records()
        stamp = dict(scope=asdict(scope), ref=asdict(ref), head=asdict(book.head),
                     links=[item.row_digest for item in book.view.links], page=digest(encode(old)),
                     cut=video.key_at(3).pts)
    s.check_outputs(pinned)
    s.helpers(pinned["pin"])
    original = inventory(live, scope.fingerprint)
    for name in ("archive", "archive/commits", "archive/receipts", "archive/videos",
                 "archive/videos/"+scope.fingerprint, "archive/videos/"+scope.fingerprint+"/quality"):
        folder = work/name
        folder.mkdir()
        stack.enter_context(files.pin(folder))
    for name, data in original.items():
        write_new(work/"archive"/name, data)
    write_new(work/"index.bin", body)
    require(len(records) == 11, "event count")
    for i, raw in enumerate(records):
        write_new(work/f"event-{i}.json", raw)
    write_new(work/"snapshot.json", encode(stamp))
    return scope.fingerprint, digest(encode(stamp)), original


def run(stack):
    for folder in (ROOT, LAB):
        stack.enter_context(files.pin(folder))
    BASE.mkdir(exist_ok=True)
    root_pins(stack)
    batch = Path(tempfile.mkdtemp(dir=BASE))
    stack.enter_context(files.pin(batch))
    print(batch.name, flush=True)
    live, work = batch/"live", batch/"detached"
    for folder in (live, work):
        folder.mkdir()
        stack.enter_context(files.pin(folder))
    fp, expected, original = prepare(stack, live, work)
    require(inventory(work, fp) == original, "detached copy")
    with chdir(work), closing(Archive()) as writer:
        rev, info = writer.status()
        require(rev == 4 and not info["readOnly"], "parent writer")
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(Path(__file__)),
                                 "--read", batch.name, expected], stdout=subprocess.PIPE, check=True,
                                timeout=90, cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
        report = json.loads(result.stdout)
    require(inventory(work, fp) == original == inventory(live, fp), "archive changed")
    report.update(online_verified=True, unchanged_objects=len(original), cold_process=True)
    write_new(batch/"result.json", encode(report))
    return report


if __name__ == "__main__":
    require(Path.cwd() == ROOT and sys.flags.isolated and sys.dont_write_bytecode, "test launcher")
    with ExitStack() as stack:
        if len(sys.argv) == 1:
            result = run(stack)
        else:
            require(len(sys.argv) == 4 and sys.argv[1] == "--read", "test mode")
            result = child(stack, *sys.argv[2:])
    print(encode(result).decode())
