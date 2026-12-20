"""Post-seal calibration challenges. Never provide truth to the scan."""
from source25 import clocks, media, require, t
from guard import Binding, Calibration, CONTROL, P, blocked, iv, project, refusals


def timeline(film):
    axis = film["axis"]
    rows = [(v, i in axis["anchors"], d) for i, (v, d) in
            enumerate(zip(axis["pts"], axis["transport"], strict=True))]
    index = t.Timeline(film["sha256"], 0, clocks.BASE, rows)
    clocks.check_index(axis, index, film["sha256"])
    return index


def exercise(film, truth, observations, cancel=lambda: False):
    """Probe both actual lack of approval and a deliberately stale positive claim."""
    index = timeline(film)
    baseline = blocked(index, observations, 0, cancel)
    n = len(index)
    require(not baseline["unvisited"] and baseline["blocked"] == n, "incomplete control")

    def span(a, b):
        return iv.Span.frames(index, a, b)

    whole = span(0, n)
    source = Binding("original", "court", "single", "baseline-a", 0, "old")
    old = Calibration(source, whole, whole, (index.key_at(0),), CONTROL)
    risks = [iv.Risk(span(i-1, i+1), "lines" if label == "lines" else "uncertain")
             for label, i in observations["points"]]
    risks.extend(iv.Risk(span(a, b), {"unknown": "uncertain", "pan": "motion"}.get(k, k))
                 for k, a, b in observations["spans"])
    fresh = iv.partition(index, iv.Evidence(scans=(whole,), risks=tuple(risks)), cancelled=cancel)
    stale = iv.partition(index, iv.Evidence(scans=(whole,), stable=(whole,), risks=tuple(risks)),
                         cancelled=cancel)
    detected = {i for risk in risks for i in range(*risk.span.bounds(index))}
    require(len(detected) == baseline["risk_frames"], "inconsistent risk extent")
    ranges = truth["pan"]+truth["unknown"]
    starts = set(truth["cuts"]) | {a for a, _ in ranges}
    recoveries = {b for _, b in ranges}
    borders = sorted(starts | recoveries | set(truth["latent"]))
    hazard = {i for a, b in ranges for i in range(a, b)}
    for i in truth["cuts"]:
        hazard.update((i-1, i))
    stress = dict(old=[], anchors=[], cross=[])
    # Also challenge the most recent clear pre-event anchor. An unrelated
    # earlier alarm can isolate frame zero without protecting a later anchor.
    steps = sorted(starts)
    recent = dict(anchors=[], cross=[], checks=[[i-1, i, j] for i, j in zip(steps, steps[1:]+[n])])
    # An old whole-clip assertion must not justify any post-change reuse.
    # Record what would happen if that assertion were wrongly trusted.
    for i in range(min(starts, default=n), n):
        media._stop(cancel)
        key = index.key_at(i)
        section = stale.at(key)
        copied = Calibration(source, whole, section.span, old.anchors, CONTROL)
        anchor = max(j for j in steps if j <= i)-1
        local = Calibration(source, whole, section.span, (index.key_at(anchor),), CONTROL)
        for sink, item in ((stress["old"], old), (stress["anchors"], copied), (recent["anchors"], local)):
            require(project(fresh, key, item, source, "landing", P) is None
                    and refusals(fresh, span(i, i+1), item, source), "unverified landing")
            allow = not refusals(stale, span(i, i+1), item, source)
            mapped = project(stale, key, item, source, "landing", P)
            require(mapped == P if allow else mapped is None, "stale permission")
            if allow:
                sink.append(i)
        if i in borders:
            action = span(i-1, i+1)
            require(all(refusals(fresh, action, item, source) for item in (old, copied, local)),
                    "unverified cross-boundary action")
            if any(not refusals(stale, action, item, source) for item in (old, copied)):
                stress["cross"].append(i)
            if not refusals(stale, action, local, source):
                recent["cross"].append(i)

    def ticks(ids):
        return sum(film["axis"]["display"][i] for i in ids)

    return dict(baseline=baseline, borders=borders, recoveries=sorted(recoveries),
                hazard=sorted(hazard), hazard_ticks=ticks(hazard), uncovered=sorted(hazard-detected),
                uncovered_ticks=ticks(hazard-detected), outside_ticks=ticks(detected-hazard),
                stress=stress, recent=recent)
