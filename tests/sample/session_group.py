"""109B3b. Run one unmodified 017K test class against the pinned 109B3a bundle."""
from contextlib import ExitStack
from importlib import import_module
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests/session"), str(ROOT / "tests/timeline")]
import check as fixture
import rl_files as files
import rl_media as media


AREA = ROOT / ".local/109b3b-session"
BUILD = "f963feef096f"
MANIFEST = "33af72d0ba41ee031a807d224c9077cd17cf99ade3faf8040fcee0391f8ddb95"
GROUPS = {
    "test_session": ("SessionTests", 11),
    "test_media": ("SessionMedia", 4),
    "test_tools": ("ToolChecks", 15),
}


def inputs(module):
    paths = (Path(__file__).resolve(), ROOT / "tools/bundle_check.py",
             ROOT / "components/rl_timeline/__init__.py", ROOT / "components/rl_sample.py")
    return module.inputs() | {p.relative_to(ROOT).as_posix(): fixture.digest(p) for p in paths}


def checked_bundle():
    if (fixture.current() != BUILD or media._SHA != fixture.PINS
            or fixture.PINS.keys() != {"ffprobe.exe", "ffmpeg.exe"}):
        raise ValueError("session regression configuration")
    package = fixture.checked_bundle(BUILD)
    if fixture.digest(package / "bundle.json") != MANIFEST:
        raise ValueError("session regression manifest")
    return package


def main():
    flags = sys.flags
    if (not __debug__ or not flags.isolated or not flags.dont_write_bytecode or not flags.utf8_mode
            or sys.warnoptions != ["error"] or sys.version_info != (3, 12, 14, "final", 0)
            or sys.maxsize != 2**63 - 1):
        raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error")
    if len(sys.argv) != 2 or sys.argv[1] not in GROUPS:
        raise SystemExit("expected one of test_session, test_media, test_tools")
    group = sys.argv[1]
    class_name, expected = GROUPS[group]
    module = import_module(group)
    case = getattr(module, class_name)
    if group == "test_media" and fixture.digest(module.ARCHIVE) != module.REFERENCE:
        raise ValueError("017H reference changed")
    names = unittest.defaultTestLoader.getTestCaseNames(case)
    if len(names) != expected:
        raise ValueError("017K test count changed")

    files.require_local(AREA)
    with ExitStack() as stack:
        for path in (*reversed(AREA.parents), AREA):
            if path == Path(AREA.anchor):
                continue
            if path in (AREA.parent, AREA):
                path.mkdir(exist_ok=True)
            stack.enter_context(files.pin(path))
        package = checked_bundle()
        media._BIN = package / "core/media"
        before = inputs(module)
        folder = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(files.pin(folder))
        print(folder.name, flush=True)
        if group == "test_tools":
            case.folder = folder
        else:
            module.OUTPUT = folder
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(case)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        stable = (checked_bundle() == package and media._BIN == package / "core/media"
                  and before == inputs(module))
        residue = len(list(folder.iterdir()))
        cases = module.EVIDENCE if group == "test_session" else module.CASES
        passed = (result.wasSuccessful() and not result.skipped and not result.expectedFailures
                  and result.testsRun == expected and stable and residue == 0)
        report = dict(group=group, build=BUILD, manifest=MANIFEST, inputs=before, stable=stable,
                      tools=fixture.PINS, tests=result.testsRun, skipped=len(result.skipped),
                      failed=[test.id() for test, _ in result.errors + result.failures],
                      cases=cases, residue=residue)
        if group == "test_media":
            report["rejected"] = module.REJECTED
            passed = (passed and set(cases) == {"g02", "g04", "g05", "g06", "audio_first", "open_gop"}
                      and set(module.REJECTED) == {"duration", "multi", "non_square", "tail", "offset"})
        elif group == "test_tools":
            passed = passed and set(cases) == {"video", *names}
        report["passed"] = passed
        record = folder / "result.json"
        with record.open("x", encoding="ascii", newline="\n") as handle:
            handle.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print("result", fixture.digest(record), flush=True)
        return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
