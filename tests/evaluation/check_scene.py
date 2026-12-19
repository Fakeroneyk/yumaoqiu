"""TEST-018C. Recheck the signed evaluation inputs and exercise a dense scene timeline."""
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
import check_score as prior
from check import ROOT, digest, encoded, require, rl_files, write
import test_scene
from tools.rl_evaluation import pairing, scene, truth


AREA = ROOT / ".local/018c"
BASE = "docs/06-测试与验收/018B-核前比赛分报集成.json"
BASE_SHA = "8e4687376789e6acd2d62da89d0f8b598f191b434123c2cbf90d7e57c24a9a39"
SOURCES = {"tools/rl_evaluation/scene.py": scene,
           "tests/evaluation/test_scene.py": test_scene,
           "tests/evaluation/check_scene.py": sys.modules[__name__]}


def baseline():
    data = rl_files.read(ROOT / BASE, 1 << 20)
    require(digest(data) == BASE_SHA, "018B reference")
    return json.loads(data)["result"]


def inputs():
    values = prior.inputs()
    require(values == baseline()["inputs"], "018B changed")
    for name, module in SOURCES.items():
        path = ROOT / name
        require(Path(module.__file__).resolve() == path, "wrong module")
        body = rl_files.read(path, 1 << 20)
        compile(body, name, "exec")
        values[name] = digest(body)
    return values | {BASE: BASE_SHA}


def units(folder, record):
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_scene)
    names = [test.id() for group in suite for test in group]
    require(len(names) == len(set(names)) and all(
        any(".test_c0" + str(i) + "_" in name for name in names) for i in range(1, 7)), "coverage")
    log = io.StringIO()
    result = unittest.TextTestRunner(verbosity=2, stream=log).run(suite)
    record.update(tests=names, run=result.testsRun, skipped=len(result.skipped),
                  failures=len(result.failures), errors=len(result.errors),
                  log=write(folder / "scene.txt", log.getvalue().encode()))
    require(result.wasSuccessful() and result.testsRun == len(names) and not result.skipped
            and not result.expectedFailures, "unit tests")


def regression(folder, record):
    previous = record["regression"] = {}
    prior.units(folder, previous)
    prior.regress(folder, previous)
    for ref, actual in ((baseline(), previous), (baseline()["regression"], previous["regression"])):
        require(ref["tests"] == actual["tests"] and ref["run"] == actual["run"], "lost regression")
    prior.scale(previous)


def verify_scale(result, predicted):
    single, double = result.singles, result.doubles
    require(result.predictions == tuple(predicted) and result.shortfalls == ("training",)
            and result.primary == result.mixed == ("a" * 64,), "population")
    require(not result.disputed and not result.dispute and not result.rest
            and not result.training_seconds and not result.training_errors, "extra results")
    for item, correct in ((single, 25), (double, 0)):
        require(item.segments == 25000 and item.ground == item.judged == 25
                and item.correct == correct and item.wrong == 25 - correct
                and item.rejected == 0 and item.confusion == (("singles", Fraction(25)),)
                and item.coverage_met is True and item.accuracy_met is bool(correct), "seconds")
    require(single.reported == 50 and single.precision == Fraction(1, 2)
            and double.reported == 0 and double.precision is None, "predicted seconds")
    require(len(result.spans) == 50000 and len(result.transitions) == 49999, "trace length")
    for i, span in enumerate(result.spans):
        label = "doubles" if i % 2 else "singles"
        start = Fraction(i, 1000)
        active = 2 * min(i + 1, 25000, 50000 - i)
        require(span.start == start and span.end == Fraction(i + 1, 1000)
                and span.active == active and span.label == "singles"
                and span.source == result.primary[0] and span.truth == label, "active rows")
        if i:
            edge = result.transitions[i - 1]
            require(edge.before == result.spans[i - 1].truth and edge.after == label
                    and edge.source == span.source and edge.truth == start and edge.predicted is None
                    and edge.delta is None and edge.excluded is False, "missed edge")


def scale(record):
    count = 50000
    key = "a" * 64
    axis = pairing.Axis(key, 0, -30, Fraction(1, 60000), count * 60 - 30)
    sources = [truth.Source(axis, "rec", "gym", "validation", ())]
    times = [pairing.Time(ms=i) for i in range(count + 1)]
    refs = [truth.Scene(key, times[i], times[i + 1], "doubles" if i % 2 else "singles")
            for i in range(count)]
    # 25,000 pairs of windows of 25,001 ticks each. Naive materialization
    # would store over 1.25 billion row-to-interval associations.
    rows = [truth.Scene(key, times[i // 2], times[25001 + i // 2], "singles")
            for i in range(count)]
    record["scale"] = []
    for reverse in (False, True):
        scenes, predictions = (refs[::-1], rows[::-1]) if reverse else (refs, rows)
        tracemalloc.start()
        try:
            start = perf_counter_ns()
            result = scene.evaluate(sources, [key], scenes, predictions, [])
            elapsed = perf_counter_ns() - start
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        verify_scale(result, predictions)
        require(elapsed > 0 and peak > 0, "measurement")
        record["scale"].append(dict(reverse=reverse, predictions=len(result.predictions),
                                    spans=len(result.spans), missed=len(result.transitions),
                                    max_active=max(v.active for v in result.spans),
                                    elapsed_ns=elapsed, python_peak_bytes=peak))
        del result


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
        record = dict(task="018C", synthetic=True, passed=False, python=sys.version.split()[0])
        try:
            record["inputs"] = inputs()
            units(folder, record)
            regression(folder, record)
            scale(record)
            require(record["inputs"] == inputs(), "inputs changed")
            subtest = record
            for name in ("scene.txt", "score.txt", "tests.txt"):
                require(digest(rl_files.read(folder / name, 1 << 20)) == subtest["log"], "log changed")
                subtest = subtest.get("regression")
            record["passed"] = True
        except Exception as error:
            record["failure"] = type(error).__name__
            raise
        finally:
            print("result", write(folder / "result.json", encoded(record)), flush=True)


if __name__ == "__main__":
    main()
