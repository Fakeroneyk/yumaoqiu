"""Fail closed before performing any arithmetic. Synthetic data only."""

from collections import defaultdict
from hashlib import sha256
import json
import re

CLASSES = ("singles", "doubles", "training")
VALID = ("ok", "fail", "miss")
REJECT = ("bad_feed", "wait", "retrieve", "occluded", "refeed", "no_ball")
TRUTH = "scope manifest scenes games rallies groups hits"
PRED = "scenes rallies groups hits"


def require(condition, why):
    if not condition:
        raise ValueError(why)


def shape(obj, keys):
    require(type(obj) is dict and set(obj) == set(keys.split()), "expected fields "+keys)


def nat(n):
    return type(n) is int and n >= 0


def rows(records, schema, ids, repeat=False):
    require(type(records) is list, "expected array")
    seen = {}
    for r in records:
        shape(r, schema)
        for key in ids.split():
            require(type(r[key]) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", r[key]),
                    "invalid synthetic ID "+key)
        if "id" in r:
            if r["id"] in seen:
                require(repeat and seen[r["id"]] == r, "duplicate or inconsistent ID")
            seen[r["id"]] = r
        yield r


def by(items, *keys):
    groups = defaultdict(list)
    for r in items:
        groups[tuple(r[k] for k in keys)].append(r)
    return groups


def order(r):
    return (r["start"], r["end"], r.get("id", ""))


def within(child, parent):
    return (child["src"] == parent["src"]
            and parent["start"] <= child["start"] < child["end"] <= parent["end"])


def partition(manifest):
    seen = {}
    sources = {}
    for r in rows(manifest, "id venue event origin split duration", "id venue event origin"):
        require(r["split"] in ("tune", "validation"), "split")
        require(nat(r["duration"]) and r["duration"], "duration")
        for key in ("event", "venue", "origin"):
            existing = seen.setdefault((key, r[key]), r["split"])
            require(existing == r["split"], "partition leakage: "+key)
        if r["split"] == "validation":
            sources[r["id"]] = r["duration"]
    require(sources, "no validation source")
    # One canonical target-court timeline per recording in the probe.
    for key in ("event", "origin"):
        require(len(by(manifest, key)) == len(manifest), "duplicate canonical timeline")
    return sources


def validate_tables(data, sources, truth):
    def table(name, schema, ids):
        for r in rows(data[name], "src "+schema, "src "+ids, repeat=not truth):
            require(r["src"] in sources, "unknown source")
            length = sources[r["src"]]
            if "start" in r:
                require(nat(r["start"]) and nat(r["end"]) and r["start"] < r["end"] <= length,
                        "invalid interval")
            if "at" in r:
                require(nat(r["at"]) and r["at"] < length, "invalid instant")
            yield r

    other = ("dispute",) if truth else ("manual", "skipped", "pending", "candidate", "unscanned")
    for r in table("scenes", "start end label", ""):
        require(r["label"] in CLASSES + ("rest",) + other, "scene label")
    for r in table("rallies", "id start end game winner", "id game"):
        require(r["winner"] in ("A", "B", "let" if truth else None), "winner")
    for r in table("hits", "id at player kind" + (" visible" if truth else ""), "id player kind"):
        if truth:
            require(type(r["visible"]) is bool, "hit visibility")
    if truth:
        for r in table("games", "id start end target final complete", "id"):
            require(r["complete"] is True and nat(r["target"]) and r["target"] in (15, 21),
                    "complete preset game required")
            require(type(r["final"]) is list and len(r["final"]) == 2 and all(map(nat, r["final"])),
                    "invalid final")
        for r in table("groups", "id start end player attempts", "id player"):
            a = r["attempts"]
            require(type(a) is list and all(x in VALID+REJECT for x in a) and any(x in VALID for x in a),
                    "unratable group")
    else:
        for r in table("groups", "id player group count", "id player group"):
            require(r["count"] is None or nat(r["count"]), "count")


def validate_truth(t):
    shape(t, TRUTH)
    require(t["scope"] == "synthetic-v1", "synthetic input only")
    sources = partition(t["manifest"])
    validate_tables(t, sources, True)
    scenes = by(t["scenes"], "src")
    for src, length in sources.items():
        end, last = 0, None
        for s in sorted(scenes[src,], key=order):
            require(end == s["start"] and last != s["label"], "gap, overlap or quota splitting")
            end, last = s["end"], s["label"]
        require(end == length, "incomplete timeline")
    for table, keys in (("games", ["src"]), ("groups", ["src", "player"]),
                        ("rallies", ["game"])):
        for seq in by(t[table], *keys).values():
            end = 0
            for r in sorted(seq, key=order):
                require(r["start"] >= end, "overlap in "+table)
                end = r["end"]
    for table, kinds in (("games", CLASSES[:2]), ("groups", ("training",))):
        for r in t[table]:
            require(any(within(r, s) and s["label"] in kinds for s in scenes[r["src"],]),
                    "incorrect activity for "+table)
    games = {r["id"]: r for r in t["games"]}
    for r in t["rallies"]:
        require(r["game"] in games and within(r, games[r["game"]]), "wrong game or source")
    rallies = by(t["rallies"], "game")
    for game, g in games.items():
        score = [0, 0]
        over = False
        for r in sorted(rallies[game,], key=order):
            require(not over, "point after game end")
            if r["winner"] != "let":
                score[int(r["winner"] == "B")] += 1
            over = (max(score) >= g["target"] and
                    (abs(score[0] - score[1]) >= 2 or max(score) == {15: 21, 21: 30}[g["target"]]))
        require(over and score == g["final"], "incomplete game or inconsistent final")
    require(len(t["groups"]) <= 20 and sum(h["visible"] for h in t["hits"]) <= 100,
            "freeze exact cohorts before scoring")
    require(len(t["hits"]) == len(by(t["hits"], "src", "at")), "duplicate contact")
    for h in t["hits"]:
        require(any(s["label"] in CLASSES and s["start"] <= h["at"] < s["end"]
                    for s in scenes[h["src"],]), "contact outside active scene")
    return sources


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(data):
    return sha256(data).hexdigest()


def lock(t):
    validate_truth(t)
    return sha(encode(t))


def freeze(t, expected, p):
    sources = validate_truth(t)
    require(sha(encode(t)) == expected, "truth or split changed")
    shape(p, PRED)
    validate_tables(p, sources, False)
    return encode([t, p])
