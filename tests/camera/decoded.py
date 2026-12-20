"""d11a integration with verified synthetic fixtures and real source-frame readers."""
from contextlib import ExitStack
from dataclasses import replace
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "tests/timeline"), str(HERE)]
import check as timeline
import test_index
import test_reader
import rl_files as files
from rl_camera.calibration import Calibration, project, refusals
from rl_camera.intervals import Evidence, Level, Opinion, Span, partition
from rl_timeline.reader import open_video
from test_calibration import ACTIVE, PLANE, POINT


FIXTURES = "614cf24f83f9a0384efb3bbe0f9663f3b82b054ae9ee11987050581ed1e8eaec"


def fixtures(stack):
    # Parse only the exact bytes that matched the pinned synthetic manifest.
    stack.enter_context(files.pin(test_reader.BASE))
    for folder in sorted(test_reader.BASE.iterdir()):
        if not re.fullmatch(r"EXP-011-[a-z0-9_]{8}", folder.name):
            continue
        with ExitStack() as pins:
            pins.enter_context(files.pin(folder))
            try:
                handle = pins.enter_context(files._file(folder / "verified.json"))
            except FileNotFoundError:
                continue
            data = handle.read(1_048_577)
            if hashlib.sha256(data).hexdigest() == FIXTURES:
                stack.enter_context(pins.pop_all())
                return folder, json.loads(data)
    raise RuntimeError("missing pinned EXP-011 fixtures")


def fixture_path(folder, relative):
    name = Path(relative)
    if (name.anchor or len(name.parts) != 2 or name.as_posix() != relative
            or ":" in relative or ".." in name.parts or name.suffix != ".mp4"):
        raise ValueError("invalid synthetic fixture")
    return folder / name


def sources():
    result = timeline.inputs()
    files = [*(ROOT / "components/rl_camera").glob("*.py"), *HERE.glob("*.py"),
             ROOT / "tools/bundle_check.py"]
    result.update({p.relative_to(ROOT).as_posix(): timeline.digest(p) for p in files})
    return result


def exercise(index, frames, pts):
    n, middle = len(index), len(index) // 2
    first, change, last = (f.key for f in frames)
    whole = Span.frames(index, 0, n)
    before = Span.frames(index, 0, middle)
    after = Span.frames(index, middle, n)
    across = Span.frames(index, middle - 1, middle + 1)
    base = Evidence((whole,), (whole,))
    current = replace(ACTIVE, rotation=0)
    old = Calibration(current, whole, whole, (first,), PLANE)
    stable = partition(index, base)
    assert not refusals(stable, whole, old, current)
    assert project(stable, last, old, current, "foot", POINT) == POINT

    # Feed an explicit decision. We are not classifying the test pattern.
    cut = Opinion("example", whole, Level.MANUAL, change, "cut")
    chart = partition(index, replace(base, opinions=(cut,)))
    assert [s.span for s in chart.sections] == [before, after]
    assert chart.at(change).cuts == ("cut",)
    assert chart.at(first).ticks == pts[middle] - pts[0]
    assert chart.scanned_ticks == sum(s.ticks for s in chart.sections) == 180180
    assert "recheck" in refusals(chart, before, old, current)
    left = replace(old, verified=before)
    updated = replace(current, camera="cam-02", revision="map-02")
    right = Calibration(updated, whole, after, (last,), PLANE)
    assert not refusals(chart, before, left, current)
    assert not refusals(chart, after, right, updated)
    assert project(chart, first, left, current, "foot", POINT) == POINT
    for frame in (change, last):
        assert project(chart, frame, left, current, "foot", POINT) is None
        assert project(chart, frame, right, updated, "foot", POINT) == POINT
        assert project(chart, frame, right, current, "foot", POINT) is None
    for calibration in (left, right):
        assert "boundary" in refusals(chart, across, calibration, calibration.binding)
    missing = partition(index, replace(base, scans=(before, Span.frames(index, middle + 1, n))))
    ticks = pts[middle + 1] - pts[middle]
    assert missing.at(change).blocked == ("unscanned",)
    assert missing.at(change).ticks == ticks == 180180 - missing.scanned_ticks
    assert project(missing, last, left, current, "foot", POINT) is None
    assert not refusals(stable, whole, old, current)
    return dict(cut=middle, cut_pts=change.pts, gap_ticks=ticks,
                section_ticks=[s.ticks for s in chart.sections])


def decoded(path, row, ref):
    pts = row["pts"]
    assert row["sha256"] == ref["source"]
    picks = [0, len(pts) // 2, len(pts) - 1]
    assert picks == ref["checked"] and len(pts) == ref["frames"]
    with test_reader.locked(path) as source:
        assert hashlib.file_digest(source, "sha256").hexdigest() == ref["source"]
        source.seek(0)
        control = test_reader.sequential(source, picks, 320 * 180 * 3)
        with open_video(source, ref["source"], test_reader.never) as video:
            index = video.index
            assert index.fingerprint == ref["source"] and type(index.stream) is int and index.stream == 0
            assert [index.key_at(i).pts for i in range(len(index))] == pts
            assert index.time_base == Fraction(row["timebase"]) == Fraction(1, 60000)
            assert index.duration == 180180 * index.time_base
            frames = [video.read(index.key_at(i)) for i in picks]
            for i, frame in zip(picks, frames, strict=True):
                assert (frame.key, frame.width, frame.height) == (index.key_at(i), 320, 180)
                assert frame.rgb24 == control[i]
            rgb = hashlib.sha256(b"".join(f.rgb24 for f in frames)).hexdigest()
            assert rgb == ref["rgb_sha256"]
            result = exercise(index, frames, pts)
        source.seek(0)
        assert hashlib.file_digest(source, "sha256").hexdigest() == ref["source"]
    return dict(result, frames=len(pts), checked=picks, rgb_sha256=rgb, source=ref["source"])


def run(stack):
    if not __debug__ or not sys.flags.isolated or timeline.PINS != timeline.media._SHA:
        raise RuntimeError("use isolated Python with assertions and pinned tools")
    package = timeline.checked_bundle(timeline.current())
    manifest = timeline.digest(package / "bundle.json")
    timeline.media._BIN = package / "core/media"
    before = sources()
    reference = timeline.baseline()
    local = ROOT / ".local/camera"
    files.require_local(local)
    for folder in reversed(local.parents):
        if folder != Path(local.anchor):
            stack.enter_context(files.pin(folder))
    base, data = fixtures(stack)
    local.mkdir(exist_ok=True)
    stack.enter_context(files.pin(local))
    output = Path(tempfile.mkdtemp(dir=local))
    stack.enter_context(files.pin(output))
    print(output.name, flush=True)
    suite = unittest.TestSuite([unittest.defaultTestLoader.discover(str(HERE)),
                                unittest.defaultTestLoader.loadTestsFromModule(test_index)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or result.skipped or result.testsRun < 38:
        raise RuntimeError("camera or timeline regression")
    cases = {}
    for name in ("a", "vfr", "hevc"):
        row = data["cases"][name]
        cases[name] = decoded(fixture_path(base, row["path"]), row, reference[name])
        print(name, cases[name]["section_ticks"], cases[name]["gap_ticks"], flush=True)
    assert timeline.digest(base / "verified.json") == FIXTURES and timeline.baseline() == reference
    assert timeline.checked_bundle(timeline.current()) == package
    assert timeline.digest(package / "bundle.json") == manifest and sources() == before
    record = dict(build=package.name, manifest=manifest, inputs=before, fixtures=FIXTURES,
                  reference=timeline.REFERENCE_SHA, tools=timeline.PINS, cases=cases,
                  tests=result.testsRun, skipped=len(result.skipped))
    report = output / "result.json"
    content = (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("ascii")
    with report.open("xb") as stream:
        stream.write(content)
    assert files.read(report, len(content)) == content
    print("report", hashlib.sha256(content).hexdigest())


if __name__ == "__main__":
    with ExitStack() as stack:
        run(stack)
