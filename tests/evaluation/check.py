"""TEST-018A. Run the pairing checks and two synthetic scale cases offline."""
from contextlib import ExitStack
from dataclasses import asdict
from fractions import Fraction
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns
import tracemalloc
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "src/core")]
import rl_files
import test_assign
import test_pairing
from tools.rl_evaluation import assign, pairing


AREA = ROOT / ".local/018a"
SOURCES = {
    "tools/rl_evaluation/pairing.py": pairing,
    "tools/rl_evaluation/assign.py": assign,
    "tests/evaluation/test_assign.py": test_assign,
    "tests/evaluation/test_pairing.py": test_pairing,
    "tests/evaluation/check.py": sys.modules[__name__],
    "src/core/rl_files.py": rl_files,
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode()


def write(path, content):
    with path.open("xb") as file:
        require(file.write(content) == len(content), "truncated result")
        file.flush()
        os.fsync(file.fileno())
    return digest(content)


def sources():
    values = {}
    for name, module in SOURCES.items():
        path = ROOT / name
        require(Path(module.__file__).resolve() == path, "module identity")
        content = rl_files.read(path, 1 << 20)
        compile(content, name, "exec")
        values[name] = digest(content)
    return values


def units(folder, record):
    suite = unittest.TestSuite()
    names = []
    for cls in (test_assign.AssignTests, test_assign.ScaleTests, test_pairing.Pairing):
        part = unittest.defaultTestLoader.loadTestsFromTestCase(cls)
        require(part.countTestCases() > 0, "empty group")
        names.extend(test.id() for test in part)
        suite.addTests(part)
    require(len(names) == len(set(names)), "duplicate test")
    report = io.StringIO()
    result = unittest.TextTestRunner(stream=report, verbosity=2).run(suite)
    record.update(tests=names, run=result.testsRun, skipped=len(result.skipped),
                  failures=len(result.failures), errors=len(result.errors),
                  log=write(folder / "tests.txt", report.getvalue().encode()))
    require(result.wasSuccessful() and result.testsRun == len(names) and not result.skipped
            and not result.expectedFailures and not result.unexpectedSuccesses, "unit tests")


def scale(record):
    source = "9" * 64
    axes = (pairing.Axis(source, 0, -10, Fraction(1, 60000), 1_500_000),)

    def point(name, i, length):
        return pairing.Rally(name, source, "activity", "game", pairing.Time(ms=i * 20),
                             pairing.Time(ms=(i + length) * 20), "A")

    def touch(name, i):
        return pairing.Contact(name, source, "player", pairing.Time(pts=i - 10), "drop")

    # The first single interval forces all bridges to match the following truth.
    # Each of the 1,000 physical events is transmitted ten times.
    rallies = [point("t" + str(i), i, 1) for i in range(1000)]
    predicted = [point(f"b{copy}_{i}", max(i - 1, 0), 2 if i else 1)
                 for i in range(1000) for copy in range(10)]
    contacts = [touch("t" + str(i), i) for i in range(100)]
    candidates = [touch("c" + str(i), i) for i in range(1000)]
    cases = (("rally", pairing.match_rallies, rallies, predicted,
              pairing.Counts("rally", 1000, 0, 10000, 1000, 10000, 1000, 1000, 0, 0)),
             ("contact", pairing.match_contacts, contacts, candidates,
              pairing.Counts("contact", 100, 0, 1000, 100, 0, 0, 100, 0, 0)))
    for name, match, truth, rows, expected in cases:
        previous = None
        measured = record[name] = []
        for reverse in (False, True):
            left, right = (truth[::-1], rows[::-1]) if reverse else (truth, rows)
            tracemalloc.start()
            try:
                start = perf_counter_ns()
                result = match(axes, left, right)
                elapsed = perf_counter_ns() - start
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            require(peak > 0 and elapsed > 0 and result.total == expected, "counts")
            if previous is not None:
                require(result == previous, "order dependence")
            previous = result
            group, = result.groups
            require(group.counts == expected and not group.missed and not group.excluded
                    and len(group.extra) == expected.extra, "group counts")
            for i, pair in enumerate(group.pairs):
                label = f"b0_{i}" if name == "rally" else "c" + str(i)
                value = (Fraction(1, 2) if i else Fraction(1)) if name == "rally" else Fraction(0)
                require(pair.truth == "t" + str(i) and pair.pred == label and pair.correct
                        and pair.value == value, "scale matching")
            require(len(group.pairs) == expected.matched, "trace length")
            measured.append(dict(reverse=reverse, counts=asdict(result.total), elapsed_ns=elapsed,
                                 python_peak_bytes=peak))
    try:
        pairing.match_contacts(axes, contacts, candidates + [touch("more", 1000)])
    except ValueError as exc:
        require("edges" in str(exc), "wrong failure")
        record["rejected_edges"] = 100100
    else:
        raise ValueError("dense overflow accepted")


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
        record = dict(task="018A", synthetic=True, passed=False, python=sys.version.split()[0])
        try:
            record["inputs"] = sources()
            units(folder, record)
            scale(record)
            require(record["inputs"] == sources(), "source changed")
            require(record["log"] == digest(rl_files.read(folder / "tests.txt", 1 << 20)),
                    "log changed")
            record["passed"] = True
        except Exception as exc:
            record["failure"] = type(exc).__name__
            raise
        finally:
            checksum = write(folder / "result.json", encoded(record))
            print("result", checksum)


if __name__ == "__main__":
    main()
