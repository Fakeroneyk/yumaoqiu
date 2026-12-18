"""Run and retain a versioned, local synthetic experiment including failures."""

from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import platform
from time import perf_counter, time_ns
import tracemalloc
import unittest

import metrics
from contract import encode, sha
from synthetic import build
import test_metrics


def main():
    root = Path(__file__).resolve().parent
    out = root.parents[1] / ".local" / "exp009" / str(time_ns())
    out.mkdir(parents=True)
    hashes = {}
    for code in sorted(root.glob("*.py")):
        data = code.read_bytes()
        compile(data, code.name, "exec")
        hashes[code.name] = sha(data)
    test_log = StringIO()
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_metrics)
    with redirect_stderr(test_log):
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    log = test_log.getvalue().replace(str(root), "experiments/exp009").encode()
    (out / "tests.txt").write_bytes(log)
    evidence = dict(scope="synthetic-v1", python=platform.python_version(),
                    os=platform.system(), machine=platform.machine(), sources=hashes,
                    tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                    test_log_sha256=sha(log))
    if result.wasSuccessful():
        t, p, reviews = build()
        truth = metrics.lock(t)
        frozen = metrics.freeze(t, truth, p)
        (out / "truth.sha256").write_text(truth, encoding="ascii")
        (out / "frozen.json").write_bytes(frozen)
        digest = sha(frozen)
        (out / "frozen.sha256").write_text(digest, encoding="ascii")
        (out / "reviews.json").write_bytes(encode(reviews))
        tracemalloc.start()
        before = perf_counter()
        report = metrics.evaluate(frozen, digest, reviews)
        elapsed = perf_counter() - before
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        (out / "report.json").write_bytes(encode(report))
        evidence.update(truth=truth, frozen=digest, reviews=sha(encode(reviews)),
                        report=sha(encode(report)), elapsed_ms=round(1000*elapsed, 3),
                        peak_python_bytes=peak)
    evidence["payload_bytes"] = sum(f.stat().st_size for f in out.iterdir())
    (out / "run.json").write_bytes(encode(evidence))
    print(out.name, encode(evidence).decode())
    print(log.decode())
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())
