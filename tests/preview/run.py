"""Run TEST-017D d01-d05 on local, verified synthetic inputs only."""
import json
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "tests/timeline"), str(HERE)]
import check as timeline
import rl_media as media


def inputs():
    files = [ROOT / "tools/bundle_check.py"]
    for folder in (HERE, ROOT / "components/rl_preview"):
        files.extend(sorted(folder.glob("*.py")))
    return timeline.inputs() | {p.relative_to(ROOT).as_posix(): timeline.digest(p) for p in files}


def complete(evidence):
    if type(evidence) is not dict or set(evidence) != {"a", "vfr", "hevc"}:
        return False
    for name, window in (("a", (17, 136)), ("vfr", (0, 104)), ("hevc", (60, 179))):
        row = evidence[name]
        if type(row) is not dict:
            return False
        for key in ("source", "preview", "stats_sha256", "source_rgb_sha256", "preview_rgb_sha256"):
            if type(row.get(key)) is not str or not re.fullmatch("[a-f0-9]{64}", row[key]):
                return False
        if any(type(row.get(k)) is not int for k in ("first", "last", "frames")):
            return False
        first, last = window
        if (row["first"], row["last"]) != window or row["frames"] != last - first + 1:
            return False
        checked = row.get("checked")
        if (type(checked) is not list or any(type(i) is not int for i in checked)
                or checked != [first, first + row["frames"] // 2, last]):
            return False
        if type(row.get("rejected")) is not int or row["rejected"] != 2:
            return False
        duration = "3003/1000" if name == "vfr" else "1001/500"
        if (row.get("duration") != duration or row.get("source_tb") != "1/60000"
                or row.get("preview_tb") != "1/120000" or row["source"] == row["preview"]):
            return False
    return True


def run():
    if not __debug__ or timeline.PINS != media._SHA:
        raise RuntimeError("test configuration")
    package = timeline.checked_bundle(timeline.current())
    manifest = timeline.digest(package / "bundle.json")
    media._BIN = package / "core/media"
    before = inputs()
    base = ROOT / ".local/preview-tests"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base))
    print(folder.name, flush=True)
    import test_mapping
    import test_media
    test_media.OUTPUT = folder
    start = time.perf_counter()
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(module)
                               for module in (test_mapping, test_media))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    stable = (before == inputs() and timeline.checked_bundle(timeline.current()) == package
              and timeline.digest(package / "bundle.json") == manifest)
    passed = (result.wasSuccessful() and not result.skipped and result.testsRun >= 9
              and stable and complete(test_media.EVIDENCE))
    summary = dict(passed=passed, tests=result.testsRun, skipped=len(result.skipped),
                   elapsed=round(time.perf_counter() - start, 3),
                   failed=[case.id() for case, _ in result.errors + result.failures],
                   build=package.name, manifest=manifest, inputs=before, stable=stable,
                   tools=timeline.PINS, synthetic=test_media.EVIDENCE)
    record = folder / "result.json"
    record.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="ascii", newline="\n")
    print("result", timeline.digest(record))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(run())
