"""TEST-018B b07. Execute 018A regressions and measure raw-row training overlaps."""
from contextlib import ExitStack
from fractions import Fraction
import io
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns
import tracemalloc
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check
from check import ROOT, require, digest, write, encoded, rl_files
import test_truth
import test_score
from tools.rl_evaluation import pairing, score, truth


AREA = ROOT / ".local/018b"
BASE = "docs/06-测试与验收/018A-事件配对集成.json"
BASE_SHA = "e2a2b0cc38500edeec833eff6223be0a0b85fa3d5abcca9243b96751cc18c8cb"
# Retain the signed 018A baseline. Only the missing-field fix and its
# regression may differ, pending new independent review alongside 018B.
PATCH_122 = {
    "tools/rl_evaluation/assign.py": "a117b3f10dec191cf43983c9076cf4ef6b71e62d7bab72f187fd333704bbf9c6",
    "tools/rl_evaluation/pairing.py": "e9419f2e81147010bad4341b20e38a4f7373b2b2108e20ec6cfeec0fd9c2573e",
    "tests/evaluation/test_pairing.py": "e37da732b9c4ef8a10d6478c11444d80f57a10b0fc94fa6c179b5f4026e4b5e0",
}
SOURCES = {
    "tools/rl_evaluation/truth.py": truth,
    "tools/rl_evaluation/score.py": score,
    "tests/evaluation/test_truth.py": test_truth,
    "tests/evaluation/test_score.py": test_score,
    "tests/evaluation/check_score.py": sys.modules[__name__],
}


def baseline():
    body = rl_files.read(ROOT / BASE, 1 << 20)
    require(digest(body) == BASE_SHA, "018A reference")
    return json.loads(body)["result"]


def inputs():
    values = check.sources()
    require(values == baseline()["inputs"] | PATCH_122, "regression inputs")
    for name, module in SOURCES.items():
        path = ROOT / name
        require(Path(module.__file__).resolve() == path, "wrong module")
        body = rl_files.read(path, 1 << 20)
        compile(body, name, "exec")
        values[name] = digest(body)
    return values | {BASE: BASE_SHA}


def regress(folder, record):
    previous = record["regression"] = {}
    check.units(folder, previous)
    additions = {"test_pairing.Pairing.test_p06_missing_slots"}
    require(set(previous["tests"]) == set(baseline()["tests"]) | additions
            and previous["run"] == 35, "018A coverage")
    check.scale(previous)
    require(previous["log"] == digest(rl_files.read(folder / "tests.txt", 1 << 20)), "regression log")


def units(folder, record):
    suite = unittest.TestSuite()
    names = []
    for module in (test_truth, test_score):
        part = unittest.defaultTestLoader.loadTestsFromModule(module)
        require(part.countTestCases() > 0, "no tests")
        for group in part:
            names.extend(test.id() for test in group)
        suite.addTests(part)
    require(len(names) == len(set(names)), "duplicate tests")
    log = io.StringIO()
    result = unittest.TextTestRunner(verbosity=2, stream=log).run(suite)
    record.update(tests=names, run=result.testsRun, skipped=len(result.skipped),
                  failures=len(result.failures), errors=len(result.errors),
                  log=write(folder / "score.txt", log.getvalue().encode()))
    require(result.wasSuccessful() and result.testsRun == len(names) and not result.skipped
            and not result.expectedFailures and not result.unexpectedSuccesses, "unit tests")


def scale(record):
    key = "a" * 64
    count = 50000
    axis = pairing.Axis(key, 0, -30, Fraction(1, 60000), count * 60 - 30)
    sources = [truth.Source(axis, "rec", "gym", "validation", ())]
    times = [pairing.Time(ms=i) for i in range(count + 1)]
    scenes = [truth.Scene(key, times[i], times[i + 1], "rest" if i % 2 else "training")
              for i in range(count)]
    # Every raw row overlaps 25,000 nonadjacent intervals. Expanding the
    # Cartesian product would create 1.25 billion references.
    rows = [pairing.Rally("p" + str(i), key, "unknown", "unknown", times[0], times[-1], "A")
            for i in range(count)]
    record["scale"] = []
    previous = None
    for reverse in (False, True):
        groups, points = (scenes[::-1], rows[::-1]) if reverse else (scenes, rows)
        tracemalloc.start()
        try:
            start = perf_counter_ns()
            result = score.evaluate(sources, groups, [], [], points)
            elapsed = perf_counter_ns() - start
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        counts = result.total.counts
        require(counts == pairing.Counts("rally", 0, 0, count, 0, count, 0, 0, 0, 0)
                and counts.extra == count and result.total == result.unassigned
                and result.total.accuracy_met is False and result.total.recall_met is None
                and result.total.coverage_met is None and result.total.f1 == 0, "unexpected counts")
        require(set(result.shortfalls) == {"games", "singles", "doubles"}
                and not result.disputed and len(result.training_errors) == count, "shortfalls")
        (source, ranges), = result.training
        require(type(result.training_seconds) is Fraction and result.training_seconds == Fraction(25),
                "training duration")
        require(source == key and len(ranges) == count // 2, "training counts")
        for i, span in enumerate(ranges):
            require(span == (Fraction(2 * i, 1000), Fraction(2 * i + 1, 1000)), "training range")
        for i, issue in enumerate(result.training_errors):
            require(issue.row == i and issue.id == points[i].id and issue.source == key
                    and issue.start == 0 and issue.end == 50
                    and issue.first == 0 and issue.stop == count // 2, "training overlap")
        require(previous is None or previous == result.events, "permutation")
        previous = result.events
        require(elapsed > 0 and peak > 0, "measurement")
        record["scale"].append(dict(reverse=reverse, predictions=counts.predictions,
                                    training=len(ranges), training_seconds=str(result.training_seconds),
                                    errors=len(result.training_errors),
                                    extra=counts.extra, outputs=counts.outputs,
                                    elapsed_ns=elapsed, python_peak_bytes=peak))


def main():
    require(__debug__ and len(sys.argv) == 1 and ROOT == Path.cwd() and sys.flags.isolated
            and sys.flags.utf8_mode and sys.dont_write_bytecode, "runtime")
    rl_files.require_local(AREA)
    with ExitStack() as stack:
        for path in (*reversed(AREA.parents), AREA):
            if path == Path(AREA.anchor):
                continue
            if path in (AREA.parent, AREA):
                path.mkdir(exist_ok=True)
            stack.enter_context(rl_files.pin(path))
        folder = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(rl_files.pin(folder))
        print(folder.name, flush=True)
        record = dict(task="018B", synthetic=True, passed=False, python=sys.version.split()[0])
        try:
            record["inputs"] = inputs()
            units(folder, record)
            regress(folder, record)
            scale(record)
            require(record["inputs"] == inputs(), "source changed")
            require(record["log"] == digest(rl_files.read(folder / "score.txt", 1 << 20))
                    and record["regression"]["log"] == digest(rl_files.read(folder / "tests.txt", 1 << 20)),
                    "log changed")
            record["passed"] = True
        except Exception as error:
            record["failure"] = type(error).__name__
            raise
        finally:
            print("result", write(folder / "result.json", encoded(record)), flush=True)


if __name__ == "__main__":
    main()
