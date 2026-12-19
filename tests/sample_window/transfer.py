"""Real WebView2 range transfer, cancellation before assembly and independent clocks."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import window as w


AREA = w.ROOT / ".local/137-transfer"
BLOCK = 262144
MOVES = (
    (("first", 0, 0), ("forward", 3, 600000), ("backward", 1, 180000), ("late", 5, 1128000)),
    (),
    (("retry", 0, 0), ("recover", 4, 840000), ("earlier", 2, 360000)),
)


def inputs():
    files = (Path(__file__).resolve(), HERE / "TransferTiming.cs", HERE / "TransferWindow.cs")
    return w.inputs() | {p.relative_to(w.ROOT).as_posix(): w.sha(p) for p in files}


def verify_trace(data, payload):
    """Recompute expected chunks from the actual WebView response. Times are microseconds."""
    assert 2*BLOCK < len(payload) < 8*1024*1024
    expected = [payload[i:i+BLOCK] for i in range(0, len(payload), BLOCK)]
    def integers(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("cancel", "muted", "get", "range", "empty"):
                    assert type(value) is bool
                elif key in ("case", "digest"):
                    assert type(value) is str
                else:
                    integers(value)
        elif isinstance(node, list):
            for value in node:
                integers(value)
        else:
            assert type(node) is int and 0 <= node <= 2**53-1

    assert type(data["revisionMs"]) is int and data["revisionMs"] == 0
    integers(data["transfers"])
    integers(data["requests"])
    integers(data["responses"])
    integers(data["residual"])
    for shot in data["captures"]:
        integers({k:v for k,v in shot.items() if k != "paused"})
    assert data["passed"] is True and data["failures"] == []
    assert data["cleared"] == ["closed", "mid-transfer", "closed"]
    assert len(data["residual"]) == 3 and all(len(z) == 5 and 0 <= z[0] < 9 and
                                             all(0 <= a <= 1 for a in z[1:]) for z in data["residual"])
    assert data["requests"] == [dict(get=True, source=1, context=4, range=True)]*3
    assert data["responses"] in ([206, 206], [206, 403, 206])
    captures = iter(data["captures"])
    results = []
    generation = last = 0
    for n, (trace, moves) in enumerate(zip(data["transfers"], MOVES, strict=True)):
        stop = n == 1
        assert trace["muted"] is True and trace["cancel"] is stop and trace["seq"] > generation
        assert trace["empty"] is stop
        assert trace["revokedBytes"] == trace["length"] == (0 if stop else len(payload))
        generation = trace["seq"]
        assert trace["deliveries"] == trace["releases"] == 1
        assert trace["status"] == (403 if stop else 206) and trace["rejected"] == int(stop)
        assert 0 < trace["opened"] <= trace["requested"]
        assert max(trace["release"], trace["resumed"], trace["response"]) < trace["finished"]
        assert trace["wiped"] == len(trace["blocks"]) == (2 if stop else len(expected))
        prev = trace["requested"]
        for i, row in enumerate(trace["blocks"]):
            assert row["offset"] == i*BLOCK and row["count"] == len(expected[i])
            assert row["digest"] == hashlib.sha256(expected[i]).hexdigest()
            assert prev <= row["begin"] < row["end"]
            prev = row["end"]
        if stop:
            assert prev <= trace["paused"] <= trace["clicked"] < trace["delivered"]
            assert trace["delivered"] <= trace["release"] < trace["resumed"]
            assert bool(trace["response"]) == (403 in data["responses"])
            assert trace["response"] == 0 or trace["response"] >= trace["clicked"]
            assert trace["lookups"] == trace["pages"] == trace["commands"] == trace["pictures"] == []
            continue
        assert trace["paused"] == trace["clicked"] == trace["resumed"] == 0
        assert prev <= trace["delivered"] <= trace["response"] < trace["release"]
        block = trace["blocks"][0]
        result = dict(firstBlockUs=block["end"]-trace["opened"], readUs=block["end"]-block["begin"],
                      responseUs=trace["response"]-trace["opened"], actions=[])
        results.append(result)
        prev = trace["delivered"]
        serial = notice = checked = 0
        first_action = trace["pages"][0][5]
        opened_ms = None
        for move, page, lookup, command, picture in zip(moves, trace["pages"], trace["lookups"],
                                                        trace["commands"], trace["pictures"], strict=True):
            label, index, position = move
            seq, number, target, ticks, pts, action, sent, callback, reply, confirmed = page
            assert all(type(v) is int for v in page+lookup)
            assert seq == generation and number == serial+1 and target == position
            assert command == [seq, number, ticks]
            serial = number
            assert last < action <= sent <= callback <= reply <= confirmed
            assert picture[:2] == [seq, target]
            before, after, center, corner, attempts = picture[2:]
            assert action <= before < after <= confirmed and sent <= after
            assert 0 <= center <= 10 and 0 <= corner <= 28 and attempts >= 1
            last = confirmed
            assert pts == w.PTS[index] and ticks == 2*(pts-w.PTS[0]) <= target
            assert target < min(1200000, 2*(w.PTS[index+1]-w.PTS[0]))
            assert lookup[:2] == [ticks, pts] and prev <= lookup[2] < lookup[3] <= trace["release"]
            # Compare elapsed intervals only. The lookup is inside the page
            # round trip. Allow 1 ms for reduced browser clock precision.
            assert lookup[3]-lookup[2] <= reply-sent+1000
            prev = lookup[3]
            image = next(captures)
            assert image["case"] == label and image["index"] == index and image["paused"] is True
            assert image["pts"] == pts and image["ticks"] == ticks and image["clip"] == image["stream"] == 0
            assert 0 <= image["preparingMs"] <= image["readyMs"] <= image["frameNoticeMs"]
            assert 0 < image["responseMs"] <= image["confirmedMs"] and 0 < image["sampleMs"] <= image["confirmedMs"]-checked+1
            marks = (image["preparingMs"], image["readyMs"], image["responseMs"])
            if opened_ms is None:
                opened_ms = marks
            assert marks == opened_ms and image["frameNoticeMs"] > notice and image["confirmedMs"] > checked
            notice, checked = image["frameNoticeMs"], image["confirmedMs"]
            # The page sets its mark just before clicking. The original
            # observer sees the frame message before our DOM check runs.
            prep = image["preparingMs"]*1000
            assert image["readyMs"]*1000 <= sent-first_action+prep+1000
            assert sent-first_action <= notice*1000+1000
            assert notice*1000 <= reply-first_action+prep+1000
            assert result["responseUs"] <= image["responseMs"]*1000+1000
            assert 0 <= image["centerError"] <= 10 and 0 <= image["markerError"] <= 28
            result["actions"].append(dict(label=label, presentationUs=sent-action, lookupUs=lookup[3]-lookup[2],
                                          visibleByUs=after-action, labelUs=reply-action, confirmedUs=confirmed-action))
    assert next(captures, None) is None
    return results


def controls(live, payload):
    """A fresh copy of this actual run for each single-field counterexample."""
    from copy import deepcopy

    failed = []
    original = verify_trace(live, payload)

    def reject(name, address, value):
        bad = deepcopy(live)
        node = bad
        for key in address[:-1]:
            node = node[key]
        key = address[-1]
        assert node[key] != value or type(node[key]) is not type(value)
        node[key] = value
        try:
            verify_trace(bad, payload)
        except (AssertionError, ValueError):
            failed.append(name)
        else:
            raise AssertionError("false acceptance: " + name)

    first, cancel, retry = live["transfers"]
    assert len(first["blocks"]) >= 3 and cancel["wiped"] == 2
    stop = ("transfers", 1)
    full = ("transfers", 0)
    for field, value in (("muted", False), ("status", 206), ("rejected", 0), ("length", 1),
                         ("wiped", 1), ("seq", first["seq"]), ("deliveries", 2), ("releases", 2),
                         ("delivered", cancel["paused"]), ("resumed", cancel["release"])):
        reject(field, stop+(field,), value)
    reject("nonempty", stop+("empty",), False)
    reject("before-click", stop+("clicked",), cancel["delivered"])
    reject("after-finish", stop+("finished",), cancel["resumed"])
    reject("retained-bytes", full+("revokedBytes",), 0)
    reject("late-release", full+("release",), first["finished"])
    reject("unrelated-revision", ("revisionMs",), 1)
    reject("wrong-response", ("captures",1,"responseMs"), 0)
    reject("stale-notice", ("captures",1,"frameNoticeMs"), live["captures"][0]["frameNoticeMs"])
    reject("string-time", full+("requested",), str(first["requested"]))
    reject("float-time", full+("requested",), float(first["requested"]))
    reject("missing-block", stop+("blocks",), cancel["blocks"][:1])
    reject("third-block", stop+("blocks",), [*cancel["blocks"], first["blocks"][2]])
    reject("late-response", ("responses",), [206,206,206])
    reject("uncleared", ("residual",1,1), 9)
    reject("cancel-timing", stop+("pages",), [first["pages"][0]])
    reject("unexpected-source", ("requests",1,"source"), 2)
    reject("reused", ("transfers",2,"seq"), cancel["seq"])
    reject("first-byte", full+("blocks",0,"offset"), 1)
    reject("old-byte", stop+("blocks",1,"digest"), first["blocks"][0]["digest"])
    reject("early-end", full+("blocks",0,"end"), first["blocks"][0]["begin"])
    reject("wrong-retry", ("transfers",2,"blocks",0,"digest"), retry["blocks"][1]["digest"])
    reject("partial", ("transfers",2,"length"), len(payload)-1)
    reject("tag-before-input", full+("pages",1,8), first["pages"][1][5]-1)
    reject("missing-opening", full+("pages",0,5), first["pages"][0][6])
    reject("late-notice", ("captures",3,"frameNoticeMs"), 10**8)
    reject("premature-reply", full+("pages",1,8), first["pages"][1][7]-1)
    reject("oversized-lookup", full+("lookups",1,2), first["lookups"][0][3])
    reject("oversized-sample", ("captures",1,"sampleMs"), live["captures"][1]["confirmedMs"])
    reject("prior-command", full+("commands",1), first["commands"][0])
    reject("serial", full+("pages",1,1), first["pages"][1][1]+10)
    reject("wrong-frame", full+("pages",1,3), first["pages"][1][3]+1)
    reject("moved-target", full+("pages",1,2), first["pages"][1][2]+1)
    reject("prior-lookup", full+("lookups",1), first["lookups"][0])
    reject("late-picture", full+("pictures",1,3), first["pages"][1][9]+1)
    reject("wrong-generation", full+("pictures",1,0), retry["seq"])
    reject("wrong-time", full+("pictures",1,2), first["pages"][1][5]-1)
    reject("wrong-pixels", full+("pictures",1,5), 29)
    reject("wrong-label", ("captures",1,"pts"), 0)
    reject("wrong-center", ("captures",1,"centerError"), 11)
    reject("boolean", full+("releases",), True)
    assert len(failed) == len(set(failed)) and verify_trace(live, payload) == original
    return failed


def run(base, package, meta, report):
    exe = w.compile_test(base, package, meta, transfer=True)
    report.update(compiler=w.sha(w.CSC), harness=w.sha(exe))
    folder = base / "private"
    work = base / "work"
    folder.mkdir()
    work.mkdir()
    with w.rl_media._tool("ffmpeg.exe", lambda: False) as ff, w.rl_media._tool("ffprobe.exe", lambda: False) as probe:
        path, rgb = w.generate(ff, probe, folder, 0, wide=True)
    report.update(sources=[w.sha(path)], pts=w.PTS)
    calibration = json.dumps([rgb], separators=(",", ":")).encode("ascii")+b"\n"
    with w.Pipe([package / "core/RallyCore.exe"], work, report["seed"]) as writer:
        assert writer.call("archive.status", {})["rev"] == 0
        writer.add(path, "reference", "added")
    before = w.snap(work)
    w.desktop(base, package, exe, calibration, report, transfer=True)
    w.check_archive(work, before, [path], report)
    initial = base / "initial.mp4"
    assert 2*BLOCK < initial.stat().st_size < 8*1024*1024
    assert initial.read_bytes() == (base / "retry.mp4").read_bytes()
    report.update(size=initial.stat().st_size, response=w.sha(initial))
    payload = initial.read_bytes()
    report["measurements"] = verify_trace(report["live"], payload)
    report["rejections"] = controls(report["live"], payload)
    with w.rl_media._tool("ffmpeg.exe", lambda: False) as ff, w.rl_media._tool("ffprobe.exe", lambda: False) as probe:
        with initial.open("rb") as stream:
            clip = w.decode(ff, probe, stream)
    assert clip.fingerprint == report["response"] and not clip.covers and clip.audio is None
    assert clip.video["time_base"] == "1/120000" and clip.video["duration_ts"] == 1200000
    assert (clip.video["width"], clip.video["height"]) == (960, 540)
    assert [f["pts"] for f in clip.frames] == [2*(x-w.PTS[0]) for x in w.PTS[:6]]


def main():
    if (sys.argv[1:] or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode
            or not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"]
            or sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error")
    marker = w.ROOT / "out/app/current"
    key = marker.read_text(encoding="ascii").strip()
    assert re.fullmatch("[a-f0-9]{12}", key)
    package = marker.parent / key
    meta = w.verify_bundle(package)
    assert meta["sources"] == w.sources()
    w.rl_media._BIN = package / "core/media"
    w.rl_files.require_local(AREA)
    with ExitStack() as stack:
        for directory in (AREA.parent, AREA):
            directory.mkdir(exist_ok=True)
            stack.enter_context(w.rl_files.pin(directory))
        base = Path(tempfile.mkdtemp(dir=AREA, prefix="transfer-"))
        print(base.name, flush=True)
        stack.enter_context(w.rl_files.pin(base))
        report = dict(build=key, manifest=w.sha(package/"bundle.json"), synthetic=True, passed=False,
                      inputs=inputs(), tools=w.rl_media._SHA, seed=[])
        start = time.monotonic()
        try:
            run(base, package, meta, report)
            w.verify_bundle(package, meta)
            assert w.sources() == meta["sources"] and inputs() == report["inputs"]
            assert marker.read_text().strip() == key and w.sha(package/"bundle.json") == report["manifest"]
            report["passed"] = True
        finally:
            report["seconds"] = round(time.monotonic()-start, 3)
            result = base / "result.json"
            with result.open("x", encoding="ascii", newline="\n") as out:
                out.write(json.dumps(report, indent=2, sort_keys=True, allow_nan=False)+"\n")
            print(w.sha(result))


if __name__ == "__main__":
    main()
