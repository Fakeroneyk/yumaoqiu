"""Schedule by access evidence alone. No scene data or labels."""
from itertools import groupby, pairwise
import re


COUNT = 24
MODES = ("full", "sparse", "adaptive")
POINTS = ("cut", "lines", "zoom", "roll")
KINDS = (*POINTS, "pan", "fade", "occlusion", "unknown", "none")
_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,80}")


def require(condition, label):
    if not condition:
        raise ValueError(label)


def token(value):
    return type(value) is str and _TOKEN.fullmatch(value) is not None


def check(obs):
    require(type(obs) is dict and obs.keys() == {"kind", "confidence", "features", "reason", "refine"}
            and type(obs["kind"]) is str and obs["kind"] in KINDS
            and type(obs["confidence"]) is int and 0 <= obs["confidence"] <= 1000
            and type(obs["refine"]) is bool and token(obs["reason"]), "pair observation")
    data = obs["features"]
    require(type(data) is dict and 0 < len(data) <= 128
            and all(token(k) and type(v) is int for k, v in data.items()), "signal components")


def initial(mode):
    require(type(mode) is str and mode in MODES, "scan mode")
    return list(pairwise(range(0, COUNT, 1 if mode == "full" else 3)))


def requested(pairs):
    return sorted({i for pair in pairs for i in pair})


def validate(packet, pairs, previous=()):
    require(type(packet) is dict and packet.keys() == {"delivered", "comparisons"}, "packet")
    delivered, records = packet["delivered"], packet["comparisons"]
    require(type(delivered) is list and all(type(i) is int for i in delivered)
            and delivered == sorted(set(requested(pairs))-set(previous)), "access receipt")
    require(type(records) is list and len(records) == len(pairs) > 0, "pair count")
    for row, (a, b) in zip(records, pairs, strict=True):
        require(type(row) is list and len(row) == 3 and type(row[0]) is type(row[1]) is int
                and row[:2] == [a, b], "pair order")
        check(row[2])


def refinement(first):
    validate(first, initial("adaptive"))
    # Include one coarse step of context on both sides. Overlapping requests
    # merge, and no picture outside the flagged neighborhoods is fetched.
    return sorted({(i, i+1) for a, b, obs in first["comparisons"] if obs["refine"]
                   for i in range(max(0, a-3), min(b+3, COUNT-1))})


def _spans(edges):
    """Per continuous run of adjacent frames. Never bridge a sampling gap."""
    opened = None
    for kind, group in groupby(edges, key=lambda row: row[2]["kind"]):
        rows = list(group)
        start, final = rows[0][1], rows[-1][1]
        if kind in ("pan", "fade"):
            # The last changed pair lands on the first frame of the new
            # appearance. A single pair cannot establish a gradual event.
            yield [kind, start, final] if start < final else ["unknown", start, final+1]
        elif kind == "unknown":
            yield ["unknown", start, final+1]
        elif kind == "occlusion":
            if opened is None:
                opened = start
            else:
                yield ["occlusion", opened, start]
                opened = None
    if opened is not None:
        yield ["occlusion", opened, edges[-1][1]+1]


def normalize(mode, packets):
    """Retain initial evidence on disk even where fine comparisons supersede it."""
    require(type(packets) is list and packets, "missing worker reply")
    validate(packets[0], initial(mode))
    follow = refinement(packets[0]) if mode == "adaptive" else []
    require(len(packets) == 1 + bool(follow), "supplement count")
    if follow:
        validate(packets[1], follow, packets[0]["delivered"])
    visited = sorted({i for packet in packets for i in packet["delivered"]})
    records = {(a, b): [a, b, obs] for packet in packets for a, b, obs in packet["comparisons"]}
    points, spans, gaps, run = [], [], [], []
    for a, b in pairwise(visited):
        row = records[a, b]
        kind = row[2]["kind"]
        if b > a+1:
            gaps.append([a, b, kind])
            spans.extend(_spans(run))
            run = []
        else:
            run.append(row)
            if kind in POINTS:
                points.append([kind, b])
    spans.extend(_spans(run))
    return dict(visited=visited, points=points, spans=sorted(spans, key=lambda v: v[1]), gaps=gaps)
