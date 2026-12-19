"""Run TEST-017B. Use only pinned synthetic media and a fresh local output folder."""
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "components"), str(ROOT / "src/core"), str(HERE), str(ROOT / "tools")]
from bundle_check import verify_bundle
import rl_media as media

PINS = {
    "ffprobe.exe": "758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb",
    "ffmpeg.exe": "0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c",
}
APPS = ROOT / "out/app"
REFERENCE = ROOT / "docs/06-测试与验收/M1-源帧定位集成.json"
REFERENCE_SHA = "0c845b14abd6d93477a0be68267df828bb086b6f127e03a39b7a2739d5bf9590"


def current():
    return (APPS / "current").read_text(encoding="ascii").removesuffix("\n")


def checked_bundle(name):
    if not re.fullmatch("[a-f0-9]{12}", name):
        raise ValueError("invalid build marker")
    bundle = APPS / name
    meta = verify_bundle(bundle)
    if any(meta["files"].get("core/media/" + key) != value for key, value in PINS.items()):
        raise ValueError("wrong media tools")
    return bundle


def baseline():
    data = REFERENCE.read_bytes()
    if hashlib.sha256(data).hexdigest() != REFERENCE_SHA:
        raise ValueError("reference changed")
    return json.loads(data)["synthetic"]


def matches(actual):
    expected = baseline()
    if type(actual) is not dict or actual.keys() != expected.keys():
        return False
    for name, row in expected.items():
        item = actual[name]
        if type(item) is not dict or type(item.get("checked")) is not list:
            return False
        if any(type(n) is not int for n in item["checked"]):
            return False
        for key in ("checked", "rgb_sha256", "frames", "source"):
            if type(item.get(key)) is not type(row[key]) or item[key] != row[key]:
                return False
    return True


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inputs():
    files = [ROOT / "src/core" / name for name in
             ("rl_media.py", "rl_wire.py", "rl_files.py", "rl_ingest.py")]
    for directory in (HERE, ROOT / "components/rl_timeline"):
        files.extend(sorted(directory.glob("*.py")))
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in files}


def run():
    if not __debug__ or PINS != media._SHA:
        raise RuntimeError("test configuration")
    package = checked_bundle(current())
    manifest = digest(package / "bundle.json")
    media._BIN = package / "core/media"
    before = inputs()
    local = ROOT / ".local/timeline"
    local.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(dir=local))
    print(output.name, flush=True)
    import test_index
    import test_reader
    test_reader.OUTPUT = output
    started = time.perf_counter()
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(m)
                               for m in (test_index, test_reader))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    stable = (before == inputs() and checked_bundle(current()) == package
              and digest(package / "bundle.json") == manifest)
    identical = matches(test_reader.EVIDENCE)
    passed = result.wasSuccessful() and not result.skipped and result.testsRun >= 17 and stable and identical
    summary = dict(passed=passed, tests=result.testsRun, skipped=len(result.skipped),
                   elapsed=round(time.perf_counter() - started, 3),
                   failed=[case.id() for case, _ in result.errors + result.failures],
                   build=package.name, manifest=manifest, inputs=before,
                   stable=stable, reference_match=identical, reference=REFERENCE_SHA,
                   tools=PINS, synthetic=test_reader.EVIDENCE)
    report = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    (output / "result.json").write_text(report, encoding="ascii", newline="\n")
    print("result", digest(output / "result.json"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(run())
