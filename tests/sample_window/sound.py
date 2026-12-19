"""Native audio and picture checks against a verified local StudioWindow build."""
from contextlib import ExitStack
import json
from pathlib import Path
import re
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import window as w
import markers
from sound_check import playback, monitor_phases, frame_link
from fixtures import decode

AREA = w.ROOT / ".local/129-sound"
CASES = ("silent", "44100", "48000")


def inputs():
    return w.inputs() | {p.relative_to(w.ROOT).as_posix(): w.sha(p) for p in (
        Path(__file__).resolve(), HERE / "AudioWindow.cs", HERE / "markers.py", HERE / "sound_check.py")}


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=w.unique)


def case(base, package, meta, mode, report):
    rate = 0 if mode == "silent" else int(mode)
    revised = rate == 48000
    report.update(mode=mode, seed=[], passed=False)
    exe = w.compile_test(base, package, meta, sound=True)
    report.update(compiler=w.sha(w.CSC), harness=w.sha(exe))
    folder = base / "private"
    folder.mkdir()
    work = base / "work"
    work.mkdir()
    audio = (rate, markers.signal(rate, 6.65 if rate == 44100 else 12)) if rate else None
    with w.rl_media._tool("ffmpeg.exe", lambda: False) as ff, w.rl_media._tool("ffprobe.exe", lambda: False) as probe:
        path, colors = w.generate(ff, probe, folder, 0, audio=audio)
    report.update(sources=[w.sha(path)])
    calibration = json.dumps([colors], separators=(",", ":")).encode("ascii") + b"\n"
    with w.Pipe([package / "core/RallyCore.exe"], work, report["seed"]) as writer:
        assert writer.call("archive.status", {})["rev"] == 0
        writer.add(path, "reference", "added")
    before = w.snap(work)
    w.desktop(base, package, exe, calibration, report, mode)
    w.check_archive(work, before, [path], report, edited=revised)
    response = base / "response.mp4"
    report.update(response=w.sha(response), size=response.stat().st_size)
    with w.rl_media._tool("ffmpeg.exe", lambda: False) as ff, w.rl_media._tool("ffprobe.exe", lambda: False) as probe:
        with path.open("rb") as f:
            source = decode(ff, probe, f)
        with response.open("rb") as f:
            clip = decode(ff, probe, f)
    assert source.fingerprint == report["sources"][0] and clip.fingerprint == report["response"]
    validate(base, report, source, clip, rate)
    report["passed"] = True


def main():
    if (sys.argv[1:] not in ([], *([x] for x in CASES)) or not __debug__ or not sys.flags.isolated
            or not sys.flags.utf8_mode or not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"]
            or sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error [silent|44100|48000]")
    marker = w.ROOT / "out/app/current"
    key = marker.read_text(encoding="ascii").strip()
    assert re.fullmatch("[a-f0-9]{12}", key)
    package = marker.parent / key
    meta = w.verify_bundle(package)
    assert meta["sources"] == w.sources()
    w.rl_media._BIN = package / "core/media"
    w.rl_files.require_local(AREA)
    with ExitStack() as stack:
        for directory in (*reversed(AREA.parents), AREA):
            if directory == Path(AREA.anchor):
                continue
            if directory in (AREA.parent, AREA):
                directory.mkdir(exist_ok=True)
            stack.enter_context(w.rl_files.pin(directory))
        root = Path(tempfile.mkdtemp(dir=AREA, prefix="audio-"))
        print(root.name, flush=True)
        stack.enter_context(w.rl_files.pin(root))
        report = dict(build=key, manifest=w.sha(package/"bundle.json"), synthetic=True, inputs=inputs(),
                      tools=w.rl_media._SHA, cases=[], passed=False)
        start = time.monotonic()
        try:
            for mode in sys.argv[1:] or CASES:
                w.verify_bundle(package, meta)
                assert w.sources() == meta["sources"] and inputs() == report["inputs"]
                current = {}
                report["cases"].append(current)
                base = root / mode
                base.mkdir()
                with w.rl_files.pin(base):
                    case(base, package, meta, mode, current)
                w.verify_bundle(package, meta)
                assert w.sources() == meta["sources"] and inputs() == report["inputs"]
                assert w.sha(package/"bundle.json") == report["manifest"] and marker.read_text().strip() == key
            report["passed"] = True
        finally:
            report.update(seconds=round(time.monotonic()-start, 3))
            p = root / "result.json"
            with p.open("x", encoding="ascii", newline="\n") as f:
                f.write(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n")
            print(w.sha(p))


def validate(base, r, source, clip, rate):
    live = r["live"]
    revised = rate == 48000
    assert live["cleared"] == (["revision"] if revised else ["closed"])
    assert (live["revisionMs"] > 0) == revised and live["responses"] == [206]
    assert len(clip.frames) == 6 and not clip.covers
    assert source.video["time_base"] == "1/60000"
    assert clip.video["time_base"] == "1/120000" and clip.video["duration_ts"] == 1200000
    assert [f["pts"] for f in clip.frames] == [2*(p - w.PTS[0]) for p in w.PTS[:6]]
    expected = [("first", 0), ("playing", 1)]
    if rate:
        expected += [("paused", 1), ("seek", 3), ("resume", 3), ("later" if revised else "tail", 4)]
    assert [(f["case"], f["index"]) for f in live["captures"]] == expected
    shots = r["timing"] = {}
    for shot in live["captures"]:
        label, index = shot["case"], shot["index"]
        assert shot["clip"] == shot["stream"] == 0 and shot["pts"] == w.PTS[index]
        assert shot["ticks"] == 2*(shot["pts"]-w.PTS[0])
        assert shot["paused"] == (label in ("first", "paused", "seek"))
        assert 0 <= shot["centerError"] <= 10 and 0 <= shot["markerError"] <= 28
        if not shot["paused"]:
            a, t, b, u = read(base / ("frame-" + label + ".json"))
            assert 0 <= a < b and (w.PTS[index]-w.PTS[0])/60000 <= t < u < (w.PTS[index+1]-w.PTS[0])/60000
            shots[label] = [a, t, b, u]
    if not rate:
        assert clip.audio is source.audio is None and not clip.pcm and not source.pcm
        return
    for stream in (clip, source):
        assert int(stream.audio["sample_rate"]) == rate and stream.audio["channels"] == 2
        assert stream.blocks[0]["pts"] == 0
    counts = r["pcmFrames"] = [len(s.pcm)//2 for s in (source,clip)]
    if revised:
        assert counts[0] >= 12*rate and 10*rate <= counts[1] < 10*rate+1024
    else:
        assert 6.64*rate < counts[0] < 6.69*rate and 6.44*rate < counts[1] < 6.52*rate
    phases = ["initial", "playing", "paused", "held", "resume", "stopped"]
    if not revised:
        phases.append("tail")
    observed = {name:read(base / ("levels-"+name+".json")) for name in phases}
    r["levels"] = monitor_phases(observed, rate)
    audio = r["audio"] = {}
    next_row = 0
    for name, label, start in (("first","playing",0), ("second","resume",5)):
        rows = read(base / ("track-"+name+".json"))
        assert read(base / ("count-"+name+".json")) == [next_row+len(rows),len(rows)]
        assert rows[0][0] == next_row
        next_row += len(rows)
        block = rows[0][4]
        total = len(rows)*block
        assert start <= rows[0][2] < start+.045 and rows[-1][2] > start+1.2
        for i, row in enumerate(rows):
            # Presentation callbacks are batched and arrive with some prefetch.
            assert -.10 < row[2]-start-i*block/rate < .045
        previous, following = ("initial","paused") if start == 0 else ("held","stopped")
        assert observed[previous][-1][1] < rows[0][1] < observed[label][0][1]
        assert observed[label][-1][1] <= rows[-1][1]+60 < observed[following][0][1]
        # The early ending is determined by the track edit, not by where
        # silence happens to begin in the measurement.
        valid = total
        if not revised and start:
            assert source.audio["duration_ts"] == round(6.65*rate)
            assert clip.audio["duration_ts"] == round(6.45*rate)
            valid = clip.audio["duration_ts"]-start*rate
            assert total-valid >= rate//2
            assert observed["tail"][0][1] > shots["tail"][2]
        elif revised:
            assert clip.audio["duration_ts"] == 10*rate
        audio[name] = dict(block=block, received=len(rows), signal=valid, silence=total-valid)
        for kind, pcm, offset in (("source",source.pcm,rate//5), ("response",clip.pcm,0)):
            found = playback(rows,pcm.tobytes(),rate,start*rate+offset,valid=valid)
            audio[name][kind] = found
            assert all(c["source"] == start*rate+offset for c in found["channels"])
        errors = audio[name]["frameOffsetsMs"] = {}
        for shot in live["captures"]:
            case = shot["case"]
            if shot["paused"] or (case == "playing") != (start == 0):
                continue
            index = shot["index"]
            lo, hi = [(w.PTS[i]-w.PTS[0])/60000 for i in (index,index+1)]
            errors[case] = frame_link(rows, shots[case], start, lo, hi)
            if case == "tail":
                assert shots[case][1] > 6.45 and shots[case][3] < start + total/rate
            else:
                assert shots[case][3] < start+valid/rate


if __name__ == "__main__":
    main()
