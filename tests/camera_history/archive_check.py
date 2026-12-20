"""NTFS d10 compatibility and side-effect-free camera branch replay.

Use the fixed 025A synthetic fixture by reference. This is an integration
test, not a path for writing new object types into a user's archive.
"""
from contextlib import ExitStack, chdir, closing
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/"experiments/exp025b"), str(ROOT/"components"), str(ROOT/"src/core"),
                str(Path(__file__).resolve().parent)]

import source25 as s
from source25 import files, require, t
import challenge
from rl_archive import Archive
from rl_library import LibraryError
from rl_camera.intervals import Evidence, Opinion, Level, Span
from rl_camera_history import changes, legacy
from rl_camera_history.journal import Access, Journal
from test_journal import PLANE, PT


def token():
    return uuid4().hex


def snapshot(folder):
    return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file() and p.name != "writer.lock"}


def seed(video, source):
    with closing(Archive()) as writer:
        rev, info = writer.status()
        require(rev == 0 and not info["readOnly"], "fresh writer")
        archive = info["archive"]
        fp = video.fingerprint
        item = dict(fingerprint=fp, name=source.name, source=str(source),
                    size=source.stat().st_size, mode="reference", staged=None)
        writer.library_commit(archive, 0, token(), s.digest(b"reference"), item, lambda: False)
        first = video.key_at(0)
        clip = dict(stream=video.stream, firstPts=str(first.pts), frames=len(video),
                    startTicks="0", stopTicks="205000")
        require(video.duration*60000 == int(clip["stopTicks"]), "fixture duration")
        answers = dict(court="good", feet="unknown", far="adjust", shake="good")
        body = dict(fingerprint=fp, clip=clip, version=0, answers=answers,
                    observed=True, sample=token(), restore=0)
        op = token()
        result = writer.quality_save(archive, 1, op, body)
        second = dict(body, version=2, sample=token(), observed=False,
                      answers=dict(court="keep", feet="adjust", far="keep", shake="keep"))
        writer.quality_save(archive, 2, token(), second)
        restore = dict(body, version=3, restore=2, sample=None, observed=False)
        writer.quality_save(archive, 3, token(), restore)
        require(writer.status()[0] == 4 and writer.quality_find(archive, op, body) == result, "receipt")
        with closing(Archive()) as reader:
            require(reader.status()[1]["readOnly"], "concurrent reader")
            try:
                reader.quality_save(archive, 4, token(), dict(second, version=4, sample=token()))
            except LibraryError as error:
                require(error.code == "DENIED", "wrong denial")
            else:
                raise AssertionError("read-only write")
        return archive, op, body, result


def exercise(video, db, archive):
    def read(identity, query):
        return db.quality_history(identity, 4, query)

    whole = Span.frames(video, 0, len(video))
    first = video.key_at(0)
    book = Journal(video, archive, 0)

    def context():
        # Private candidate branch, never a new archive feature or format.
        return Access(archive, max(4, book.head.revision), book.head, video, 0, True)

    def append(action):
        raw = book.prepare(token(), action, context())
        head = book.commit(raw, context, read_page=read)
        require(book.find(raw) == head, "lookup")
        return head.revision

    params = s.digest(b"given-evidence")
    scan = changes.Scan("given", params, Level.NORMAL, Evidence(scans=(whole,)))
    append(changes.Adopt(append(scan)))
    append(changes.Confirm(whole))
    append(changes.Survey(whole, (first,), "practice", "baseline-a", PLANE, params))
    binding = book.view.courts[0].binding
    require(book.project(context(), binding, first, "foot", PT) == PT, "positive control")
    for rev in (2, 3, 4):
        sample, digest = legacy.resolve(video, archive, first, rev, read)
        require(sample == whole, "sample identity")
        append(changes.Link(first, rev, digest, binding.court))
    edit = append(changes.Edit(Opinion("correction", whole, Level.MANUAL, video.key_at(3), "cut")))
    append(changes.Confirm(Span.frames(video, 0, 3)))
    append(changes.Confirm(Span.frames(video, 3, len(video))))
    before = book.head
    try:
        append(changes.Link(first, 4, digest, None))
    except ValueError as error:
        require(str(error) == "single verified section", "wrong rejection")
    else:
        raise AssertionError("split quality decision")
    require(book.head == before and len(book.view.links) == 3, "partial association")
    append(changes.Undo(edit))
    require(book.project(context(), binding, first, "foot", PT) is None, "revived mapping")
    return book


def run(stack):
    pinned = s.inputs(stack)
    key = "cross-gop"
    media = pinned["media"][key]
    video = challenge.timeline(media)
    source = s.BATCH / s.rig.path(key)
    base = t.LAB/"212-integration"
    t.pin_dir(stack, t.LAB)
    base.mkdir(exist_ok=True)
    stack.enter_context(files.pin(base))
    work = Path(tempfile.mkdtemp(dir=base))
    require(work.parent == base, "workspace")
    stack.enter_context(files.pin(work))
    print(work.name, flush=True)
    with chdir(work):
        archive, op, body, result = seed(video, source)
        before = snapshot(work/"archive")
        with closing(Archive()) as db:
            require(db.status()[0] == 4, "reopen")
            book = exercise(video, db, archive)
        # Exercise actual byte round-trips outside the archive. These are test
        # records without an archive publication or missing-receipt protocol.
        paths = []
        for i, raw in enumerate(book.records()):
            path = work/f"event-{i}.json"
            with path.open("xb") as stream:
                stream.write(raw)
            paths.append((path, s.digest(raw)))
        with closing(Archive()) as db:
            require(db.status()[0] == 4 and db.quality_find(archive, op, body) == result, "reopen receipt")
            read = lambda identity, query: db.quality_history(identity, 4, query)
            content = tuple(t.read_fixed(stack, path, sha) for path, sha in paths)
            again = Journal.replay(video, archive, 0, content, book.head, read_page=read)
            require(again.records() == book.records() and again.view == book.view, "history")
            page = read(archive, dict(fingerprint=video.fingerprint, clip=None, offset=0))
            require([r["version"] for r in page["rows"]] == [4, 3, 2]
                    and all(r["cameraVersion"] is None and r["courtVersion"] is None for r in page["rows"])
                    and page["rows"][0]["origins"] == page["rows"][2]["origins"], "old rows")
        require(snapshot(work/"archive") == before, "d10 bytes changed")
    s.check_outputs(pinned)
    s.helpers(pinned["pin"])
    return dict(frames=len(video), quality=3, associations=len(again.view.links), events=len(paths),
                archive_objects=len(before), revision=4, reopened=True, old_mapping=False)


if __name__ == "__main__":
    require(Path.cwd() == ROOT and sys.flags.isolated and sys.dont_write_bytecode
            and len(sys.argv) == 1, "integration launcher")
    with ExitStack() as stack:
        result = run(stack)
    print(json.dumps(result, sort_keys=True))
