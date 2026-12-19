"""Run TEST-017B. Use only pinned synthetic media and a fresh local output folder."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "components"), str(ROOT / "src/core"), str(HERE)]
import rl_media as media

PINS = {
    "ffprobe.exe": "758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb",
    "ffmpeg.exe": "0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c",
}
media._BIN = ROOT / "out/app/114ee95d6966/core/media"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run():
    if not __debug__ or PINS != media._SHA:
        raise RuntimeError("test configuration")
    for name, expected in PINS.items():
        if digest(media._BIN / name) != expected:
            raise RuntimeError("tool changed")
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
    passed = result.wasSuccessful() and not result.skipped and result.testsRun > 0
    summary = dict(passed=passed, tests=result.testsRun, skipped=len(result.skipped),
                   elapsed=round(time.perf_counter() - started, 3),
                   failed=[case.id() for case, _ in result.errors + result.failures],
                   inputs={p.relative_to(ROOT).as_posix(): digest(p)
                           for d in (HERE, ROOT / "components/rl_timeline")
                           for p in sorted(d.glob("*.py"))},
                   tools=PINS, synthetic=test_reader.EVIDENCE)
    report = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    (output / "result.json").write_text(report, encoding="ascii", newline="\n")
    print("result", digest(output / "result.json"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(run())
