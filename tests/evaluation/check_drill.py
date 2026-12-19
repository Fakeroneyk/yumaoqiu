"""TEST-018D. Recheck the signed evaluation inputs and exercise repeated drill counts at both row limits."""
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
import check_scene as prior
from check import ROOT, digest, encoded, require, rl_files, write
import test_drill
from tools.rl_evaluation import pairing, drill, truth


AREA = ROOT / ".local/018d"
BASE = "docs/06-测试与验收/018C-核前场景分报集成.json"
BASE_SHA = "42b1a956824287558e941d042ebeb3d1155587a11903f191c7b2a1e4bba99992"
SOURCES = {"tools/rl_evaluation/drill.py": drill,
           "tests/evaluation/test_drill.py": test_drill,
           "tests/evaluation/check_drill.py": sys.modules[__name__]}


def baseline():
    data = rl_files.read(ROOT / BASE, 1 << 20)
    require(digest(data) == BASE_SHA, "018C reference")
    return json.loads(data)["result"]


def inputs():
    values = prior.inputs()
    require(values == baseline()["inputs"], "018C changed")
    for name, module in SOURCES.items():
        path = ROOT / name
        require(Path(module.__file__).resolve() == path, "wrong module")
        body = rl_files.read(path, 1 << 20)
        compile(body, name, "exec")
        values[name] = digest(body)
    return values | {BASE: BASE_SHA}


def units(folder, record):
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_drill)
    names = [test.id() for group in suite for test in group]
    require(len(names) == len(set(names)) and all(
        any(".test_d0" + str(i) + "_" in name for name in names) for i in range(1, 7)), "coverage")
    log = io.StringIO()
    result = unittest.TextTestRunner(verbosity=2, stream=log).run(suite)
    record.update(tests=names, run=result.testsRun, skipped=len(result.skipped),
                  failures=len(result.failures), errors=len(result.errors),
                  log=write(folder / "drill.txt", log.getvalue().encode()))
    require(result.wasSuccessful() and result.testsRun == len(names) and not result.skipped
            and not result.expectedFailures, "unit tests")


def regression(folder, record):
    previous = record["regression"] = {}
    prior.units(folder, previous)
    prior.regression(folder, previous)
    ref, actual = baseline(), previous
    for _ in range(3):
        require(ref["tests"] == actual["tests"] and ref["run"] == actual["run"], "lost regression")
        ref, actual = ref.get("regression"), actual.get("regression")
    prior.scale(previous)


def scale(record):
    key = "a" * 64
    axis = pairing.Axis(key, 0, -300, Fraction(1, 60000), 1200 - 300)
    sources = [truth.Source(axis, "rec", "gym", "validation", ())]
    times = [pairing.Time(ms=i) for i in range(21)]
    scenes = [truth.Scene(key, times[0], times[-1], "training")]
    attempts = tuple(drill.Attempt("a" + str(i), "miss" if i % 2 else "bad_feed") for i in range(5000))
    refs = [drill.Group("g" + str(i), key, "player", times[i], times[i+1], attempts)
            for i in range(20)]
    # Keep every transmission. Each id has 2,500 identical copies.
    rows = [drill.Estimate("p" + str(i % 20), key, refs[i % 20].id, "player", 1, attempts[:2])
            for i in range(50000)]
    record["scale"] = []
    for reverse in (False, True):
        groups, estimates = (refs[::-1], rows[::-1]) if reverse else (refs, rows)
        tracemalloc.start()
        try:
            start = perf_counter_ns()
            result = drill.evaluate(sources, [key], scenes, groups, estimates)
            elapsed = perf_counter_ns() - start
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        require(result.ambiguous == len(result.groups) == 20 and result.quota_met is False
                and result.within_one == result.missed == result.counted == result.rejected == 0
                and result.shortfall == result.wrong_player == 0 and not result.confusion,
                "ambiguous groups")
        require(result.attempts == (("bad_feed", 50000), ("miss", 50000))
                and result.extra == tuple(range(50000)) and result.predictions == tuple(estimates)
                and result.unassessed == tuple(r.id for r in groups), "row accounting")
        for i, group in enumerate(result.groups):
            require(group.group == groups[i] and group.valid == 2500 and group.success_rate == 0
                    and group.status == "ambiguous" and group.error is None and not group.within_one
                    and group.rows == tuple(range(i, 50000, 20)) and not group.wrong_rows
                    and group.confusion is group.missing_attempts is group.extra_attempts is None,
                    "per-group evidence")
        require(elapsed > 0 and peak > 0, "measurement")
        record["scale"].append(dict(reverse=reverse, predictions=len(result.predictions),
                                    groups=len(result.groups), ambiguous=result.ambiguous,
                                    extra=len(result.extra), attempts=dict(result.attempts),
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
        record = dict(task="018D", synthetic=True, passed=False, python=sys.version.split()[0])
        try:
            record["inputs"] = inputs()
            units(folder, record)
            regression(folder, record)
            scale(record)
            require(record["inputs"] == inputs(), "inputs changed")
            subtest = record
            for name in ("drill.txt", "scene.txt", "score.txt", "tests.txt"):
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
