"""Read only signed historical receipts. Never re-run the legacy detector job."""
import json

from receipts import (COMPLEX, EARLY, LENGTHS, NAMES, a, b, canonical, digest, e, media,
                      model, p, prior, require, s, t, wire)


PINS = {"024": a.PINS["024"], "025B": "6afa021a617d1f88aca6c07883ebdae75dff8240b49b204a1d9522934b3d8c90"}
LOG = "03d68c70aefb3660ba19c41d5e7c8cb8f3ea183428633ac3be20929daaae7137"


def load(stack, code):
    """Validate the integration ledger, current code and completion proof."""
    path = s.PUBLIC.with_name("EXP-"+code+".json")
    doc = json.loads(t.read_fixed(stack, path, PINS[code]))
    if code == "024":
        folder = e.BASE/"tmp3s_2pkzy"
        log = t.LAB/"024-work/integration01.log"
        log_pin, config = LOG, e.config()
    else:
        folder = s.BASE/"tmp8qiygc_x"
        log = t.LAB/"025b-work/integration01.log"
        log_pin, config = doc["runs"]["integration"]["log"], prior.config()
    t.pin_dir(stack, folder)
    t.pin_dir(stack, log.parent)
    require(canonical(doc["plan"]) == canonical(config), "baseline code or worker drift")
    raw = {k: t.read_fixed(stack, folder/k, sha) for k, sha in doc["files"].items()}
    metrics = doc["runs"]["integration"]["metrics"]
    t.read_fixed(stack, folder/"metrics.json", metrics)
    stamps = {str(n): digest(raw[f"block-{n}.json"]) for n in config["lengths"]}
    require(raw["plan.json"] == canonical(config) and
            raw["seal.json"] == canonical(dict(plan=digest(raw["plan.json"]), raw=stamps)), "baseline seal")
    finish = "verified "+digest(raw["verified.json"])+(" "+metrics if code == "025B" else "")
    lines = t.read_fixed(stack, log, log_pin).decode("utf-8-sig").splitlines()
    require(lines == [folder.name, *(f"block {n} {h}" for n, h in stamps.items()), finish], "baseline log")
    return raw


def inputs(stack):
    modern = s.inputs(stack)
    early = t.inputs(stack)
    # Candidate sessions use only the previously certified frame identities.
    return (modern, early), (load(stack, "025B"), load(stack, "024"), p.baseline(stack))


def check(books):
    modern, early = books
    s.check_outputs(modern)
    s.helpers(modern["pin"])
    t.check_pin(early["pin"])
    require(all(t.capture.file_digest(src) == early["pin"]["assets"][key]["sha256"]
                for key, src in early["sources"].items()), "early source drift")


def baseline(books, frozen, cancel):
    modern, early = books
    long_raw, short_raw, first_raw = frozen
    full, scores = e.reference(early, first_raw)
    for length in p.LENGTHS:
        media._stop(cancel)
        nodes = e.unpack(short_raw[f"block-{length}.json"], digest(short_raw["plan.json"]), length)
        packets, chains, results = e.review(early, length, nodes)
        require(canonical(full) == canonical(packets) and canonical(scores) == canonical(results)
                and short_raw["verified.json"] == canonical(dict(seal=digest(short_raw["seal.json"]),
                    reference=p.PIN, chains=chains, results=results)), "024 vs 023B")
    observations = {k: full[k]["packets"][0] for k in EARLY}
    long_verify = json.loads(long_raw["verified.json"])
    require(long_verify["seal"] == digest(long_raw["seal.json"]), "025B seal")
    for length in LENGTHS:
        media._stop(cancel)
        nodes = prior.unpack(long_raw[f"block-{length}.json"], digest(long_raw["plan.json"]), length)
        packets = prior.packets(modern, nodes, length)
        require({k: digest(canonical(row)) for k, row in packets.items()} == long_verify["observations"],
                "025B observations")
        observations.update(packets)
    return observations


def differences(previous, candidate):
    """Every first-pass feature must still match. Record every decision change."""
    require(candidate.keys() == previous.keys() == set(NAMES), "comparison scope")
    changes = []
    for k in NAMES:
        old, new = previous[k], candidate[k]
        require(old["delivered"] == new["delivered"], "frame coverage")
        for left, right in zip(old["comparisons"], new["comparisons"], strict=True):
            original, revised = left[2], right[2]
            require(left[:2] == right[:2] and all(revised["features"].get(field) == value
                    for field, value in original["features"].items()), "first-pass mismatch")
            expected = model.decide(original, revised["features"])
            require(canonical(revised) == canonical(expected), "unapproved revision")
            if revised["kind"] != original["kind"]:
                changes.append([k, right[1], original["kind"], revised["kind"]])
    return changes


def assess(stack, books, packets, frozen, cancel):
    import challenge
    import tally
    old = baseline(books, frozen, cancel)
    changes = differences(old, packets)
    modern, early = books
    labels = t.read_fixed(stack, s.BATCH/"plan.json", modern["pin"]["plan"])
    require(labels == canonical(a.config()), "changed reference plan")
    plan = json.loads(labels)
    normalized = {k: wire.normalize(packets[k]) for k in COMPLEX}
    permits = {}
    for k in COMPLEX:
        scene = plan["scenes"][plan["sources"][k][0]]
        permits[k] = challenge.exercise(modern["media"][k], scene, normalized[k], cancel)
    legacy = {k: p.sampling.normalize("full", [packets[k]]) for k in EARLY}
    guarded = {k: b.blocked(t.timeline(early, k), legacy[k], int(early["samples"][k]["rotation"]), cancel)
               for k in EARLY}
    return dict(changes=changes, observations={k: digest(canonical(v)) for k, v in packets.items()},
                complex=dict(normalized=normalized, permits=permits, scores=tally.score(plan, normalized)),
                early=dict(normalized=legacy, permits=guarded, metrics=b.scoring.score(early["samples"], legacy)))
