"""Feed typed successes and individual corruptions to the actual C# reader."""
from base64 import b64encode
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from host import HERE, SOURCES, build, entry, execute, fresh, require


def encode(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def cases():
    requests, expected = [], []
    op, key = "b"*32, "c"*32
    header = dict(head=38, frames=6, stream=0, rotation=90, first="-6000", end="15000",
                  numerator="1", denominator="60000", events=3, sections=2, pending=0, links=0)
    whole = dict(first="-6000", stop=None)
    left = dict(first="-6000", stop="1")
    right = dict(first="1", stop=None)
    cut = dict(span=left, cut="0", reason="cut", level="MANUAL")
    rows = [dict(kind="edit", revision=38, undone=False, **cut),
            dict(kind="adopt", revision=32, scan=30)]
    base = dict(state="history", operation=op, archive="a"*32, fingerprint="d"*64, view="events",
                event=None, offset=0, limit=2, availability="available", summary=header, total=3, rows=rows)

    def add(value, state="invalid", view="events", parent=None, offset=0, initial=False, raw=None):
        if raw is None:
            raw = encode(dict(id=op if initial else key, ok=True, rev=40, result=value))+b"\n"
        requests.append(" ".join(["initial" if initial else "poll", view, "-" if parent is None else str(parent),
                                  str(offset), "2", b64encode(raw).decode()]))
        expected.append(state)

    def mutate(group, obj, **options):
        for name in group:
            for replacement in (None, {}, True, "invalid", 10**12):
                if type(group[name]) is type(replacement) and group[name] == replacement:
                    continue
                changed = deepcopy(obj)
                target = changed
                for part in options.get("path", ()):
                    target = target[part]
                target[name] = replacement
                add(changed, view=options.get("view", "events"))

    running = dict(state="running", phase="waiting", done=0, total=0)
    add(running, "running", initial=True)
    add(running, "running")
    add(dict(state="cancelled"), "cancelled")
    add(dict(state="cancelled"), initial=True)
    add(dict(running, phase="hash"))
    add(dict(running, done=1))
    add(dict(running, total=1))
    add(base, "history")
    add(base, initial=True)
    for category in ("empty", "unsupported"):
        value = dict(base, availability=category, total=0, rows=[], summary=None)
        add(value, "history")
        add(dict(value, total=1))
        add(dict(value, summary=header))
    for code, hint, retry in (("STALE","stale",True), ("BUSY","busy",True), ("INVALID","invalid",False),
                              ("DENIED","denied",False), ("NO_SPACE","space",True), ("MISSING","missing",True),
                              ("UNAVAILABLE","timeout",True), ("UNAVAILABLE","archive",False)):
        err = dict(id=key, ok=False, error=code, retry=retry, hint=hint)
        add(None, "error", raw=encode(err)+b"\n")
        for bad in [dict(err, hint="x"), dict(err, rev=40), dict(err, ok=True), dict(err, id=op)]:
            add(None, raw=encode(bad)+b"\n")

    events = [
        dict(kind="scan", revision=38, level="NORMAL", pending=True,
             counts=dict(scans=4, stable=0, risks=2, opinions=1)),
        dict(kind="remove", revision=38, survey=30),
        dict(kind="link", revision=38, first="0", review=23, survey=None),
        dict(kind="adjust", revision=38, scan=30, index=0, undone=True, span=None),
        dict(kind="undo", revision=38, edit=34),
        dict(kind="survey", revision=38, span=whole, anchors=2, direction="baseline-b", retained=True),
        dict(kind="confirm", revision=38, span=whole)]
    for event in events:
        data = dict(base, rows=[event, rows[1]], summary=dict(header, pending=int(event.get("pending", False)),
                                                              links=int(event["kind"] == "link")))
        add(data, "history")
        for keyname in event:
            incomplete = event.copy()
            del incomplete[keyname]
            add(dict(data, rows=[incomplete, rows[1]]))
        add(dict(data, rows=[dict(event, plane=[]), rows[1]]))

    mutate(base, base)
    mutate(header, base, path=("summary",))
    for field in base:
        add({k:v for k,v in base.items() if k != field})
    for bad in [dict(head=37), dict(head=41), dict(events=4), dict(denominator="0"), dict(numerator="2"),
                dict(denominator="2147483648"), dict(end="-5995"), dict(first="-9223372036854775808"),
                dict(first="-0"), dict(first="+1"), dict(first="0"*5000), dict(first="1.0"),
                dict(first=" 1"), dict(first="1e4"), dict(stream=32), dict(sections=7),
                dict(rotation=91), dict(pending=2), dict(links=2)]:
        add(dict(base, summary=dict(header, **bad)))
    for bad in [dict(span=None), dict(cut=None), dict(cut="1"), dict(cut="-6000"), dict(reason="dismiss"),
                dict(cut="-59999"), dict(level="FINE"), dict(reason="fade"), dict(revision=30),
                dict(revision=39), dict(path="x"), dict(span=dict(first="1", stop="1"))]:
        add(dict(base, rows=[dict(rows[0], **bad),rows[1]]))
    add(dict(base, rows=rows[:1]))
    add(dict(base, rows=rows[::-1]))
    add(dict(base, rows=rows[:1]*2))
    add(dict(base, rows=rows*2))
    add(dict(base, rows=[rows[0], dict(rows[1],scan=32)]))
    add(dict(base, rows=[rows[0], dict(rows[1],scan=1)]))

    sections = [dict(start=0, stop=3, ticks="6001", span=left, blocked=["unscanned","unstable"], cuts=[]),
                dict(start=3, stop=6, ticks="14999", span=right, blocked=[], cuts=["cut","lines"])]
    parts = dict(base, view="sections", total=2, rows=sections)
    add(parts, "history", "sections")
    for bad in [dict(start=1), dict(start=4), dict(stop=5), dict(span=None), dict(ticks="15000"),
                dict(span=dict(first="0",stop=None)), dict(cuts=["cut","cut"]), dict(blocked=["motion","fade"]),
                dict(cuts=["unknown"]), dict(blocked=["cut"]), dict(cuts=["lines","cut"])]:
        add(dict(parts, rows=[sections[0],dict(sections[1],**bad)]), view="sections")

    high = 2**63-1
    for first, end in [(-high, high+high), (high-6,high+1), (-2**60,2**60)]:
        details = dict(header, first=str(first), end=str(end), sections=1)
        row = dict(start=0, stop=6, ticks=str(end-first), span=dict(first=str(first), stop=None),
                   blocked=["unstable"], cuts=[])
        add(dict(parts, summary=details, rows=[row], total=1), "history", "sections")
        add(dict(parts, summary=details, rows=[dict(row,ticks=str(end-first+1))], total=1), view="sections")
    # A cut must leave representable timestamps for every remaining frame,
    # and the final frame must have a valid signed duration.
    for ordinal, tick, end, state in ((1, high, high+11, "invalid"),
                                      (1, high-10, high+11, "history"),
                                      (11, 11, 11+high+1, "invalid"),
                                      (11, 11, 11+high, "history")):
        split = [dict(start=0, stop=ordinal, ticks=str(tick), span=dict(first="0", stop=str(tick)),
                      blocked=["unstable"], cuts=[]),
                 dict(start=ordinal, stop=12, ticks=str(end-tick), span=dict(first=str(tick), stop=None),
                      blocked=["unstable"], cuts=["cut"])]
        add(dict(parts, summary=dict(header, first="0", frames=12, end=str(end)), rows=split), state, "sections")
    for view, child in (("scans",dict(span=left)), ("opinions",dict(cut,level="FINE")),
                        ("risks",dict(span=left,reason="fade")), ("anchors",dict(pts="0"))):
        pair = [dict(child,position=0),dict(child,position=1)]
        if view == "anchors":
            add(dict(base,view=view,rows=pair,event=30,total=2),view=view,parent=30)
            pair[1]["pts"] = "-1"  # Unique, not necessarily chronological.
        page = dict(base,view=view,rows=pair,event=30,total=2)
        add(page, "history", view, 30)
        for values in (pair[:1]*2,pair[::-1],[child,pair[1]]):
            add(dict(page,rows=values),view=view,parent=30)
        add(dict(page,event=31),view=view,parent=30)
        add(dict(page,total=1048577),view=view,parent=30)
        add(dict(page,rows=[dict(pair[0],position=2),dict(pair[1],position=3)],offset=2,total=4),
            "history",view,30,2)
    wire = encode(dict(id=key,ok=True,rev=40,result=base))
    add(None, "history", raw=wire+b"\r\n")
    for bad in (wire,wire+b"\nextra",b"\xef\xbb\xbf"+wire+b"\n",b" "*1048577+b"\n",
                wire.replace(b'"id":',b'"id":"x","id":')+b"\n",
                wire.replace(b'"cut":"0"',b'"cut":null,"cut":"0"')+b"\n",
                wire.replace(b'"rev":40',b'"rev":040')+b"\n",
                wire.replace(b'"rev":40',b'"rev":40.0')+b"\n"):
        add(None,raw=bad)
    return requests, expected


def main():
    entry()
    with ExitStack() as pins:
        run = fresh(pins)
        probe = build(run, "Probe", [*SOURCES,HERE/"Probe.cs"])
        requests, expected = cases()
        data = ("\n".join(requests)+"\n").encode("ascii")
        actual = execute(run, "probe", [probe], data)
        mismatch = [(i,a,b) for i,(a,b) in enumerate(zip(expected, actual)) if a != b]
        require(expected == actual, (len(expected),len(actual),mismatch[:20]))
        print("vectors",len(actual),"negative",actual.count("invalid"),sha256(data).hexdigest())


if __name__ == "__main__":
    main()
