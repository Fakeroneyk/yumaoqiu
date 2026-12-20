"""Exercise per-clip manual checks with the packaged host, a writer and a reader."""
from contextlib import ExitStack
import json
from pathlib import Path
import re
import sys
import tempfile
import time

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import window as w


AREA = w.ROOT / ".local/142-window"
CHECKS = [
    "empty", "four", "undo", "cancel-leave", "retain", "same-clip", "discard",
    "held-tail", "second-clip", "read-only", "invalidated", "new-revision",
    "native-cancel", "privacy", "native-discard",
]


def inputs():
    files = (Path(__file__).resolve(), HERE / "QualityWindow.cs")
    return w.inputs() | {p.relative_to(w.ROOT).as_posix(): w.sha(p) for p in files}


MOVES = (0, 18, 42, 25, -8, 10, 32, 12)


def features(i, cropped):
    """Shirts or empty space, near shoe area, court boundaries and lateral motion."""
    shift = (8 if i % 2 else -8) if cropped else 0
    near, far = 110+MOVES[i]+shift, 195-MOVES[i]+shift
    return [(near, 169 if cropped else 127), (far, 39), (near-4, 143),
            (66, 73), (94, 73), (257, 73), (11, 73)]


def chart(index, cropped):
    """Diagnostic drawing only. Alternating shirts and a moving court give known manual cues."""
    canvas = np.empty((180, 320, 3), dtype=np.uint8)
    canvas[:] = [31, 53, 59]
    shift = (8 if index % 2 else -8) if cropped else 0
    line = [242, 250, 228]
    left, right = (14, 352) if cropped else (72, 248)
    bottom = 198 if cropped else 167
    canvas[12:bottom, left:right] = [28, 126, 92]
    for y in (12, 28, 66, 115, 152, bottom-2):
        canvas[y:y+2, left:right] = line
    for x in (left, left+10, right-12, right-2):
        canvas[12:bottom, x:x+2] = line
    canvas[12:67, 159:161] = line
    canvas[115:bottom, 159:161] = line
    canvas[83:88, max(0, left-6):right+6] = [187, 223, 230]

    def player(x, y, color):
        canvas[y-26:y-20, x-3:x+3] = [246, 193, 136]
        canvas[y-19:y-9, x-6:x+6] = color
        for leg in (-4, 3):
            canvas[y-9:y, x+leg:x+leg+2] = [11, 28, 50]
            canvas[y:y+6, x+leg-3:x+leg+4] = line

    colors = ([242, 132, 36], [69, 171, 255])
    dx = MOVES[index]
    if cropped or index != 5:
        player(195-dx, 53, colors[int(index >= 4)])
        player(110+dx, 184 if cropped else 141, colors[int(index < 4)])
    if cropped:
        # The foreground board covers the far player. The near shoes and
        # outer boundary are out of frame. Later frames simulate glare.
        if index < 4:
            canvas[19:60, 134:214] = [30, 40, 49]
        else:
            # Wash out the far court. This is an exposure control, not a camera model.
            canvas[8:66, 115:231] = 220 + canvas[8:66, 115:231]//8
    canvas = np.roll(canvas, shift, axis=1)
    canvas[80:100, 150:170] = 24 + 29*index
    colors = [[223, 56, 28], [56, 221, 38], [53, 57, 221], [244, 216, 64]]
    if cropped:
        colors.reverse()
    for (x, y), color in zip(w.MARKS[1:], colors, strict=True):
        canvas[y-10:y+10, x-12:x+12] = color
    return canvas


def generate(ff, probe, folder, cropped):
    path = folder / ("second.mp4" if cropped else "first.mp4")
    raw = path.with_suffix(".rgb")
    with raw.open("xb") as out:
        for n in range(8):
            out.write(chart(n, cropped).tobytes())
    expr = str(w.PTS[-1])
    for n in reversed(range(7)):
        expr = f"if(eq(N,{n}),{w.PTS[n]},{expr})"
    w._encode(ff, folder, "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", "320x180",
              "-framerate", "2", "-i", raw.name, "-vf", f"setsar=1,settb=1/60000,setpts='{expr}'",
              "-enc_time_base:v", "1/60000", "-fps_mode", "passthrough", "-c:v", "libx264",
              "-threads:v", "2", "-bf", "0", "-crf", "12", "-pix_fmt", "yuv420p",
              "-movie_timescale", "60000", "-video_track_timescale", "60000", path)
    with path.open("rb") as stream:
        clip = w.decode(ff, probe, stream)
    assert clip.fingerprint == w.sha(path) and not clip.covers and clip.audio is None
    assert clip.video["time_base"] == "1/60000" and [f["pts"] for f in clip.frames] == w.PTS
    assert clip.frames[-1]["duration"] == 30000
    rows = []
    for i, frame in enumerate(clip.rgb):
        rgb = np.frombuffer(frame, dtype=np.uint8).reshape(180, 320, 3)
        # Check the diagnostic marks as well as the court outside the marks.
        error = np.abs(rgb.astype(np.int16)-chart(i, cropped))
        assert np.mean(error) < 12 and max(error[y, x].max() for x, y in w.MARKS) <= 10
        row = [w.PTS[i], *(int(c) for x, y in w.MARKS for c in rgb[y, x])]
        for x, y in features(i, cropped):
            assert max(error[y, x]) <= 26
            row.extend([x, y, *(int(c) for c in rgb[y, x])])
        rows.append(row)
    return path, rows


def verify(live):
    assert live["quality"] == CHECKS and live["passed"] is True and live["failures"] == []
    assert type(live["revisionMs"]) is int
    assert all(type(code) is int and code in (200, 206) for code in live["responses"])
    for request in live["requests"]:
        assert request["get"] is True and type(request["source"]) is int and request["source"] == 1
        assert type(request["range"]) is bool and type(request["context"]) is int and request["context"] == 4
    assert live["cleared"] == ["closed"]*4+["revision", "closed"]
    assert len(live["requests"]) == len(live["responses"]) == 6
    assert [206 if r["range"] else 200 for r in live["requests"]] == live["responses"]
    assert len(live["residual"]) == 6
    for patch in live["residual"]:
        assert len(patch) == 5 and all(type(x) is int for x in patch)
        assert 0 <= patch[0] < 9 and all(0 <= x <= 1 for x in patch[1:])
    assert 0 < live["revisionMs"] < 6000
    cases = [("first", 0, 0), ("playing", 0, 1), ("switch", 0, 4), ("vacant", 0, 5),
             ("again", 0, 0), ("single", 1, 7), ("cropped", 1, 0), ("moving", 1, 1),
             ("glare", 1, 4), ("reader", 0, 0), ("renewed", 0, 0), ("after-cancel", 0, 3)]
    for a, b in zip(live["captures"], live["captures"][1:]):
        if b["case"] in ("playing", "switch", "vacant", "moving", "glare", "after-cancel"):
            assert all(b[k] == a[k] for k in ("preparingMs", "readyMs", "responseMs"))
            assert b["frameNoticeMs"] > a["frameNoticeMs"] and b["confirmedMs"] > a["confirmedMs"]
            assert b["sampleMs"] <= b["confirmedMs"]-a["confirmedMs"]+1
    for errors in live["courtErrors"]:
        assert len(errors) == 7 and all(type(x) is int and 0 <= x <= 42 for x in errors)
    assert len(live["courtErrors"]) == len(cases)
    for row, (label, clip, index) in zip(live["captures"], cases, strict=True):
        assert all(type(v) is int for k, v in row.items() if k not in ("case", "paused"))
        assert 0 <= row["preparingMs"] <= row["readyMs"] <= row["frameNoticeMs"]
        assert 0 < row["sampleMs"] <= row["confirmedMs"]
        assert (row["case"], row["clip"], row["index"]) == (label, clip, index)
        assert row["stream"] == 0 and row["pts"] == w.PTS[index]
        assert row["ticks"] == (0 if index == 7 else 2*(w.PTS[index]-w.PTS[0]))
        assert row["paused"] is (label not in ("playing", "moving"))
        assert 0 <= row["centerError"] <= 10 and 0 <= row["markerError"] <= 28
        assert 0 < row["responseMs"] <= row["confirmedMs"]


def run(base, package, meta, report):
    exe = w.compile_test(base, package, meta, quality=True)
    report.update(compiler=w.sha(w.CSC), harness=w.sha(exe))
    folder, work = base / "private", base / "work"
    folder.mkdir()
    work.mkdir()
    with w.rl_media._tool("ffmpeg.exe", lambda: False) as ff, w.rl_media._tool("ffprobe.exe", lambda: False) as probe:
        clips, reference = zip(*(generate(ff, probe, folder, i) for i in (False, True)), strict=True)
    calibration = json.dumps(reference, separators=(",", ":")).encode("ascii")+b"\n"
    report.update(sources=[w.sha(path) for path in clips], pts=w.PTS, calibration=w.sha256(calibration).hexdigest())
    with w.Pipe([package / "core/RallyCore.exe"], work, report["seed"]) as writer:
        assert writer.call("archive.status", {})["rev"] == 0
        for path, mode in zip(clips, ("reference", "managed"), strict=True):
            writer.add(path, mode, "added")
    before = w.snap(work)
    w.desktop(base, package, exe, calibration, report)
    verify(report["live"])
    # Only the explicit pre-existing recording-label action may increment the revision.
    w.check_archive(work, before, clips, report, edited=True)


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
        base = Path(tempfile.mkdtemp(dir=AREA, prefix="quality-"))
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
