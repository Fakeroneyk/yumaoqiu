"""109B3d d10b2. Restart the packaged desktop host and core on isolated synthetic inputs."""
from base64 import b64decode
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Timer
import time

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[2]
sys.path[:0] = [str(SCRIPT.parent), str(ROOT / "tests/sample_pipe")]
import wire
from wire import Client, _encode, exact, key, rl_files, rl_media, sha, snapshot, sources, verify_bundle
from roundtrip import decode_reply
from history_window import legacy
from quality_recovery import (canonical, check_change, check_status_reply, check_transfer,
                              digest, evidence, exchange_log)

AREA = ROOT / ".local/157-pipe"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
TEST = SCRIPT.with_name("QualitySessionPipe.cs")
CLIP = dict(stream=0, startTicks="60000", stopTicks="180000", firstPts="60000", frames=20)
OTHER = dict(CLIP, startTicks="0", firstPts="0", frames=30)
FIRST = dict(court="good", feet="keep", far="adjust", shake="good")
SECOND = dict(court="unknown", feet="adjust", far="good", shake="keep")
ORIGINAL = dict(FIRST, feet="unknown")
REVISED = dict(SECOND, shake="good")


def inputs():
    return wire.inputs() | {p.relative_to(ROOT).as_posix(): sha(p) for p in (
        SCRIPT, TEST, SCRIPT.with_name("history_window.py"), SCRIPT.with_name("quality_recovery.py"))}


def archive_files(files):
    return {p.as_posix(): value for p, value in files.items() if p.parts[0] == "archive"}


def body(fp, clip, previous, sample=None, restore=0):
    if restore:
        answers = ORIGINAL if restore in (2, 24) else REVISED
    else:
        answers = SECOND if previous else FIRST
    return dict(fingerprint=fp, clip=clip, version=previous, answers=answers,
                observed=not previous, sample=sample, restore=restore)


def history(client, fp, events, report):
    # The two segments start with strictly known choices. Every restoration must
    # carry the original per-item evidence, including the inherited shake answer.
    rows = []
    for revision, (_, item) in events.items():
        first, second = (2, 4) if item["clip"] == CLIP else (24, 25)
        original = (item["restore"] or revision) == first
        origins = (dict(court=first, feet=0, far=first, shake=first) if original else
                   dict(court=0, feet=second, far=second, shake=first))
        rows.append(dict(clip=item["clip"], version=revision, previous=item["version"],
                         restore=item["restore"], answers=ORIGINAL if original else REVISED,
                         origins=origins, observed=revision == first, cameraVersion=None, courtVersion=None))
    for clip in (None, CLIP, OTHER, dict(CLIP, stopTicks="179999")):
        expected = [row for row in reversed(rows) if clip is None or row["clip"] == clip]
        for offset in range(0, max(1, len(expected)), 20):
            response = client.exchange("quality.history", dict(fingerprint=fp, clip=clip, offset=offset))
            page = expected[offset:offset + 20]
            exact(response["result"], dict(fingerprint=fp, supported=True, total=len(expected),
                                           rows=page, offset=offset))
            report["pages"].append(dict(rev=client.rev, clip=clip, total=len(expected), offset=offset,
                                        versions=[r["version"] for r in page], rows=digest(page)))


def disk(work, archive, sources_by_rev, events, report):
    root = work / "archive"
    manifest = dict(archive=archive, format=1, features=["recordingLabels", "recordingQuality"])
    assert (root / "manifest.json").read_bytes() == canonical(manifest)
    parent = digest(manifest)
    final = 43 if report.get("cut") == "before" else 44
    names = [f"{rev:012}.json" for rev in range(final + 1)]
    for folder in ("commits", "receipts"):
        assert sorted(p.name for p in (root / folder).iterdir()) == names
    objects = set()
    files = {root / "manifest.json"}
    for rev, name in enumerate(names):
        commit = root / "commits" / name
        state = decode_reply(commit.read_bytes())["state"]
        expected = dict(archive=archive, rev=rev, parent=parent)
        if rev == 0:
            expected.update(format=1, operation="initialize", recordings=[])
        elif rev in sources_by_rev:
            record = sources_by_rev[rev]
            fp = record["fingerprint"]
            assert re.fullmatch("[0-9a-f]{32}", state["operation"])
            assert re.fullmatch("[0-9a-f]{64}", state["request"])
            expected.update(format=2, operation=state["operation"], request=state["request"],
                            fingerprint=fp, record=digest(record))
            obj = root / "videos" / fp / (digest(record) + ".json")
            assert obj.read_bytes() == canonical(record)
            files.add(obj)
        else:
            token, item = events[rev]
            request = dict(op="quality.save", archive=archive, body=item)
            expected.update(format=4, operation=token, request=digest(request),
                            fingerprint=item["fingerprint"], quality=digest(item))
            obj = root / "videos" / item["fingerprint"] / "quality" / (digest(item) + ".json")
            assert obj.read_bytes() == canonical(item)
            objects.add(obj)
        assert commit.read_bytes() == canonical(dict(state=expected, sha256=digest(expected)))
        parent = sha(commit)
        receipt = root / "receipts" / name
        assert receipt.read_bytes() == canonical(dict(archive=archive, rev=rev, sha256=parent))
        files.update((commit, receipt))
        report["disk"].append(dict(rev=rev, commit=parent, receipt=sha(receipt)))
    assert len(objects) == len(events) == final - 2
    assert set(root.glob("videos/*/quality/*")) == objects
    assert {work / p for p in snapshot(work) if p.parts[0] == "archive"} == files | objects
    assert not list(root.rglob("source.*")) and not list(work.glob("clip-*.mp4"))


def fill_pages(client, fp, events, report):
    # Seed with actual packaged core commands, never direct archive edits. The
    # first segment has 21 versions, hidden behind 20 newer versions of another.
    def append(item):
        token, version = key(), client.rev + 1
        reply = client.call("quality.save", item, tag=token)
        exact(reply, dict(id=token, rev=version, ok=True, result=dict(
            state="saved", fingerprint=fp, version=version, recordings=2)))
        events[version] = token, item
        client.rev = version

    assert client.rev == 4
    for target in [2, 4] * 9 + [2]:
        append(body(fp, CLIP, client.rev, restore=target))
    for previous in (0, 24):
        client.begin(fp)
        ready = client.wait()
        size = ready["size"]
        exact(ready, dict(OTHER, state="ready", operation=client.operation, fingerprint=fp, size=size))
        assert type(size) is int and 0 < size <= wire.BLOCK
        data = client.read(0, size)
        frame = client.send("frame", ticks=0)["result"]
        exact(frame, dict(state="frame", operation=client.operation, fingerprint=fp, stream=0, ticks=0, pts="0"))
        closed = client.send("close")["result"]
        if closed["state"] == "closing":
            exact(closed, dict(state="closing", operation=client.operation))
            closed = client.wait("closed")
        exact(closed, dict(state="closed", operation=client.operation))
        append(body(fp, OTHER, previous, sample=client.operation))
        report["seed_samples"].append(dict(rev=client.rev, size=size, output=sha256(data).hexdigest()))
    for target in [24, 25] * 9:
        append(body(fp, OTHER, client.rev, restore=target))
    assert client.rev == 43
    history(client, fp, events, report)


def launch(base, command, timeout, data=b""):
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR")}
    env.update(TEMP=str(base), TMP=str(base), PATH=str(Path(env["WINDIR"]) / "System32"))
    return subprocess.run(command, cwd=base, input=data, capture_output=True, env=env,
                          creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout)


def recover_receipt(work, base, archive, fp, connection, check_status, run, request, full, capture, report):
    """Separate a lost session reply from an explicitly missing archive receipt."""
    relative = Path("archive/receipts/000000000044.json")
    receipt = work / relative
    commit = work / "archive/commits" / relative.name
    original = canonical(dict(archive=archive, rev=44, sha256=sha(commit)))
    assert receipt.read_bytes() == original
    missing = full.copy()
    expected = missing.pop(relative)
    assert expected == sha256(original).hexdigest()
    with connection() as writer:
        check_status(writer, 44)
        # Observe the real outcome of the interrupted host first.
        run("restored", 44, reader=True, prior=request, action="trace")
        capture("saved", full)
        # Only the new disposable fixture is changed. The lock owner must
        # issue no further commands until the read-only checks finish.
        backup = receipt.rename(base / "receipt-44.json")
        assert backup.read_bytes() == original
        capture("removed", missing)
        run("incomplete", 44, reader=True, prior=request, action="trace")
        with connection() as reader:
            state = reader.call("archive.status", {})
            check_status_reply(state, archive, 44, 2, True)
            assert reader.rev == 44
            saved = decode_reply(request)
            for op, token, body, revision in (
                ("quality.lookup", saved["id"], saved["body"], saved["rev"]),
                ("quality.history", key(), dict(fingerprint=fp, clip=CLIP, offset=0), 44),
            ):
                reply = reader.call(op, body, tag=token, revision=revision)
                exact(reply, dict(id=token, ok=False, error="UNAVAILABLE", hint="archive", retry=True))
                report.setdefault("incomplete", {})[op] = reply["error"]
        capture("incomplete", missing)
    capture("before-status", missing)
    with connection() as writer:
        check_status(writer, 44)
        assert receipt.read_bytes() == backup.read_bytes() == original
        check_change(missing, snapshot(work), added={relative: expected})
        capture("repaired", full)
    report["receipt44"] = expected


def exercise(base, package, exe, report, deadline):
    work = base / "work"
    work.mkdir()
    command = [package / "core/RallyCore.exe"]

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("quality session deadline")
        return seconds

    @contextmanager
    def connection(folder=work):
        limit = remaining()
        with Client(command, folder, report) as writer:
            timer = Timer(limit, writer.proc.kill)
            timer.start()
            try:
                yield writer
            finally:
                timer.cancel()
                timer.join()

    original, another = base / "first.mp4", base / "second.mp4"
    with rl_media._tool("ffmpeg.exe", lambda: False) as ffmpeg:
        for source, pattern in ((original, "testsrc2="), (another, "color=c=blue:")):
            _encode(ffmpeg, base, "-f", "lavfi", "-i", pattern + "s=320x180:r=10:d=3", "-an", "-c:v", "libx264",
                    "-threads", "1", "-bf", "0", "-video_track_timescale", "60000", source)
    with rl_media._tool("ffprobe.exe", lambda: False) as ffprobe:
        for source in (original, another):
            with source.open("rb") as stream:
                info = wire.probe(ffprobe, stream)
            track, = info["streams"]
            assert (track["codec_name"], track["time_base"], track["duration_ts"]) == ("h264", "1/60000", 180000)
            assert [f["pts"] for f in info["frames"]] == list(range(0, 180000, 6000))
    fp, second = sha(original), sha(another)
    assert fp != second
    report["sources"] = [fp, second]
    records = {rev: dict(fingerprint=sha(path), size=path.stat().st_size, file=None,
                         mode="reference", name=path.name) for rev, path in ((1, original), (3, another))}
    events = {}
    with connection() as writer:
        status = writer.call("archive.status", {})
        archive = writer.archive
        assert re.fullmatch("[0-9a-f]{32}", archive)
        check_status_reply(status, archive, 0, 0, False)
        writer.add(original, "reference", "added")
        assert writer.rev == 1
    baseline = snapshot(work)
    report["initial"] = digest(archive_files(baseline))

    def check_status(writer, rev):
        reply = writer.call("archive.status", {})
        check_status_reply(reply, archive, rev, 1 if rev < 3 else 2, False)
        assert writer.rev == rev

    pending_file = Path("quality-pending") / (archive + ".pending")
    active_file = Path("quality-pending-" + archive + ".active")
    pending_files = {pending_file, active_file}

    def run(mode, rev, *, reader=False, prior=None, folder=base, identity=archive, repaired=None,
            action=None, predecessor=None):
        before = snapshot(folder / "work")
        count = 1 if rev < 3 else 2
        row = dict(mode=mode, revision=rev, recordings=count, reader=reader, passed=False,
                   before=digest(archive_files(before)), rejected=[])
        report["runs"].append(row)
        command = [exe, package / "RallyLens.exe", mode, str(rev), str(count), str(reader)]
        if action:
            command.append(action)
        result = launch(folder, command, min(60, remaining()), (fp + "\n" + identity + "\n").encode("ascii"))
        row["exit"] = result.returncode
        if result.returncode != {"before": 73, "reply": 74}.get(action, 0) or result.stderr:
            reason = result.stderr.decode("ascii", "replace").strip()
            if re.fullmatch(r"[A-Za-z.]+ [A-Za-z]+", reason):
                row["failure"] = reason
            raise RuntimeError(mode, row.get("failure", "host process"))
        lines = result.stdout.decode("ascii").splitlines()
        cut = action in ("before", "reply")
        terminal = lines.pop()
        assert terminal == ("cut " + action if cut else "ok")
        row["terminal"] = terminal
        sample = request = None
        for line in lines:
            kind, details = line.split(" ", 1)
            if action and kind in ("enter", "done"):
                continue  # Validated as one exact transcript below.
            if kind == "sample":
                assert sample is None
                sample, size, output, phase = details.split()
                assert re.fullmatch("[0-9a-f]{32}", sample) and re.fullmatch("[0-9a-f]{64}", output)
                assert phase in ("closing", "closed") and 0 < int(size) <= wire.BLOCK
                row.update(output=output, size=int(size), close=phase, first_pts=60000)
            elif kind == "request":
                assert request is None
                request = b64decode(details, validate=True)
                row["request"] = sha256(request).hexdigest()
            else:
                assert kind == "rejected" and details in ("Begin", "AfterClose", "Commit", "CommitRestore", "Acknowledge", "Restore")
                assert details != "CommitRestore" or mode == "transfer"
                row["rejected"].append(details)
        assert bool(sample) == (mode in ("first", "second", "ordinary", "reader", "hidden", "labels", "legacy"))
        if action:
            assert request is not None
            row.update(action=action, exchanges=exchange_log(action, mode, reader, result.returncode,
                                                              result.stdout, request, predecessor))
        after = snapshot(folder / "work")
        row["after"] = digest(archive_files(after))
        committing = mode in ("first", "second", "restore", "transfer") and not reader
        if committing or mode == "publish":
            expected = (body(fp, CLIP, 23, restore=4) if not sample else
                        body(fp, CLIP, 0 if mode == "first" else 2, sample=sample))
            token = decode_reply(request)["id"]
            assert re.fullmatch("[0-9a-f]{32}", token)
            envelope = dict(v=1, op="quality.save", id=token, archive=archive, rev=rev, body=expected)
            assert request == (json.dumps(envelope, separators=(",", ":")) + "\n").encode("ascii")
            # No paths, permissions or extra text alongside the protocol fields.
            record = (work / pending_file).read_bytes()
            fields = archive.encode("ascii") + row["recordings"].to_bytes(4, "little")
            assert (work / active_file).stat().st_size == 32
            row.update(pending=after[pending_file], witness=after[active_file],
                       pending_size=len(record), prefix=sha256(record[:-32]).hexdigest(),
                       witness_size=(work / active_file).stat().st_size)
            if mode == "transfer":
                stage = pending_file.with_suffix(".stage")
                row["predecessor"] = before[stage]
                assert before[active_file] != after[active_file]
                assert record[:-32] == b"RLQ3" + fields + bytes.fromhex(before[stage]) + request
                published, = (r for r in report["runs"] if r["mode"] == "publish")
                assert before[stage] == published["pending"] and before[active_file] == published["witness"]
                assert pending_file not in before and stage not in after
                unaffected = {p: v for p, v in before.items() if p.parts[0] != "archive" and p not in {stage, active_file}}
                assert {p: v for p, v in after.items() if p.parts[0] != "archive" and p not in pending_files} == unaffected
                assert archive_files(before).items() <= archive_files(after).items()
            else:
                assert record[:-32] == b"RLQ2" + fields + request
                assert {p for p in after.keys() - before.keys() if p.parts[0] != "archive"} == pending_files
                assert before.items() <= after.items()
            if cut:
                assert mode == "transfer" and row["rejected"] == []
                assert token != decode_reply(predecessor)["id"] and expected == decode_reply(predecessor)["body"]
                assert row["pending"] != row["predecessor"]
                if action == "before":
                    assert archive_files(before) == archive_files(after)
                else:
                    check_transfer(archive_files(before), archive_files(after), archive, token, expected)
                    events[rev + 1] = token, expected
            elif committing:
                refusals = ["Acknowledge", "CommitRestore"] if mode == "transfer" else ["Commit"]
                assert row["rejected"] == refusals and row["before"] != row["after"]
                if rev == 43:
                    check_transfer(archive_files(before), archive_files(after), archive, token, expected)
                events[rev + 1] = token, expected
            else:
                assert row["before"] == row["after"]
        elif prior is not None:
            assert request == prior
            expected = before | (repaired or {})
            assert archive_files(expected) == archive_files(after)
            if reader or mode.startswith("hold-"):
                assert row["rejected"] == (["Acknowledge"] if reader else [])
                check_change(before, after)
            else:
                assert not row["rejected"]
                removed = {pending_file.with_suffix(".stage"), active_file} if mode == "absent" and not action else pending_files
                check_change(before, after, added=repaired, removed=removed)
        else:
            assert request is None and before == after
        row["passed"] = True
        return request

    for mode in ("legacy", "labels"):
        folder = base / mode
        old = folder / "work"
        old.mkdir(parents=True)
        legacy(old, mode == "labels")
        with connection(old) as writer:
            assert writer.call("archive.status", {})["rev"] == 0
            writer.add(original, "reference", "added")
            result = writer.exchange("quality.history", dict(fingerprint=fp, clip=CLIP, offset=0))
            exact(result["result"], dict(fingerprint=fp, supported=False, offset=0, total=0, rows=[]))
            old_id = writer.archive
        run(mode, 1, folder=folder, identity=old_id)
    run("ordinary", 1)
    first = run("first", 1)
    with connection() as writer:
        check_status(writer, 2)
        # Keep the earlier pending request while the authoritative count and
        # revision both advance. An old saved receipt cannot roll them back.
        writer.add(another, "reference", "added")
        check_status(writer, 3)
        run("saved", 3, reader=True, prior=first)
    run("saved", 3, prior=first)
    with connection() as writer:
        check_status(writer, 3)
        run("reader", 3, reader=True)
    next_request = run("second", 3)
    # Model a crash between the durable commit and the last receipt in this
    # disposable archive only. A reader may see the revision but cannot repair.
    receipt = work / "archive/receipts/000000000004.json"
    with connection() as writer:
        check_status(writer, 4)
        previous = receipt.rename(base / "receipt-4.json")
        run("incomplete", 4, reader=True, prior=next_request)
        assert not receipt.exists()
    run("second-saved", 4, prior=next_request, repaired={receipt.relative_to(work): sha(previous)})
    assert receipt.read_bytes() == previous.read_bytes()
    with connection() as writer:
        check_status(writer, 4)
        history(writer, fp, events, report)
        fill_pages(writer, fp, events, report)
    run("hidden", 43)
    moved = original.rename(base / "offline.mp4")
    with connection() as writer:
        check_status(writer, 43)
        writer.begin(fp)
        writer.wait(error=("MISSING", "missing"))
        writer.finish()
        run("restore", 43, reader=True)
    unsent = run("publish", 43)
    run("blocked", 43)
    # NTFS preserves the file identity across rename. Recreate the stage
    # observed after witness flush, immediately before final publication.
    (work / pending_file).rename(work / pending_file.with_suffix(".stage"))
    with connection() as writer:
        check_status(writer, 43)
        run("absent", 43, reader=True, prior=unsent)
    cut = report.get("cut")
    target_revision = 43 if cut == "before" else 44
    if cut:
        restored = run("transfer", 43, action=cut, predecessor=unsent)
        transfer = report["runs"][-1]
        expected_files = snapshot(work)
        checkpoints = report["checkpoints"] = []
        # Only synthetic operation IDs, so a second verifier can reconstruct
        # both requests after acknowledgement has removed their local files.
        report["operations"] = [decode_reply(raw)["id"] for raw in (unsent, restored)]

        def capture(stage, expected, *, cleared=False):
            files = snapshot(work)
            check_change(expected, files)
            proof = None
            if not cleared:
                proof = evidence(work, archive, transfer["predecessor"], restored)
                assert all(transfer[k] == v for k, v in proof.items())
            else:
                assert not (files.keys() & pending_files) and pending_file.with_suffix(".stage") not in files
            other = {p.as_posix(): value for p, value in files.items()
                     if p.parts[0] != "archive" and p not in pending_files}
            checkpoints.append(dict(stage=stage, archive=digest(archive_files(files)), other=digest(other),
                                    proof=proof, host_count=len(report["runs"])))

        capture("interrupted", expected_files)
        if cut == "reply":
            recover_receipt(work, base, archive, fp, connection, check_status, run, restored,
                            expected_files, capture, report)
        observed = "absent" if cut == "before" else "restored"
        with connection() as writer:
            check_status(writer, target_revision)
            run(observed, target_revision, reader=True, prior=restored, action="trace")
            capture("reader", expected_files)
        hold = "hold-absent" if cut == "before" else "hold-saved"
        run(hold, target_revision, prior=restored, action="trace")
        capture("held", expected_files)
        run(observed, target_revision, prior=restored, action="trace")
        capture("acknowledged", {p: v for p, v in expected_files.items() if p not in pending_files}, cleared=True)
    else:
        if report["transfer"]:
            restored = run("transfer", 43)
            with connection() as writer:
                check_status(writer, 44)
                run("restored", 44, reader=True, prior=restored)
        else:
            run("absent", 43, prior=unsent)
            restored = run("restore", 43)
        assert decode_reply(unsent)["id"] != decode_reply(restored)["id"]
        run("restored", 44, prior=restored)
    final = snapshot(work)
    with connection() as writer:
        check_status(writer, target_revision)
        history(writer, fp, events, report)
        report["resolution"] = []
        for raw in (unsent, restored):
            pending = decode_reply(raw)
            reply = writer.call("quality.lookup", pending["body"], tag=pending["id"], revision=pending["rev"])
            result = dict(state="absent", fingerprint=fp)
            if raw == restored and target_revision == 44:
                result.update(state="saved", version=44, recordings=2)
            exact(reply, dict(ok=True, id=pending["id"], rev=target_revision, result=result))
            report["resolution"].append(dict(request=sha256(raw).hexdigest(), state=reply["result"]["state"],
                                              revision=reply["rev"]))
    assert final == snapshot(work) and baseline.items() <= final.items()
    assert not original.exists() and sha(moved) == fp and sha(another) == second
    assert len({row["output"] for row in report["runs"] if "output" in row}) == 1
    assert len({row["output"] for row in report["seed_samples"]}) == 1
    disk(work, archive, records, events, report)
    report.update(final=digest(archive_files(final)), source_unchanged=True, desktop_commits=[2, 4] if cut == "before" else [2, 4, 44],
                  core_seed_commits=39, original_files=len(baseline), final_files=len(final))


def run_bundle(base, report, deadline):
    apps = ROOT / "out/app"
    build = (apps / "current").read_text(encoding="ascii").strip()
    assert re.fullmatch("[0-9a-f]{12}", build)
    package = apps / build
    bundle = verify_bundle(package)
    report.update(build=build, manifest=sha(package / "bundle.json"), compiler=sha(CSC),
                  core=bundle["files"]["core/RallyCore.exe"], desktop=bundle["files"]["RallyLens.exe"])
    assert sources() == bundle["sources"] and "src/desktop/QualitySession.cs" in bundle["sources"]
    assert bundle["compiler"] == sha(CSC)
    exe = base / "QualitySessionPipe.exe"
    compile_result = launch(base, [CSC, "/nologo", "/platform:x64", "/codepage:65001", "/warnaserror",
                                   "/utf8output", "/langversion:5", "/checked+", "/out:" + exe.name, TEST], 30)
    if compile_result.returncode or compile_result.stdout or compile_result.stderr:
        (base / "compile.log").write_bytes(compile_result.stdout + compile_result.stderr)
        raise RuntimeError("host test compile")
    report["harness"] = sha(exe)
    rl_media._BIN = package / "core/media"
    exercise(base, package, exe, report, deadline)
    verify_bundle(package, bundle)
    assert sources() == bundle["sources"] and sha(package / "bundle.json") == report["manifest"]
    assert (apps / "current").read_text(encoding="ascii").strip() == build
    assert sha(exe) == report["harness"] and inputs() == report["inputs"]


def main():
    options = {"--transfer": None, "--transfer-before": "before", "--transfer-recovery": "reply"}
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1] not in options):
        raise SystemExit("optional argument: --transfer | --transfer-before | --transfer-recovery")
    rl_files.require_local(AREA)
    with ExitStack() as stack:
        for directory in (*reversed(AREA.parents), AREA):
            if directory == Path(AREA.anchor):
                continue
            if directory in (AREA.parent, AREA):
                directory.mkdir(exist_ok=True)
            stack.enter_context(rl_files.pin(directory))
        base = Path(tempfile.mkdtemp(dir=AREA, prefix="pipe-"))
        stack.enter_context(rl_files.pin(base))
        print(base.relative_to(ROOT), flush=True)
        report = dict(inputs=inputs(), transfer=bool(sys.argv[1:]), tools=rl_media._SHA, python=sys.version.split()[0],
                      interpreter=sha(Path(sys.executable)), synthetic=True, packaged=True, passed=False,
                      imports=[], runs=[], pages=[], rejections={}, seed_samples=[], disk=[])
        if len(sys.argv) == 2 and options[sys.argv[1]]:
            report["cut"] = options[sys.argv[1]]
        start = time.monotonic()
        try:
            run_bundle(base, report, start + 170)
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
