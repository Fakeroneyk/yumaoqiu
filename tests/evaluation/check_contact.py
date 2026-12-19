"""TEST-018E. Check signed regressions, repeated contacts and dense timing edges."""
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
import check_drill as prior
from check import ROOT, digest, encoded, require, rl_files, write
import test_contact
from tools.rl_evaluation import pairing, contact, truth


AREA = ROOT / ".local/018e"
BASE = "docs/06-测试与验收/018D-核前定点训练分报集成.json"
BASE_SHA = "7d39593b91c6b1d3f3ba9f08d074aaf41547e1b82dde2567e4389519e849eda3"
SOURCES = {"tools/rl_evaluation/contact.py": contact,
           "tests/evaluation/test_contact.py": test_contact,
           "tests/evaluation/check_contact.py": sys.modules[__name__]}


def baseline():
    data = rl_files.read(ROOT / BASE, 1 << 20)
    require(digest(data) == BASE_SHA, "018D reference")
    return json.loads(data)["result"]


def inputs():
    values = prior.inputs()
    require(values == baseline()["inputs"], "018D changed")
    for name, module in SOURCES.items():
        path = ROOT / name
        require(Path(module.__file__).resolve() == path, "wrong module")
        body = rl_files.read(path, 1 << 20)
        compile(body, name, "exec")
        values[name] = digest(body)
    return values | {BASE: BASE_SHA}


def units(folder, record):
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_contact)
    names = [test.id() for group in suite for test in group]
    require(len(names) == len(set(names)) and all(
        any(".test_e0" + str(i) + "_" in name for name in names) for i in range(1, 7)), "coverage")
    log = io.StringIO()
    result = unittest.TextTestRunner(verbosity=2, stream=log).run(suite)
    record.update(tests=names, run=result.testsRun, skipped=len(result.skipped),
                  failures=len(result.failures), errors=len(result.errors),
                  log=write(folder / "contact.txt", log.getvalue().encode()))
    require(result.wasSuccessful() and result.testsRun == len(names) and not result.skipped
            and not result.expectedFailures, "unit tests")


def regression(folder, record):
    previous = record["regression"] = {}
    prior.units(folder, previous)
    prior.regression(folder, previous)
    ref, actual = baseline(), previous
    for _ in range(4):
        require(ref["tests"] == actual["tests"] and ref["run"] == actual["run"], "lost regression")
        ref, actual = ref.get("regression"), actual.get("regression")
    prior.scale(previous)


def scale(record):
    key = "a" * 64
    axis = pairing.Axis(key, 2, -300, Fraction(1, 60000), 600000 - 300)
    sources = [truth.Source(axis, "rec", "gym", "validation", ())]
    scenes = [truth.Scene(key, pairing.Time(ms=0), pairing.Time(ms=10000), "training")]
    refs = [pairing.Contact("t" + str(i), key, "player", pairing.Time(ms=i), "drive", i < 100)
            for i in range(10000)]
    # All 100 visible contacts are within 100 ms of each of 1,001 distinct
    # prediction times. Refuse a dense graph before allocating every edge.
    dense = [pairing.Contact("d" + str(i), key, "player", pairing.Time(pts=i - 300), "drive")
             for i in range(1001)]
    try:
        contact.evaluate(sources, [key], scenes, refs, dense)
    except ValueError as error:
        require(str(error) == "too many contact edges", "edge rejection")
        record["rejected_edges"] = 100100
    else:
        raise AssertionError("excessive edges accepted")

    # One exact time, 25,000 unique IDs sent twice. Only t0 can achieve
    # zero timing error and its type claims conflict on that one node.
    rows = [pairing.Contact("p" + str(i), key, "player", pairing.Time(pts=-300),
                            "drive" if i % 2 else "drop") for i in range(25000)] * 2
    ids = tuple(sorted(row.id for row in rows))
    record["scale"] = []
    for reverse in (False, True):
        actual, predicted = (refs[::-1], rows[::-1]) if reverse else (refs, rows)
        tracemalloc.start()
        try:
            start = perf_counter_ns()
            report = contact.evaluate(sources, [key], scenes, actual, predicted)
            elapsed = perf_counter_ns() - start
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        total = report.events.total
        group, = report.events.groups
        pair, = group.pairs
        require(total == pairing.Counts("contact", 100, 9900, 50000, 1, 0, 0, 0, 1, 1)
                and total == group.counts and report.quota_met is False
                and report.shortfall == 0 and report.wrong_rate == 1
                and report.occlusion_rate == Fraction(99, 100), "contact totals")
        consumed = 24999 if reverse else 0
        require(pair == pairing.Pair("t0", "p0", ids, Fraction(0), True, False, False)
                and report.contacts == tuple(actual) and report.predictions == tuple(predicted)
                and report.extra == tuple(i for i in range(50000) if i != consumed)
                and group.extra == ids[1:] and group.missed == tuple(r.id for r in refs[1:100])
                and group.excluded == tuple(r.id for r in refs[100:]), "row evidence")
        require(report.types == (contact.Kind("drive", 100, 1, 1, 1, Fraction(1)),)
                and report.confusion == (("drive", ("drive", "drop"), 1),), "type evidence")
        require(elapsed > 0 and peak > 0, "measurement")
        record["scale"].append(dict(reverse=reverse, predictions=total.predictions,
                                    visible=total.truth, excluded=total.excluded, matched=total.matched,
                                    missed=total.missed, extra=total.extra, conflicts=total.conflicts,
                                    wrong_kind=total.wrong_kind, consumed=consumed,
                                    elapsed_ns=elapsed, python_peak_bytes=peak))
        del pair, group, report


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
        record = dict(task="018E", synthetic=True, passed=False, python=sys.version.split()[0])
        try:
            record["inputs"] = inputs()
            units(folder, record)
            regression(folder, record)
            scale(record)
            require(record["inputs"] == inputs(), "inputs changed")
            subtest = record
            for name in ("contact.txt", "drill.txt", "scene.txt", "score.txt", "tests.txt"):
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
