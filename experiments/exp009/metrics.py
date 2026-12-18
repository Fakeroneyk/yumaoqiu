"""EXP-009 arithmetic only. No release verdicts or real data ingestion."""

from collections import Counter, defaultdict
import json

from contract import (CLASSES, VALID, by, freeze, lock, order, require, rows,
                      nat, sha, within)
from matching import assign, iou


def ratio(n, d):
    return n/d if d else None


def candidates(records, label, *clock):
    """One vertex per exact event within a source/game or source/player.

    The caller keeps raw rows for penalties. Order by time, never by a
    transport ID or a label. Keep every distinct claim for conflict checks.
    """
    events = []
    for instant, copies in sorted(by(records, *clock).items()):
        ids = sorted(r["id"] for r in copies)
        claims = {r[label] for r in copies if r[label] is not None}
        trace = {"pred": ids[0]}
        if len(ids) > 1:
            trace["transmissions"] = ids
        events.append(dict(zip(clock, instant), claims=claims, trace=trace))
    return events


def scene_stats(t, p):
    matrix = defaultdict(Counter)
    counts = Counter(r["label"] for r in t["scenes"])
    mix = False
    auto = by(p["scenes"], "src")
    boundary_delta = []
    missed_edges = 0
    for src, seq in by(t["scenes"], "src").items():
        mix |= len({s["label"] for s in seq}.intersection(CLASSES)) >= 2
        truth = sorted(seq, key=order)
        cuts = sorted({r[k] for r in truth+auto[src] for k in ("start", "end")})
        i, transitions = 0, defaultdict(list)
        last = None
        for a, b in zip(cuts, cuts[1:]):
            if a == truth[i]["end"]:
                i += 1
            labels = {r["label"] for r in auto[src] if r["start"] <= a < r["end"]}
            label = ("unscanned" if not labels else next(iter(labels)) if len(labels) == 1
                     else "conflict")
            matrix[truth[i]["label"]][label] += b-a
            if last != label:
                transitions[last, label].append(a)
                last = label
        # Descriptive only: pair same directed changes in chronological order.
        for left, right in zip(truth, truth[1:]):
            key = left["label"], right["label"]
            if "dispute" not in key:
                if transitions[key]:
                    boundary_delta.append(transitions[key].pop(0) - left["end"])
                else:
                    missed_edges += 1
    leaks = [r["id"] for r in p["rallies"] if r["winner"] and
             any(r["src"] == s["src"] and s["label"] == "training"
                 and r["start"] < s["end"] and s["start"] < r["end"] for s in t["scenes"])]
    report = dict(mixed=mix, training_scores=len(leaks), training_score_ids=leaks,
                  excluded_ms=sum(matrix["dispute"].values()), rest=dict(matrix["rest"]),
                  transition_delta_ms=boundary_delta, missed_transitions=missed_edges)
    for k in CLASSES:
        g = sum(matrix[k].values())
        a = sum(matrix[k][label] for label in CLASSES)
        c = matrix[k][k]
        reported = sum(matrix[x][k] for x in CLASSES+("rest",))
        report[k] = dict(segments=counts[k], G=g, A=a, C=c, rejected=g-a, wrong=a-c,
                         confusion=dict(matrix[k]), coverage=ratio(a, g), accuracy=ratio(c, a),
                         precision=ratio(c, reported), recall=ratio(c, g),
                         rates_met=(5*a >= 4*g and 10*c >= 9*a) if g and a else None)
    return report


def review(t, records):
    expected = {g["id"]: [] for g in t["games"]}
    for r in sorted(t["rallies"], key=order):
        if r["winner"] != "let":
            expected[r["game"]].append((r["id"], r["winner"]))
    checked = {}
    for r in rows(records, "game points winners swaps elapsed_ms", "game"):
        k = r["game"]
        require(k in expected and k not in checked and nat(r["swaps"]) and nat(r["elapsed_ms"]),
                "review metadata")
        require(type(r["winners"]) is list and all(x in ("A", "B", None) for x in r["winners"]),
                "review winner")
        require(type(r["points"]) is list and all(type(x) is str for x in r["points"])
                and len(r["points"]) == len(r["winners"]), "review points")
        actual = list(zip(r["points"], r["winners"]))
        checked[k] = dict(balanced=expected[k] == actual, swaps=r["swaps"],
                          elapsed_ms=r["elapsed_ms"])
    missing = sorted(expected.keys()-checked.keys())
    return dict(games=checked, missing=missing,
                all_balanced=(not missing and all(x["balanced"] for x in checked.values()))
                if expected else None)


def game_rates(s):
    g, m, a, c, n, predictions = (s[k] for k in
                               ("truth", "matched", "decided", "correct", "outputs", "predictions"))
    return dict(truth=g, matched=m, missed=g-m, predictions=predictions, extra=predictions-m,
                decided=a, outputs=n, correct=c, conflicts=s["conflicts"],
                recall=ratio(m, g), f1=ratio(2*m, g+predictions),
                coverage=ratio(a, g), winner_accuracy=ratio(c, n),
                rates_met=(10*m >= 9*g and 10*a >= 7*g and 100*c >= 98*n) if g and n else None)


def game_stats(t, p, records):
    kinds = {(g["src"], g["id"]): next(s["label"] for s in t["scenes"] if within(g, s))
             for g in t["games"]}
    truths = by([r for r in t["rallies"] if r["winner"] != "let"], "src", "game")
    preds = by(p["rallies"], "src", "game")
    groups = {k: Counter() for k in ("singles", "doubles", "unassigned")}
    pairs = []
    for key in sorted(truths.keys() | preds.keys()):
        s = groups[kinds.get(key, "unassigned")]
        left = sorted(truths[key], key=order)
        right = candidates(preds[key], "winner", "start", "end")
        s.update(truth=len(left), predictions=len(preds[key]),
                 outputs=sum(r["winner"] is not None for r in preds[key]))
        weights = {(i, j): v for i, a in enumerate(left) for j, b in enumerate(right)
                   if (v := iou(a, b))*2 >= 1}
        chosen = assign(weights)
        used = {j for _, j in chosen}
        for i, j in chosen:
            a, b = left[i], right[j]
            # An eligible unmatched node may veto, never supply, the score.
            claims = b["claims"].copy()
            for k, other in enumerate(right):
                if k not in used and (i, k) in weights:
                    claims.update(other["claims"])
            conflict = len(claims) > 1
            decided = bool(b["claims"]) and not conflict
            correct = decided and a["winner"] in b["claims"]
            s.update(matched=1, decided=int(decided), correct=int(correct), conflicts=int(conflict))
            pairs.append(dict(b["trace"], truth=a["id"], iou=str(weights[i, j]),
                              conflict=conflict, decided=decided, correct=correct))
    return dict(games=len(t["games"]), pairs=pairs, review=review(t, records),
                lets=sum(r["winner"] == "let" for r in t["rallies"]),
                all=game_rates(sum(groups.values(), Counter())),
                **{k: game_rates(v) for k, v in groups.items()})


def group_stats(t, p):
    groups = t["groups"]
    errors, used, reasons = {}, set(), Counter()
    preds = by(p["groups"], "src", "group")
    missed = ambiguous = wrong_player = rejected = 0
    for group in groups:
        key = group["id"]
        records = preds[group["src"], key]
        same = [r for r in records if r["player"] == group["player"]]
        reasons.update(group["attempts"])
        wrong_player += len(records)-len(same)
        errors[key] = None
        if not same:
            missed += 1
        elif len(same) != 1:
            ambiguous += 1
        else:
            used.add(same[0]["id"])
            value = same[0]["count"]
            if value is None:
                rejected += 1
            else:
                errors[key] = value - sum(x in VALID for x in group["attempts"])
    good = sum(x is not None and abs(x) <= 1 for x in errors.values())
    return dict(groups=len(groups), attempts=dict(reasons), errors=errors, within_one=good,
                missed=missed, ambiguous=ambiguous, wrong_player=wrong_player, rejected=rejected,
                extra=len(p["groups"])-len(used), quota_met=good >= 18 if len(groups) == 20 else None)


def hit_stats(t, p):
    visible = [r for r in t["hits"] if r["visible"]]
    truth = by(visible, "src", "player")
    preds = by(p["hits"], "src", "player")
    pairs, types = [], defaultdict(Counter)
    for key in sorted(truth):
        left = sorted(truth[key], key=lambda r: (r["at"], r["id"]))
        right = candidates(preds[key], "kind", "at")
        for a in left:
            types[a["kind"]]["truth"] += 1
        cost = {(i, j): -d for i, a in enumerate(left) for j, b in enumerate(right)
                if (d := abs(a["at"]-b["at"])) <= 100}
        for i, j in assign(cost):
            a, b = left[i], right[j]
            # A conflicting type earns a timing hit only, never a correct type.
            counts = types[a["kind"]]
            counts.update(matched=1, wrong_kind=int(b["claims"] != {a["kind"]}))
            if len(b["claims"]) > 1:
                counts["conflicts"] += 1
            pairs.append(dict(b["trace"], truth=a["id"], delta_ms=b["at"]-a["at"]))
    for s in types.values():
        s["wrong_rate"] = ratio(s["wrong_kind"], s["matched"])
    n = len(visible)
    occluded = len(t["hits"])-n
    return dict(visible=n, occluded=occluded, occlusion_rate=ratio(occluded, len(t["hits"])),
                matched=len(pairs), missed=n-len(pairs), extra=len(p["hits"])-len(pairs),
                pairs=pairs, types=dict(types), quota_met=len(pairs) >= 90 if n == 100 else None)


def evaluate(frozen, digest, reviews):
    require(sha(frozen) == digest, "changed pre-review data")
    t, p = json.loads(frozen)
    require(freeze(t, lock(t), p) == frozen, "not canonical")
    scene = scene_stats(t, p)
    games = game_stats(t, p, reviews)
    groups = group_stats(t, p)
    hits = hit_stats(t, p)
    need = {k: 20-scene[k]["segments"] for k in CLASSES}
    need.update(games=10-games["games"], groups=20-groups["groups"], visible=100-hits["visible"],
                mixed=int(not scene["mixed"]))
    return {"scope": t["scope"], "release": "NOT_EVALUATED", "digest": digest,
            "shortfalls": {k: n for k, n in need.items() if n > 0},
            "801": scene, "802": games, "803": groups, "804": hits}
