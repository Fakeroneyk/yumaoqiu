"""TEST-109B3d d10a. Real core pipes, one disposable NTFS archive and a synthetic VFR clip."""
from base64 import b64encode
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
from threading import Timer
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/sample_pipe"))
import wire
from wire import BLOCK, Client, exact, rl_files, rl_media, snapshot
from bundle_check import unique, verify_bundle
from fixtures import probe
from media_cases import make_vfr
from roundtrip import key, sha
from test_m0 import sources

AREA = ROOT / ".local/147-wire"
# Independent oracle for make_vfr(tail=602). The main video starts 150 ms after audio.
CLIP = dict(stream=1, startTicks="0", stopTicks="600000", firstPts="9000", frames=3)
NEARBY = dict(CLIP, stopTicks="599999")
PTS = [(0, "9000"), (42000, "30000"), (1198798, "608399")]
FIRST = dict(court="good", feet="keep", far="keep", shake="adjust")
SECOND = dict(court="unknown", feet="adjust", far="keep", shake="keep")
ONE = dict(clip=CLIP, version=2, previous=0, restore=0, observed=True,
           answers=dict(court="good", feet="unknown", far="unknown", shake="adjust"),
           origins=dict(court=2, feet=0, far=0, shake=2), cameraVersion=None, courtVersion=None)
TWO = dict(ONE, version=3, previous=2, observed=False,
           answers=dict(court="unknown", feet="adjust", far="unknown", shake="adjust"),
           origins=dict(court=0, feet=3, far=0, shake=2))
RESTORED = dict(ONE, version=4, previous=3, restore=2, observed=False)


def manual(fp, sample, *, previous=0):
    return dict(fingerprint=fp, clip=CLIP, version=previous, sample=sample, restore=0,
                answers=SECOND if previous else FIRST, observed=not previous)


def status(client, revision, *, reader=False, archive=None):
    reply = client.call("archive.status", {})
    assert re.fullmatch("[0-9a-f]{32}", client.archive)
    exact(reply, dict(id=reply["id"], ok=True, rev=revision,
                      result=dict(archive=archive or client.archive, readOnly=reader,
                                  recordings=int(revision > 0))))
    return client.archive


def history(client, fp, rows, clip=CLIP):
    body = dict(fingerprint=fp, offset=0, clip=clip)
    result = client.exchange("quality.history", body)["result"]
    exact(result, dict(fingerprint=fp, offset=0, supported=True, total=len(rows), rows=rows))
    client.report["history"].append(dict(rev=client.rev, clip=clip, versions=[r["version"] for r in rows]))


def receipt(client, op, token, body, revision, version):
    # An original receipt may be older than the current archive and newer than the request.
    reply = client.call("quality." + op, body, tag=token, revision=revision)
    result = dict(state="absent", fingerprint=body["fingerprint"])
    if version is not None:
        result.update(state="saved", version=version, recordings=1)
    exact(reply, dict(id=token, ok=True, rev=version if version is not None else client.rev, result=result))
    client.report["receipts"].append(dict(action=op, requested=revision, actual=reply["rev"],
                                          state=result["state"]))


def publish(client, token, body, row):
    assert client.rev + 1 == row["version"]
    receipt(client, "lookup", token, body, client.rev, None)
    receipt(client, "save", token, body, client.rev, row["version"])
    client.rev = row["version"]
    client.report["versions"].append(row)


def close_sample(client):
    result = client.send("close")["result"]
    assert result["state"] in ("closing", "closed")
    exact(result, dict(state=result["state"], operation=client.operation))
    if result["state"] == "closing":
        exact(client.wait("closed"), dict(state="closed", operation=client.operation))


def observe(client, fp, ffprobe, base, case, *, media=True, first=True, bad_range=False):
    client.begin(fp)
    ready = client.wait()
    size = ready["size"]
    assert type(size) is int and 0 < size <= 64 * 1024**2
    exact(ready, dict(CLIP, state="ready", operation=client.operation, fingerprint=fp, size=size))
    row = dict(case=case, revision=client.rev, ready=CLIP, size=size, blocks=0, frames=[])
    client.report["samples"].append(row)
    if media:
        digest = sha256()
        with tempfile.TemporaryFile(dir=base) as stream:
            for offset in range(0, size, BLOCK):
                block = client.read(offset, min(BLOCK, size - offset))
                digest.update(block)
                assert stream.write(block) == len(block)
                row["blocks"] += 1
            stream.flush()
            decoded = probe(ffprobe, stream)
        video, audio = decoded["streams"]
        assert (video["index"], video["codec_name"], video["time_base"], video["duration_ts"],
                audio["codec_name"]) == (0, "h264", "1/120000", 1200000, "aac")
        exact([f["pts"] for f in decoded["frames"] if f["stream_index"] == 0],
              [ticks for ticks, _ in PTS])
        row["output"] = digest.hexdigest()
    for ticks, pts in (PTS if first else PTS[1:]):
        exact(client.send("frame", ticks=ticks)["result"],
              dict(state="frame", operation=client.operation, fingerprint=fp, stream=1, ticks=ticks, pts=pts))
        row["frames"].append(pts)
    if bad_range:
        client.failure(client.send("read", offset=size, count=1), ("INVALID", "invalid"))
    close_sample(client)
    row.update(closed=True, ms=round((time.monotonic() - client.started) * 1000))
    return client.operation


def invalid_handoffs(writer, reader, fp, ffprobe, base):
    body = manual(fp, key())
    query = dict(fingerprint=fp, offset=0, clip=None)
    writer.reject("quality.save", body)
    writer.reject("quality.history", query, archive=key())
    for action, bad in (("history", dict(query, offset=False)), ("history", dict(query, path="private")),
                        ("lookup", dict(body, observed=1)), ("save", dict(body, version=False)),
                        ("save", dict(body, clip=dict(CLIP, firstPts="09000"))),
                        ("save", dict(body, clip=dict(CLIP, frames=1))),
                        ("save", dict(body, answers=dict(FIRST, far="invalid")))):
        writer.reject("quality." + action, bad, "INVALID", malformed=True)

    writer.begin(fp)
    close_sample(writer)
    writer.reject("quality.save", manual(fp, writer.operation))
    for case, fields in (("no-media", dict(media=False)), ("later-frames-only", dict(first=False)),
                         ("bad-range", dict(bad_range=True))):
        sample = observe(writer, fp, ffprobe, base, case, **fields)
        writer.reject("quality.save", manual(fp, sample))
    sample = observe(writer, fp, ffprobe, base, "one-tick-mismatch")
    writer.reject("quality.save", dict(manual(fp, sample), clip=NEARBY))
    sample = observe(writer, fp, ffprobe, base, "superseded")
    writer.begin(fp)
    writer.reject("quality.save", manual(fp, sample), "BUSY")
    close_sample(writer)
    writer.reject("quality.save", manual(fp, sample))
    sample = observe(reader, fp, ffprobe, base, "read-only")
    reader.reject("quality.save", manual(fp, sample))
    writer.reject("quality.save", manual(fp, sample))
    writer.report["cases"].append("malformed-and-invalid-handoffs")


def missing_receipt(writer, reader, fp, token, body, work):
    last = work / "archive/receipts/000000000002.json"
    before = snapshot(work)
    removed = last.rename(work.parent / "saved-receipt.json")
    try:
        for action, payload in (("history", dict(fingerprint=fp, offset=0, clip=CLIP)), ("lookup", body)):
            reply = reader.exchange("quality." + action, payload, id=token if action == "lookup" else key())
            reader.failure(reply, ("UNAVAILABLE", "archive"))
            assert not last.exists()
        receipt(writer, "lookup", token, body, 1, 2)
        assert last.read_bytes() == removed.read_bytes() and snapshot(work) == before
        receipt(reader, "lookup", token, body, 1, 2)
        history(reader, fp, [ONE])
        writer.report["cases"].append("read-only-refusal-and-writer-repair")
    finally:
        if not last.exists():
            removed.rename(last)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def check_disk(work, archive, fp, events, report):
    root = work / "archive"
    names = [f"{rev:012}.json" for rev in range(5)]
    for folder in ("commits", "receipts"):
        assert sorted(p.name for p in (root / folder).iterdir()) == names
    parent = sha(root / "manifest.json")
    quality = root / "videos" / fp / "quality"
    expected = set()
    for rev, name in enumerate(names):
        commit = root / "commits" / name
        envelope = json.loads(commit.read_bytes(), object_pairs_hook=unique)
        state = envelope["state"]
        exact(envelope, dict(state=state, sha256=sha256(canonical(state)).hexdigest()))
        assert state["parent"] == parent and state["archive"] == archive
        exact([state["rev"], state["format"]], [rev, (1, 2, 4, 4, 4)[rev]])
        if rev >= 2:
            token, body = events[rev - 2]
            data = canonical(body)
            digest = sha256(data).hexdigest()
            request = canonical(dict(op="quality.save", archive=archive, body=body))
            exact(state, dict(archive=archive, parent=parent, rev=rev, format=4, operation=token,
                              request=sha256(request).hexdigest(), fingerprint=fp, quality=digest))
            obj = quality / (digest + ".json")
            assert obj.read_bytes() == data
            expected.add(obj)
        parent = sha(commit)
        path = root / "receipts" / name
        exact(json.loads(path.read_bytes(), object_pairs_hook=unique),
              dict(archive=archive, rev=rev, sha256=parent))
        report["disk"].append(dict(rev=rev, commit=parent, receipt=sha(path)))
    assert len(expected) == 3 and set(quality.iterdir()) == expected
    assert not list(root.rglob("source.*")) and not list(work.glob("clip-*.mp4"))
    for entry in root.rglob("*.json"):
        assert b"private" not in entry.read_bytes()
    report["cases"].append("commit-chain-receipts-and-objects")


def check(command, ffmpeg, ffprobe, base, report, deadline):
    work, private = base / "work", base / "private"
    work.mkdir()
    private.mkdir()
    source = make_vfr(ffmpeg, private, 602)
    fp = sha(source)
    report["source"] = fp

    @contextmanager
    def connection():
        # Share one budget across restarts. Leave time for process teardown and bundle recheck.
        if time.monotonic() >= deadline:
            raise TimeoutError("quality wire deadline")
        with Client(command, work, report) as client:
            timer = Timer(max(0, deadline - time.monotonic()), client.proc.kill)
            timer.start()
            try:
                yield client
            finally:
                timer.cancel()
                timer.join()

    a, b, c = key(), key(), key()
    with connection() as writer:
        archive = status(writer, 0)
        writer.add(source, "reference", "added")
        assert writer.rev == 1
        baseline = snapshot(work)
        with connection() as reader:
            status(reader, 1, reader=True, archive=archive)
            history(reader, fp, [], None)
            invalid_handoffs(writer, reader, fp, ffprobe, base)
            selection = writer.call("library.prepare", dict(path=b64encode(str(source).encode()).decode()))
            assert selection["ok"]
            writer.reject("quality.save", manual(fp, key()), "BUSY")
            exact(writer.call("library.cancel", dict(operation=selection["id"]))["result"], dict(state="cancelled"))
            assert snapshot(work) == baseline
            first = manual(fp, observe(writer, fp, ffprobe, base, "first"))
            history(writer, fp, [])
            publish(writer, a, first, ONE)
            saved = snapshot(work)
            receipt(writer, "save", a, first, 1, 2)
            writer.reject("quality.save", dict(first, version=2, answers=SECOND, observed=False))
            for op in ("quality.save", "quality.lookup"):
                writer.reject(op, dict(first, answers=dict(FIRST, court="adjust")), "CONFLICT", id=a, rev=1)
            reader.reject("quality.history", dict(fingerprint=fp, offset=0, clip=None), "STALE")
            receipt(reader, "lookup", a, first, 1, 2)
            status(reader, 2, reader=True, archive=archive)
            history(reader, fp, [ONE])
            history(reader, fp, [], NEARBY)
            assert snapshot(work) == saved
            report["cases"].append("first-replay-conflict-consumption-and-reader")
            missing_receipt(writer, reader, fp, a, first, work)

    with connection() as writer:
        status(writer, 2, archive=archive)
        receipt(writer, "lookup", a, first, 1, 2)
        history(writer, fp, [ONE])
        second = manual(fp, observe(writer, fp, ffprobe, base, "second"), previous=2)
        writer.reject("quality.save", dict(second, version=0), "STALE")
        publish(writer, b, second, TWO)
        history(writer, fp, [TWO, ONE])
        report["cases"].append("restart-inheritance-and-explicit-withdrawal")
        moved = source.rename(private / "offline.mp4")
        before = snapshot(work)
        writer.begin(fp)
        writer.wait(error=("MISSING", "missing"))
        close_sample(writer)
        history(writer, fp, [TWO, ONE], None)
        restore = dict(second, sample=None, version=3, restore=2, answers=ONE["answers"], observed=False)
        writer.reject("quality.save", restore, "STALE", rev=2)
        assert snapshot(work) == before
        publish(writer, c, restore, RESTORED)
        history(writer, fp, [RESTORED, TWO, ONE])
        report["cases"].append("offline-retention-stale-and-restore")
        final = snapshot(work)

    events = [(a, first), (b, second), (c, restore)]
    with connection() as reopened:
        status(reopened, 4, archive=archive)
        history(reopened, fp, [RESTORED, TWO, ONE], None)
        history(reopened, fp, [], NEARBY)
        receipt(reopened, "lookup", key(), restore, 1, None)
        for version, (token, body) in enumerate(events, 2):
            for action in ("lookup", "save"):
                receipt(reopened, action, token, body, version - 1, version)
        status(reopened, 4, archive=archive)
    assert final == snapshot(work) and not source.exists() and sha(moved) == fp
    assert len({s["output"] for s in report["samples"] if s["blocks"]}) == 1
    report["cases"].append("offline-restart-and-original-receipts")
    check_disk(work, archive, fp, events, report)


def inputs():
    return wire.inputs() | {"tests/sample_pipe/quality_wire.py": sha(Path(__file__))}


def run(base, report, deadline):
    if report["packaged"]:
        apps = ROOT / "out/app"
        build = (apps / "current").read_text(encoding="ascii").strip()
        assert re.fullmatch("[0-9a-f]{12}", build)
        package = apps / build
        bundle = verify_bundle(package)
        report.update(build=build, manifest=sha(package / "bundle.json"), compiler=bundle["compiler"],
                      python_dll=bundle["python_dll"], core=bundle["files"]["core/RallyCore.exe"])
        required = {k: v for k, v in report["inputs"].items() if k.startswith(("src/core/", "components/"))}
        assert sources() == bundle["sources"] and required.items() <= bundle["sources"].items()
        command = [package / "core/RallyCore.exe"]
        rl_media._BIN = package / "core/media"
    else:
        rl_media._BIN = Path(shutil.which("ffmpeg.exe")).resolve().parent
        command = [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error",
                   Path(wire.__file__).resolve(), "worker", rl_media._BIN]
    with rl_media._tool("ffmpeg.exe", lambda: False) as ffmpeg, rl_media._tool("ffprobe.exe", lambda: False) as ffprobe:
        check(command, ffmpeg, ffprobe, base, report, deadline)
    if report["packaged"]:
        verify_bundle(package, bundle)
        assert sources() == bundle["sources"] and sha(package / "bundle.json") == report["manifest"]
        assert (apps / "current").read_text(encoding="ascii").strip() == build
    assert inputs() == report["inputs"]


def main():
    if sys.argv[1:] not in ([], ["--packaged"]):
        raise SystemExit("optional --packaged")
    start = time.monotonic()
    rl_files.require_local(AREA)
    with ExitStack() as stack:
        for directory in (*reversed(AREA.parents), AREA):
            if directory == Path(AREA.anchor):
                continue
            if directory in (AREA.parent, AREA):
                directory.mkdir(exist_ok=True)
            stack.enter_context(rl_files.pin(directory))
        base = Path(tempfile.mkdtemp(dir=AREA, prefix="wire-"))
        stack.enter_context(rl_files.pin(base))
        print(base.relative_to(ROOT), flush=True)
        report = dict(inputs=inputs(), tools=rl_media._SHA, python=sys.version.split()[0],
                      interpreter=sha(Path(sys.executable)), synthetic=True, packaged=bool(sys.argv[1:]),
                      imports=[], samples=[], rejections={}, cases=[], history=[], versions=[],
                      receipts=[], disk=[], passed=False)
        try:
            run(base, report, start + 160)
            assert time.monotonic() - start < 200
            report["passed"] = True
        finally:
            report["seconds"] = round(time.monotonic() - start, 3)
            result = base / "result.json"
            with result.open("x", encoding="ascii", newline="\n") as out:
                out.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
            print(sha(result), flush=True)


if __name__ == "__main__":
    main()
