"""TEST-018F. Check reviewed sheets and signed evaluation regressions."""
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
import check_contact as prior
from check import ROOT, digest, encoded, require, rl_files, write
import test_review
from tools.rl_evaluation import pairing, review, truth


AREA = ROOT / ".local/018f"
BASE = "docs/06-测试与验收/018E-核前击球时刻分报集成.json"
BASE_SHA = "5a4eb4319138ebc9d1eb7e2d883dc3990ecb088b5b06458b5495c6d331f5b784"
SOURCES = {"tools/rl_evaluation/review.py": review,
           "tests/evaluation/test_review.py": test_review,
           "tests/evaluation/check_review.py": sys.modules[__name__]}


def baseline():
    data = rl_files.read(ROOT / BASE, 1 << 20)
    require(digest(data) == BASE_SHA, "018E reference")
    return json.loads(data)["result"]


def inputs():
    values = prior.inputs()
    require(values == baseline()["inputs"], "018E changed")
    for name, module in SOURCES.items():
        path = ROOT / name
        require(Path(module.__file__).resolve() == path, "wrong module")
        body = rl_files.read(path, 1 << 20)
        compile(body, name, "exec")
        values[name] = digest(body)
    return values | {BASE: BASE_SHA}


def units(folder, record):
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_review)
    names = [test.id() for group in suite for test in group]
    require(len(names) == len(set(names)) and all(
        any(".test_f0" + str(i) + "_" in name for name in names) for i in range(1, 7)), "coverage")
    log = io.StringIO()
    result = unittest.TextTestRunner(verbosity=2, stream=log).run(suite)
    record.update(tests=names, run=result.testsRun, skipped=len(result.skipped),
                  failures=len(result.failures), errors=len(result.errors),
                  log=write(folder / "review.txt", log.getvalue().encode()))
    require(result.wasSuccessful() and result.testsRun == len(names) and not result.skipped
            and not result.expectedFailures, "unit tests")


def regression(folder, record):
    previous = record["regression"] = {}
    prior.units(folder, previous)
    prior.regression(folder, previous)
    ref, actual = baseline(), previous
    for _ in range(5):
        require(ref["tests"] == actual["tests"] and ref["run"] == actual["run"], "lost regression")
        ref, actual = ref.get("regression"), actual.get("regression")
    prior.scale(previous)


def scale(record):
    key = "a" * 64
    axis = pairing.Axis(key, 2, -300, Fraction(1, 60000), 600000 - 300)
    sources = [truth.Source(axis, "rec", "gym", "validation", ("match",))]

    def time(i):
        return pairing.Time(ms=i)

    scenes = [truth.Scene(key, time(0), time(5000), "singles"),
              truth.Scene(key, time(5000), time(10000), "doubles")]
    games, refs, rows, answers, missing = [], [], [], [], []
    for i in range(500):
        game = truth.Game(key, "match", f"g{i:03}", time(i * 20), time((i + 1) * 20),
                          15, (15, 0), True, (0, 0))
        games.append(game)
        ids = tuple(f"r{20 * i + j}" for j in range(20))
        for j, name in enumerate(ids):
            t = 20 * i + j
            refs.append(pairing.Rally(name, key, game.event, game.game, time(t), time(t + 1),
                                      "let" if j < 5 else "A"))
        points = tuple(review.Point(name, "A") for name in ids[5:])
        mode = i % 5
        if mode == 0:
            missing.append((key, game.event, game.game))
            actual, positions, score = (), range(1, 16), None
        elif mode == 1:
            actual, positions, score = points, (), (15, 0)
        elif mode == 2:
            actual = points[:7] + (review.Point(ids[12], None),) + points[8:] + (points[0],) * 146
            positions, score = (8, *range(16, 162)), (160, 0)
        elif mode == 3:
            actual = (points[1], points[0]) + points[2:] + (review.Point(ids[0], "A"),) * 147
            positions, score = (1, 2, *range(16, 163)), (162, 0)
        else:
            actual = (review.Point(ids[19], None),) * 162
            positions, score = range(1, 163), (0, 0)
        row = None
        if mode:
            row = review.Review(key, game.event, game.game, actual, mode, i)
            rows.append(row)
        diffs = tuple(review.Difference(j, points[j - 1] if j <= 15 else None,
                                        actual[j - 1] if mode else None) for j in positions)
        answers.append(review.Result(game, "singles" if i < 250 else "doubles", points, ids[:5],
                                     row, score, diffs, mode == 1))

    require(len(refs) == 10000 and sum(len(row.points) for row in rows) == 50000, "fixture")
    record["scale"] = []
    for reverse in (False, True):
        tables = [scenes, games, refs, rows]
        if reverse:
            tables = [table[::-1] for table in tables]
        tracemalloc.start()
        try:
            start = perf_counter_ns()
            report = review.evaluate(sources, [key], *tables)
            elapsed = perf_counter_ns() - start
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        require(report == review.Report((axis,), (key,), tuple(tables[2]), tuple(answers),
                                        tuple(missing), review.Totals(250, 200, 50, 500, 25000),
                                        review.Totals(250, 200, 50, 500, 75000),
                                        review.Totals(500, 400, 100, 1000, 100000), False, ()),
                "review evidence")
        differences = sum(len(game.differences) for game in report.games)
        require(differences == 47300 and elapsed > 0 and peak > 0, "measurement")
        record["scale"].append(dict(reverse=reverse, games=report.total.games,
                                    reviews=report.total.submitted, balanced=report.total.balanced,
                                    rallies=len(report.rallies), points=sum(len(game.review.points)
                                    for game in report.games if game.review is not None),
                                    differences=differences, missing=len(report.missing),
                                    elapsed_ns=elapsed, python_peak_bytes=peak))
        del report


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
        record = dict(task="018F", synthetic=True, passed=False, python=sys.version.split()[0])
        try:
            record["inputs"] = inputs()
            units(folder, record)
            regression(folder, record)
            scale(record)
            require(record["inputs"] == inputs(), "inputs changed")
            subtest = record
            for name in ("review.txt", "contact.txt", "drill.txt", "scene.txt", "score.txt", "tests.txt"):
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
