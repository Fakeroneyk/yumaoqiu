"""Independent, synthetic regression for REVIEW-017. Run with python -B."""

from hashlib import sha256
import json
from pathlib import Path
from time import time_ns

from contract import freeze, lock
from metrics import evaluate
from synthetic import build


def digest(data):
    return sha256(data).hexdigest()


def measure(t, p, reviews):
    raw = freeze(t, lock(t), p)
    return evaluate(raw, digest(raw), reviews)


def shared_rally():
    t, p, reviews = build()
    # Two adjacent 200 ms rallies. One 400 ms prediction, transmitted twice.
    # Remove the two unrelated let scores so a double match flips the threshold.
    lets = {("p" + r["id"]) for r in t["rallies"] if r["winner"] == "let"}
    rows = [r for r in p["rallies"] if r["id"] not in lets]
    x = dict(rows[0], end=400)
    p["rallies"] = [x, x.copy(), *rows[2:]]
    result = measure(t, p, reviews)["802"]
    s = result["singles"]
    keys = ("truth", "matched", "decided", "correct", "outputs", "extra", "rates_met")
    chosen = [a["truth"] for a in result["pairs"] if a["pred"] == x["id"]]
    return (dict({k: s[k] for k in keys}, chosen=chosen),
            dict(truth=100, matched=89, decided=69, correct=69, outputs=70,
                 extra=1, rates_met=False, chosen=["r00_00"]))


def shared_hit():
    t, p, reviews = build()
    # One prediction at 10,300 ms is exactly 100 ms from both visible contacts.
    t["hits"][1]["at"] = 10400
    x = p["hits"][0]
    p["hits"][1] = x.copy()
    result = measure(t, p, reviews)["804"]
    keys = ("visible", "matched", "missed", "extra", "quota_met")
    chosen = [a["truth"] for a in result["pairs"] if a["pred"] == x["id"]]
    return (dict({k: result[k] for k in keys}, chosen=chosen),
            dict(visible=100, matched=89, missed=11, extra=6,
                 quota_met=False, chosen=["h00_0"]))


def repeated_score():
    t, p, reviews = build()
    p["rallies"].append(p["rallies"][0].copy())
    s = measure(t, p, reviews)["802"]["singles"]
    p["rallies"][-1]["winner"] = "B"
    rejected = False
    try:
        measure(t, p, reviews)
    except ValueError:
        rejected = True
    return ([s["correct"], s["outputs"], rejected], [70, 73, True])


def same_side_swap():
    t, p, reviews = build()
    before = measure(t, p, reviews)["802"]
    reviews[0]["points"][:2] = reviews[0]["points"][:2][::-1]
    after = measure(t, p, reviews)["802"]
    return ([before["review"]["all_balanced"], after["review"]["all_balanced"],
             before["singles"] == after["singles"]], [True, False, True])


def main():
    root = Path(__file__).resolve().parent
    out = root.parents[1] / ".local" / "algorithm_review" / str(time_ns())
    out.mkdir(parents=True)
    sources = {f.name: digest(f.read_bytes()) for f in sorted(root.glob("*.py"))}
    checks = {}
    for test in (repeated_score, same_side_swap, shared_rally, shared_hit):
        observed, expected = test()
        checks[test.__name__] = dict(observed=observed, expected=expected, ok=observed == expected)
    failures = sum(not c["ok"] for c in checks.values())
    data = dict(scope="synthetic-v1", release="NOT_EVALUATED", sources=sources,
                tests=checks, failures=failures)
    raw = json.dumps(data, sort_keys=True, indent=2).encode()
    (out / "checks.json").write_bytes(raw)
    print(out.name, digest(raw), json.dumps(checks, sort_keys=True))
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
