"""TEST-214. Exercise only existing NTFS archive operations in fresh synthetic fixtures."""
from contextlib import ExitStack, chdir, closing
from fractions import Fraction
from hashlib import sha256
import os
from pathlib import Path
import stat
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src/core"), str(ROOT / "components")]
import rl_files as files
from rl_archive import Archive, _receipt
from rl_camera.intervals import Span
from rl_camera_history import legacy
from rl_library import LibraryError, annotation_hash, encode, read_json, write_new
from rl_timeline.index import Timeline


FEATURES = (("plain", None), ("labels", ["recordingLabels"]),
            ("quality", ["recordingLabels", "recordingQuality"]))
EMPTY = dict(session="", opponent="", goal="")
LABELS = dict(session="合成场次", opponent="双人", goal="步法")
ANSWERS = dict(court="good", feet="unknown", far="adjust", shake="good")
CLIP = dict(stream=0, startTicks="0", stopTicks="600000", firstPts="-77", frames=5)
PAYLOAD = b"TEST-214 synthetic archive bytes only. No encoded media."
FP = sha256(PAYLOAD).hexdigest()
VIDEO = Timeline(FP, 0, Fraction(1, 60000), [
    (-77, True, None), (-76, False, None), (20003, False, None), (101002, True, None),
    (500000, False, None), (600400, True, 5000)])


def require(ok, description):
    if not ok:
        raise AssertionError(description)


def failure(code, fn, *args):
    """Reject a silent no-op as well as a generic failure with the wrong reason."""
    try:
        fn(*args)
    except LibraryError as error:
        require((error.code, error.hint) == (code, code.lower()), f"unexpected {error.code}/{error.hint}")
        return error.code
    raise AssertionError(f"missing {code}")


def snapshot(work):
    """After closing all leases, include writer.lock, managed bytes and local origins."""
    result = {}

    def visit(directory):
        for name in sorted(os.listdir(files.native(directory))):
            path = directory / name
            info = files.native(path).lstat()
            require(not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT, "unexpected link")
            if stat.S_ISDIR(info.st_mode):
                with files.pin(path):
                    visit(path)
            else:
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unexpected object")
                raw = files.read(path, 1048576)
                result[path.relative_to(work).as_posix()] = sha256(raw).hexdigest()

    visit(work)
    return result


def initialize(work, features):
    # Match tests/catalog/test_quality_archive.py: only emulate older releases
    # while creating the empty fixture. No content exists until after this step.
    with closing(Archive()) as db:
        rev, info = db.status()
        require(rev == 0 and info["recordings"] == 0 and not info["readOnly"], "fresh archive")
    archive = info["archive"]
    root = work / "archive"
    manifest = root / "manifest.json"
    require(read_json(manifest)[0] == dict(archive=archive, format=1, features=FEATURES[-1][1]),
            "unexpected current capabilities")
    if features != FEATURES[-1][1]:
        meta = dict(archive=archive, format=1)
        if features is not None:
            meta["features"] = features
        first = "000000000000.json"
        commit = root / "commits" / first
        state = read_json(commit)[0]["state"]
        payload = encode(meta)
        state["parent"] = sha256(payload).hexdigest()
        raw = encode(dict(state=state, sha256=sha256(encode(state)).hexdigest()))
        manifest.write_bytes(payload)
        commit.write_bytes(raw)
        (root / "receipts" / first).write_bytes(_receipt(archive, 0, sha256(raw).hexdigest()))
    return archive


def token():
    return uuid4().hex


def changes():
    first = dict(fingerprint=FP, clip=CLIP, version=0, sample=token(), restore=0,
                 answers=ANSWERS, observed=True)
    second = dict(first, version=3, sample=token(), observed=False,
                  answers=dict(court="keep", feet="adjust", far="keep", shake="keep"))
    restore = dict(first, version=4, restore=3, sample=None, observed=False)
    return first, second, restore


def expected_rows():
    row = dict(clip=CLIP, version=3, previous=0, restore=0, answers=ANSWERS, observed=True,
               origins=dict(court=3, feet=0, far=3, shake=3), cameraVersion=None, courtVersion=None)
    return [dict(row, version=5, previous=4, restore=3, observed=False),
            dict(row, version=4, previous=3, answers=dict(ANSWERS, feet="adjust"),
                 origins=dict(row["origins"], feet=4), observed=False), row]


def status(db, archive, rev, reader=False):
    require(db.status() == (rev, dict(archive=archive, recordings=int(rev > 0), readOnly=reader)),
            "archive identity, revision or access changed")


def run_case(work, source, features, mode):
    archive = initialize(work, features)
    labelled = features is not None
    reviewed = features == FEATURES[-1][1]
    rev = 0
    evidence = {"initial": snapshot(work)}
    require(len(evidence["initial"]) == 4, "unexpected initial objects")
    rejected = {}
    op, request = token(), sha256(b"synthetic import").hexdigest()
    annotation = dict(fingerprint=FP, version=0, labels=LABELS)
    tag_op = token()
    bodies = changes()
    ops = [token() for _ in bodies]
    record = dict(fingerprint=FP, name=source.name, mode=mode, size=len(PAYLOAD))
    item = dict(record, source=str(source), staged=None)
    if mode == "managed":
        folder = work / "staging" / FP
        folder.mkdir(parents=True)
        write_new(folder / "source.part", PAYLOAD)
        item["staged"] = str(folder / "source.part")

    def commit(label, supported, call, *args):
        nonlocal rev
        before = next(reversed(evidence.values()))
        with closing(Archive()) as db:
            status(db, archive, rev)
            if supported:
                result = call(db, archive, rev, *args)
                rev += 1
                require(result[0] == rev, "commit revision")
            else:
                rejected[label] = failure("DENIED", call, db, archive, rev, *args)
                result = None
            status(db, archive, rev)
        now = snapshot(work)
        require(before.items() <= now.items(), "previous object removed or changed")
        growth = 4 + int(mode == "managed") if label == "import" else 3
        require(len(now) == len(before) + (growth if supported else 0), "unexpected object delta")
        evidence[label] = now
        return result

    imported = commit("import", True, Archive.library_commit, op, request, item, lambda: False)
    require(imported == (1, dict(fingerprint=FP, mode=mode, duplicate=False, recordings=1)), "import")
    tagged = commit("label", labelled, Archive.library_annotate, tag_op, annotation)
    if labelled:
        require(tagged == (2, dict(fingerprint=FP, version=2, recordings=1)), "annotation")
    saved = []
    for i, body in enumerate(bodies):
        if i and not reviewed:
            break
        saved.append(commit(f"review{i}", reviewed, Archive.quality_save, ops[i], body))
        if reviewed:
            require(saved[-1] == (3+i, dict(state="saved", version=3+i, fingerprint=FP, recordings=1)),
                    "quality save")
    frozen = next(reversed(evidence.values()))
    require(frozen.get(f"archive/videos/{FP}/source.mp4") == (FP if mode == "managed" else None),
            "managed object")
    rows = expected_rows() if reviewed else []

    def query(db, reader):
        status(db, archive, rev, reader)
        require(db.library_rows(archive, rev, 0, 20) == [record], "recording row")
        search = db.library_search(archive, rev, 0, EMPTY)
        expected = dict(record, labels=LABELS if labelled else EMPTY, version=2 if labelled else 0,
                        prior=EMPTY if labelled else None)
        require(search == dict(recordings=1, matched=1, offset=0, rows=[expected]), "label history")
        require(db.library_find(archive, op, request) == imported, "import receipt")
        require(db.library_find(archive, tag_op, annotation_hash(archive, annotation)) == tagged,
                "label receipt")
        for i, result in enumerate(saved):
            require(db.quality_find(archive, ops[i], bodies[i]) == result, "quality receipt")
        page = dict(fingerprint=FP, supported=reviewed, total=len(rows), offset=0, rows=rows)

        def read(identity, body):
            return db.quality_history(identity, rev, body)

        for clip in (CLIP, None):
            require(read(archive, dict(fingerprint=FP, clip=clip, offset=0)) == page, "quality page")
        for row in rows:
            linked = legacy.resolve(VIDEO, archive, VIDEO.key_at(0), row["version"], read)
            require(linked == (Span.frames(VIDEO, 0, 5), sha256(encode(row)).hexdigest()), "legacy row")

    with closing(Archive()) as reader:
        with closing(Archive()) as writer:
            query(writer, False)
            query(reader, True)
            rejected["stale"] = failure("STALE", reader.library_rows, archive, rev-1, 0, 20)
            rejected["reuse"] = failure("CONFLICT", writer.library_find, archive, op, FP)
            rejected["reader_label"] = failure(
                "DENIED", reader.library_annotate, archive, rev, token(),
                dict(annotation, version=2 if labelled else 0, labels=dict(LABELS, goal="接发")))
            update = dict(bodies[1], version=5 if reviewed else 0, sample=token())
            rejected["reader_review"] = failure("DENIED", reader.quality_save, archive, rev, token(), update)
        # Closing the original writer cannot promote an already-open reader.
        status(reader, archive, rev, True)
        rejected["released"] = failure("DENIED", reader.quality_save, archive, rev, token(), update)
        with closing(Archive()) as successor:
            status(successor, archive, rev)
            status(reader, archive, rev, True)
    evidence["dual"] = snapshot(work)
    require(evidence["dual"] == frozen, "dual-open mutation")
    with closing(Archive()) as reopened:
        query(reopened, False)
    evidence["reopen"] = snapshot(work)
    require(evidence["reopen"] == frozen, "reopen mutation")
    require(files.read(source, len(PAYLOAD)) == PAYLOAD, "fixture changed")
    return dict(revision=rev, files=len(frozen), label_version=2 if labelled else 0,
                quality_versions=[r["version"] for r in rows], errors=rejected,
                dual_open=True, lease_handoff=True, unchanged=True), evidence


def run(stack):
    lab = ROOT / ".local"
    files.require_local(ROOT)
    stack.enter_context(files.pin(ROOT))
    for directory in (lab, lab / "214-legacy"):
        directory.mkdir(exist_ok=True)
        stack.enter_context(files.pin(directory))
    batch = Path(tempfile.mkdtemp(dir=lab / "214-legacy"))
    stack.enter_context(files.pin(batch))
    print(batch.name, flush=True)
    source = batch / "synthetic.mp4"
    write_new(source, PAYLOAD)
    results, inventory = {}, {}
    for capability, features in FEATURES:
        for mode in ("reference", "managed"):
            key = f"{capability}-{mode}"
            work = batch / key
            work.mkdir()
            with files.pin(work), chdir(work):
                results[key], inventory[key] = run_case(work, source, features, mode)
    write_new(batch / "inventory.json", encode(inventory))
    report = encode(dict(protocol="test214-legacy-v1", cases=results))
    write_new(batch / "result.json", report)
    return sha256(report).hexdigest()


if __name__ == "__main__":
    require(Path.cwd() == ROOT and sys.flags.isolated and sys.dont_write_bytecode
            and len(sys.argv) == 1, "legacy launcher")
    with ExitStack() as pins:
        checksum = run(pins)
    print("OK", checksum)
