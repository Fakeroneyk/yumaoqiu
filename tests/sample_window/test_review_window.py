"""d10c. Real StudioWindow saves, cancels, restarts, resolves and restores.

Only an isolated silent chart is imported. The unpublished request is a
separately identified interruption fixture, never counted as a desktop save.
"""
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import quality as chart
from quality import w
from roundtrip import decode_reply

AREA = w.ROOT / ".local/165-review"
HARNESS = HERE / "ReviewWindow.cs"
CLIP = dict(stream=0, startTicks="0", stopTicks="600000", firstPts="12000", frames=6)
FIRST = dict(court="good", feet="keep", far="keep", shake="good")
SECOND = dict(court="unknown", feet="keep", far="adjust", shake="keep")
UNSENT = dict(court="keep", feet="good", far="keep", shake="keep")
RESTORE = dict(court="good", feet="unknown", far="unknown", shake="good")
CHECKS = {
    "save": ["malformed", "untouched", "undo-feet", "before-confirm", "cancelled", "replay",
             "stale-generation", "recheck", "motion", "saved"],
    "withdraw": ["withdraw", "undo-withdraw", "confirmed", "pending"],
    "read": ["pending-reader", "read-only", "no-restore"],
    "lookup": ["new-draft", "old-receipt", "draft-intact"],
    "conflict": ["new-draft", "conflict", "conflict-stay", "draft-intact"],
    "restore": ["returned", "versions", "narrow", "cancel-restore", "restored", "history", "unchanged"],
}
SHOTS = {
    "save": ["draft", "stale", "retry", "playing"], "withdraw": ["withdraw"],
    "lookup": ["draft", "kept"], "conflict": ["draft", "kept"],
}
DIALOGS = {
    "save": ["save:cancel", "stale:yes", "save:yes", "saved:yes"],
    "withdraw": ["save:yes", "saved:cancel"],
    "read": ["reader:cancel"], "lookup": ["saved:yes"], "conflict": ["absent:yes"],
    "restore": ["absent:yes", "restore:cancel", "restore:yes", "saved:yes", "unchanged:cancel"],
}
RESULTS = {
    "save": [("cancelled", False, "", 1, 0), ("failed", False, "stale", 1, 0), ("saved", False, "", 2, 2)],
    "withdraw": [("saved", True, "", 3, 3)],
    "read": [("saved", True, "", 3, 3)],
    "lookup": [("saved", False, "", 3, 3)],
    "conflict": [("failed", True, "conflict", 3, 0)],
    "restore": [("returned", False, "", 3, 0), ("cancelled", False, "", 3, 0),
                ("saved", False, "", 4, 4), ("cancelled", False, "unchanged", 4, 0)],
}


def inputs():
    return chart.inputs() | {p.relative_to(w.ROOT).as_posix(): w.sha(p) for p in (HARNESS, Path(__file__))}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def body(fp, previous, answers, sample=None, restore=0):
    return dict(fingerprint=fp, clip=CLIP, version=previous, answers=answers,
                observed=not restore and answers["shake"] in ("good", "adjust"),
                sample=sample, restore=restore)


def envelope(archive, rev, token, item):
    request = dict(v=1, op="quality.save", id=token, archive=archive, rev=rev, body=item)
    return (json.dumps(request, separators=(",", ":")) + "\n").encode("ascii")


def verify_live(mode, live):
    assert live["passed"] is True and live["failures"] == [] and live["muted"] is True
    assert live["mode"] == mode and live["checks"] == CHECKS[mode] and live["dialogs"] == DIALOGS[mode]
    for n, (expected, event) in enumerate(zip(RESULTS[mode], live["results"], strict=True), 1):
        state, pending_flag, hint, revision, version = expected
        generation = event["fields"][3]
        assert type(generation) is int
        if mode in ("save", "withdraw") and state == "saved":
            assert 0 < generation <= 2147483647
        else:
            assert generation == 0
        assert canonical(event) == canonical(dict(state=state, pending=pending_flag, hint=hint,
                                                  fields=[n, revision, version, generation]))
    shots = SHOTS.get(mode, [])
    cleared = {"save": ["cancelled", "stale", "saved"], "withdraw": ["saved"],
               "lookup": ["closed", "closed"], "conflict": ["closed", "closed"]}.get(mode, [])
    assert live["cleared"] == cleared and len(live["residual"]) == len(cleared)
    assert len(live["requests"]) == len(live["responses"]) == len(cleared)
    for request, code in zip(live["requests"], live["responses"], strict=True):
        assert request["get"] is True and request["source"] == 1 and request["context"] == 4
        assert type(request["range"]) is bool and code == (206 if request["range"] else 200)
    for row in live["residual"]:
        assert len(row) == 5 and all(type(n) is int for n in row)
        assert 0 <= row[0] < 9 and all(0 <= n <= 1 for n in row[1:])
    for shot, label, pixels in zip(live["captures"], shots, live["courtErrors"], strict=True):
        frame = int(label == "playing")
        assert shot["case"] == label and shot["index"] == frame and shot["clip"] == shot["stream"] == 0
        assert shot["pts"] == w.PTS[frame] and shot["ticks"] == 120000 * frame
        assert shot["paused"] is (not frame)
        assert 0 <= shot["centerError"] <= 10 and 0 <= shot["markerError"] <= 28
        assert len(pixels) == 7 and all(type(x) is int and 0 <= x <= 42 for x in pixels)
        assert 0 <= shot["preparingMs"] <= shot["readyMs"] <= shot["frameNoticeMs"]
        assert 0 < shot["responseMs"] <= shot["confirmedMs"] and 0 < shot["sampleMs"] <= shot["confirmedMs"]


def exit_steps(pending, stay, both=False):
    return [f"exit exit-request pending={pending} stay={stay} both={both}",
            "exit wait QualityExitConfirmation", "exit prompt-active", "exit exit-verified"]


def verify_dialog_steps(mode, text):
    """Match the order of readiness, negative gestures, actual decisions and exits."""
    expected = ["startup start " + mode, "foreground wait StudioWindow", "foreground foreground-confirmed"]
    for decision in DIALOGS[mode]:
        kind, response = decision.split(":")
        prefix = "dialog-" + kind + " "
        expected.extend(prefix + action for action in ("wait QualityDialog", "prompt-shown", "prompt-active"))
        if kind not in ("reader", "unchanged"):
            expected.append(prefix + "negative-gestures")
        if kind == "stale":
            expected.append(prefix + "stale-mutation")
        if response == "yes":
            expected.append(prefix + "press")
        expected.append(prefix + "decision " + decision)
    if mode == "conflict":
        expected.extend(exit_steps(True, True, True))
    expected.append("settled exercise-finished")
    exits = mode not in ("save", "lookup")
    if exits:
        for stay in (True, False):
            expected.extend(exit_steps(mode != "restore", stay))
    expected.append(("exit" if exits else "settled") + " application-exit True")

    last = -1
    since = None
    waiting_ms = -1
    observed = []
    for line in text.splitlines():
        stamp, stage, note = line.split(" ", 2)
        assert re.fullmatch(r"[0-9]{1,8}", stamp) and re.fullmatch(r"[A-Za-z0-9-]{1,52}", stage)
        assert last <= int(stamp) < 60000
        last = int(stamp)
        if re.fullmatch(r"heartbeat|preview-(?:start|requested|closed|bound)"
                        r"|active=(?:none|studio|review|exit|other) windows=[0-9]+ modal=(?:True|False)"
                        r" prompts=[0-9]+ replies=[0-9]+ requests=[0-9]+ responses=[0-9]+"
                        r"|command quality\.(?:preview|restore|lookup|received|conflict|cancel|confirm)"
                        r"|result (?:saved|failed|returned|cancelled) (?:True|False) (?:stale|conflict|unchanged)? "
                        r"\[[0-9]+,[0-9]+,[0-9]+,[0-9]+\]", note):
            continue
        if note.startswith("pass ") and note[5:] in CHECKS[mode]:
            continue
        event = stage + " " + note
        assert len(observed) < len(expected)
        target = expected[len(observed)]
        if note == "waiting-shown" or note.startswith("waiting "):
            assert since is not None and last - since < 16000
            if stage == "foreground":
                assert target == "foreground foreground-confirmed" and note != "waiting-shown"
            elif stage == "exit":
                assert target == "exit prompt-active" and note != "waiting-shown"
            else:
                assert target == stage + " prompt-shown"
            if note != "waiting-shown":
                wait = re.fullmatch(r"waiting ms=([0-9]{1,5}) system=(?:own|none|other) "
                                    r"active=(?:True|False) thread=(?:True|False)", note)
                assert wait and waiting_ms < int(wait[1]) <= last - since
                waiting_ms = int(wait[1])
            continue
        assert event == target
        if note.startswith("wait "):
            since, waiting_ms = last, -1
        if note in ("foreground-confirmed", "prompt-shown", "prompt-active"):
            assert since is not None and last > 0 and last - since < 16000
            if note != "prompt-shown":
                since = None
        observed.append(event)
    assert observed == expected


def history(writer, fp, revision):
    """Independent expected origins, including the withdrawn court and inherited shake."""
    expected = []
    for version in range(revision, 1, -1):
        second = version == 3
        expected.append(dict(clip=CLIP, version=version, previous=0 if version == 2 else version-1,
                             restore=2 if version == 4 else 0, observed=version == 2,
                             answers=dict(SECOND, feet="unknown", shake="good") if second else RESTORE,
                             origins=dict(court=0 if second else 2, feet=0, far=3 if second else 0, shake=2),
                             cameraVersion=None, courtVersion=None))
    for clip in (None, CLIP, dict(CLIP, stopTicks="599999")):
        rows = expected if clip in (None, CLIP) else []
        response = writer.call("quality.history", dict(fingerprint=fp, clip=clip, offset=0))
        assert response["ok"] is True and response["rev"] == revision
        assert canonical(response["result"]) == canonical(dict(fingerprint=fp, supported=True,
                                                                total=len(rows), offset=0, rows=rows))
    return digest(expected)


def written(work, fp, archive, rev, seen):
    """Check every added byte, not just the returned status and number of rows."""
    commit = f"archive/commits/{rev:012}.json"
    receipt = f"archive/receipts/{rev:012}.json"
    state = decode_reply((work / commit).read_bytes())["state"]
    obj = f"archive/videos/{fp}/quality/{state['quality']}.json"
    token = state["operation"]
    sample = decode_reply((work / obj).read_bytes())["sample"]
    assert re.fullmatch("[0-9a-f]{32}", token) and token not in seen
    seen.add(token)
    if rev == 4:
        assert sample is None
        item = body(fp, 3, RESTORE, restore=2)
    else:
        assert re.fullmatch("[0-9a-f]{32}", sample) and sample not in seen
        seen.add(sample)
        item = body(fp, 0 if rev == 2 else 2, FIRST if rev == 2 else SECOND, sample)
    parent = w.sha(work / f"archive/commits/{rev-1:012}.json")
    request = digest(dict(op="quality.save", archive=archive, body=item))
    expected = dict(archive=archive, rev=rev, parent=parent, format=4, operation=token,
                    request=request, fingerprint=fp, quality=digest(item))
    content = dict(state=expected, sha256=digest(expected))
    return {obj: digest(item), commit: digest(content),
            receipt: digest(dict(archive=archive, rev=rev, sha256=digest(content)))}, envelope(archive, rev-1, token, item)


def pending(work, archive, payload):
    request = f"quality-pending/{archive}.pending"
    witness = f"quality-pending-{archive}.active"
    assert (work / request).read_bytes()[:-32] == b"RLQ2" + archive.encode("ascii") + (1).to_bytes(4, "little") + payload
    assert (work / witness).stat().st_size == 32
    return {request: w.sha(work / request), witness: w.sha(work / witness)}


def launch(base, command, data, timeout):
    if timeout <= 0:
        raise TimeoutError("desktop review deadline")
    env = {k: os.environ[k] for k in ("WINDIR", "SystemRoot")}
    env.update(TEMP=str(base), TMP=str(base), PATH=str(Path(env["WINDIR"]) / "System32"))
    return subprocess.run(command, cwd=base, input=data, capture_output=True, env=env,
                          creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout)


def diagnostic(base, result):
    # An interpreter or OS failure may print paths even when our harness only
    # emits aggregate counters. Keep numeric states and stage names only.
    lines = []
    for channel, payload in (("stdout", result.stdout), ("stderr", result.stderr)):
        raw = payload or b""
        lines.append(f"{channel} bytes={len(raw)} sha256={sha256(raw).hexdigest()}")
        for item in raw.decode("ascii", errors="replace").splitlines():
            if re.fullmatch(r"(state|review) (?:[0-9,\[\] \-truefalsn]{1,800}|unavailable)"
                            r"|[a-zA-Z0-9-]{1,52} [a-zA-Z]+Exception -?[0-9]+", item):
                lines.append(item)
    (base / "diagnostic.log").write_text("\n".join(lines) + "\n", encoding="ascii")


def compile_test(base, package, meta):
    assert w.sha(w.CSC) == meta["compiler"]
    exe = base / "Review.exe"
    command = [w.CSC, "/nologo", "/platform:x64", "/utf8output", "/codepage:65001", "/warnaserror",
               "/langversion:5", "/out:" + exe.name, "/main:Review", "/define:QUALITY_TEST",
               "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll"]
    for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
        shutil.copyfile(package / name, base / name)
        assert w.sha(base / name) == meta["files"][name]
        if name != "WebView2Loader.dll":
            command.append("/r:" + name)
    result = launch(base, [*command, HARNESS, w.TEST, HERE / "QualityWindow.cs"], b"", 30)
    if result.returncode or result.stdout or result.stderr:
        (base / "compile.log").write_bytes(result.stdout + result.stderr)
        raise ValueError("harness compile")
    return exe


def exercise(base, bundle, meta, report, deadline):
    exe = compile_test(base, bundle, meta)
    folder, work = base / "private", base / "work"
    folder.mkdir()
    work.mkdir()
    with w.rl_media._tool("ffmpeg.exe", lambda: False) as ff, w.rl_media._tool("ffprobe.exe", lambda: False) as probe:
        movie, pixels = chart.generate(ff, probe, folder, False)
    source = movie
    calibration = json.dumps([pixels], separators=(",", ":")).encode("ascii") + b"\n"
    fp = w.sha(movie)
    report.update(harness=w.sha(exe), source=fp, calibration=sha256(calibration).hexdigest(), pts=w.PTS)
    core = [bundle / "core/RallyCore.exe"]
    with w.Pipe(core, work, report["seed"]) as app:
        assert app.call("archive.status", {})["rev"] == 0
        app.add(movie, "reference", "added")
        archive = app.archive
        assert app.rev == 1 and re.fullmatch("[0-9a-f]{32}", archive)
    initial = w.snap(work)
    privacy = "privacy/" + archive + ".rlp"
    blob = ("RLP1" + archive).encode("ascii") + b"\x01" + bytes(32)
    additions = {privacy: sha256(blob + sha256(blob).digest()).hexdigest(), privacy + ".initialized": sha256(b"").hexdigest()}
    assert not initial.keys() & additions.keys()
    expected = initial.copy()
    unsent = envelope(archive, 3, uuid4().hex, body(fp, 3, UNSENT, uuid4().hex))
    retained = {}
    seen = set()
    rev = 1
    for mode in ("save", "withdraw", "read", "lookup", "prepare", "conflict", "restore"):
        if mode == "restore":
            # Only our own fresh chart becomes unavailable, outside the tested
            # work folder. No application media requests are allowed this run.
            source = movie.rename(folder / "offline.mp4")
            assert not movie.exists()
        assert w.sha(source) == fp and w.snap(work) == expected
        row = dict(mode=mode, passed=False, revision=rev, before=digest(expected))
        report["runs"].append(row)
        print(mode, flush=True)
        command = [exe, bundle / "RallyLens.exe", mode, fp]
        with ExitStack() as stack:
            data = calibration
            if mode in ("read", "prepare"):
                owner = stack.enter_context(w.Pipe(core, work, report["seed"]))
                reply = owner.call("archive.status", {})
                assert reply["rev"] == rev and owner.archive == archive and not reply["result"]["readOnly"]
                if mode == "prepare":
                    # The production pending writer stores a valid unsent
                    # operation. The live writer holds the archive lock.
                    data = archive.encode("ascii") + b"\n" + unsent
            steps = base / ("steps-" + mode + ".log")
            try:
                proc = launch(base, command, data, min(60, deadline-time.monotonic()))
            except subprocess.TimeoutExpired as ex:
                row.update(timeout=True)
                diagnostic(base, ex)
                raise
            finally:
                if steps.is_file():
                    row.update(steps=w.sha(steps))
        row["exit"] = proc.returncode
        if proc.returncode or proc.stderr:
            diagnostic(base, proc)
            raise RuntimeError(mode, "desktop review")
        if mode == "prepare":
            assert proc.stdout.splitlines() == [b"prepared"]
            retained = pending(work, archive, unsent)
            assert not retained.keys() & expected.keys()
            expected.update(retained)
            row.update(fixture="published before send", request=sha256(unsent).hexdigest())
        else:
            row["live"] = decode_reply(proc.stdout)
            verify_live(mode, row["live"])
            verify_dialog_steps(mode, steps.read_text(encoding="ascii"))
        if mode == "save":
            expected.update(additions)
        if mode in ("lookup", "restore"):
            assert len(retained) == 2
            for name, value in retained.items():
                assert expected.pop(name) == value
            retained = {}
        if mode in ("save", "withdraw", "restore"):
            rev += 1
            added, request = written(work, fp, archive, rev, seen)
            assert not expected.keys() & added.keys() and len(added) == 3
            expected.update(added)
            row.update(request=sha256(request).hexdigest(), added=digest(added))
            if mode == "withdraw":
                retained = pending(work, archive, request)
                assert not retained.keys() & expected.keys()
                expected.update(retained)
        assert w.sha(source) == fp and initial.items() <= expected.items()
        assert w.snap(work) == expected and not list(work.glob("clip-*.mp4"))
        with w.Pipe(core, work, report["seed"]) as app:
            status = app.call("archive.status", {})
            assert status["ok"] is True and app.rev == rev and app.archive == archive
            assert not status["result"]["readOnly"] and status["result"]["recordings"] == 1
            row["history"] = history(app, fp, rev)
            if mode in ("prepare", "conflict", "restore"):
                item = decode_reply(unsent)
                result = app.call("quality.lookup", item["body"], tag=item["id"], revision=item["rev"])
                assert result == dict(id=item["id"], ok=True, rev=rev, result=dict(state="absent", fingerprint=fp))
        assert w.snap(work) == expected
        row.update(passed=True, after=digest(expected), current=rev, retained=digest(retained) if retained else None)
    assert rev == 4 and not retained and len(seen) == 5 and not movie.exists()
    assert w.sha(source) == fp and w.sha(exe) == report["harness"]
    report.update(final=digest(expected), files=len(expected), desktop_commits=[2, 3, 4], sources_intact=True)


def main():
    if (sys.argv[1:] or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode
            or not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"]
            or sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error")
    marker = w.ROOT / "out/app/current"
    key = marker.read_text(encoding="ascii").strip()
    assert re.fullmatch("[a-f0-9]{12}", key)
    bundle = marker.parent / key
    meta = w.verify_bundle(bundle)
    assert w.sources() == meta["sources"]
    w.rl_media._BIN = bundle / "core/media"
    w.rl_files.require_local(AREA)
    with ExitStack() as stack:
        for directory in (*reversed(AREA.parents), AREA):
            if directory == Path(AREA.anchor):
                continue
            if directory in (AREA.parent, AREA):
                directory.mkdir(exist_ok=True)
            stack.enter_context(w.rl_files.pin(directory))
        base = Path(tempfile.mkdtemp(dir=AREA, prefix="review-"))
        stack.enter_context(w.rl_files.pin(base))
        print(base.relative_to(w.ROOT), flush=True)
        report = dict(inputs=inputs(), tools=w.rl_media._SHA, build=key, compiler=w.sha(w.CSC),
                      manifest=w.sha(bundle / "bundle.json"), synthetic=True, passed=False, seed=[], runs=[])
        start = time.monotonic()
        try:
            exercise(base, bundle, meta, report, start + 165)
            w.verify_bundle(bundle, meta)
            assert w.sources() == meta["sources"] and inputs() == report["inputs"]
            assert marker.read_text().strip() == key and w.sha(bundle / "bundle.json") == report["manifest"]
            assert time.monotonic() - start < 190
            report["passed"] = True
        finally:
            report["seconds"] = round(time.monotonic() - start, 3)
            result = base / "result.json"
            with result.open("x", encoding="ascii", newline="\n") as out:
                out.write(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n")
            print(w.sha(result), flush=True)


if __name__ == "__main__":
    main()
