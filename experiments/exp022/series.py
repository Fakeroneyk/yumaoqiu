"""EXP-022 f4. Hold all evidence until the final four-source comparison."""
from contextlib import ExitStack

from experiments.exp022 import comparison
from experiments.exp022.discover import CASES, config, generated, h, locked, require, same, signature, suite


def _verify(rows, data, identity):
    require(same(signature(data), identity), "source identity")
    return comparison.verify(rows, data)


def measure(expected):
    require(type(expected) is dict and set(expected) == set(CASES), "fixture identities")
    with suite.workspace() as ledger, ExitStack() as held, ExitStack() as gate:
        print("equivalence", ledger.name, flush=True)
        catalogue = {}
        phase = "setup"
        rows = []
        try:
            before = gate.enter_context(locked(held))
            a = suite.publish(ledger / "start.json", dict(config=before, identities=expected, utc=suite.stamp()))
            held.enter_context(h.files._file(ledger / "start.json"))
            for case in CASES:
                rows = []
                phase = case
                with generated(case, before, held) as (folder, stream, data):
                    require(same(signature(data), expected[case]), "unrecognized input")
                    summary = comparison.compare(folder, stream, data, rows)
                    record = dict(case=case, source=folder.name, start=suite.digest(folder / "start.json"),
                                  plan=suite.digest(folder / "plan.json"),
                                  identity=expected[case], summary=summary, rows=rows)
                    output = ledger / (case + ".json")
                    digest = suite.publish(output, record)
                    held.enter_context(h.files._file(output))
                    require(suite.digest(output) == digest and same(record, suite.load(output)), "case readback")
                    catalogue[case] = dict(sha256=digest, source=folder.name, summary=summary)
                    print("verified", case, digest, summary, flush=True)
            phase = "publication"
            require(same(config(), before) and suite.digest(ledger / "start.json") == a, "configuration drift")
            require({p.name for p in ledger.iterdir()} == {"start.json", *(s + ".json" for s in CASES)},
                    "unexpected evidence")
            require(len({v["source"] for v in catalogue.values()}) == len(CASES), "reused source")
            for case, ref in catalogue.items():
                output = ledger / (case + ".json")
                folder = suite.AREA / ref["source"]
                record = suite.load(output)
                require({p.name for p in folder.iterdir()} == suite.FILES, "source residue")
                require(suite.digest(output) == ref["sha256"] and record["case"] == case
                        and record["start"] == suite.digest(folder / "start.json")
                        and record["source"] == folder.name and record["plan"] == suite.digest(folder / "plan.json")
                        and suite.digest(folder / "input.mp4") == expected[case]["sha256"], "result files")
                summary = _verify(record["rows"], suite.load(folder / "plan.json"), expected[case])
                require(same(record["summary"], summary) and same(summary, ref["summary"]), "summary")
            passed = dict(task=before["task"], synthetic=True, passed=True, scope="320x180 silent correctness",
                          start_sha256=a, results=catalogue, utc=suite.stamp())
            gate.close()  # configuration must pass while evidence and scripts are still locked
            print("series", suite.publish(ledger / "result.json", passed), flush=True)
        except Exception as exc:
            failure = dict(phase=phase, error=type(exc).__name__, passed=False, rows=rows, utc=suite.stamp())
            suite.publish(ledger / "failure.json", failure)
            raise
