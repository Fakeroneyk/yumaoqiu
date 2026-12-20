"""Challenge a pre-existing valid mapping with still-unverified evidence."""
from fractions import Fraction

from rl_camera import intervals as iv
from rl_camera.calibration import Binding, Calibration, project, refusals
from rl_camera.plane import Plane
import rl_media as media
from sampling import require


Z, M, U = Fraction(), Fraction(1, 2), Fraction(1)
P = (M, M)
CONTROL = Plane(((Z, Z), (U, Z), (U, U), (Z, U)),
                ((U, Z, Z), (Z, U, Z), (Z, Z, U)),
                ((Z, M), (U, M)), ((P, P),), Z)


def blocked(index, result, rotation, cancel=lambda: False):
    """No approval is possible without stable evidence. Exercise both paths."""
    media._stop(cancel)
    whole = iv.Span.frames(index, 0, len(index))
    binding = Binding("control", "court", "single", "baseline-a", rotation, "original")
    old = Calibration(binding, whole, whole, (index.key_at(0),), CONTROL)
    baseline = iv.partition(index, iv.Evidence(scans=(whole,), stable=(whole,)))
    require(not refusals(baseline, whole, old, binding)
            and project(baseline, index.key_at(len(index)-1), old, binding, "foot", P) == P, "control")

    ids = set(result["visited"])
    scans = tuple(iv.Span.frames(index, i, i+1) for i in sorted(ids))
    risks = []
    for kind, i in result["points"]:
        reason = "lines" if kind == "lines" else "uncertain"
        risks.append(iv.Risk(iv.Span.frames(index, i-1, i+1), reason))
    for kind, a, b in result["spans"]:
        reason = {"unknown": "uncertain", "pan": "motion"}.get(kind, kind)
        risks.append(iv.Risk(iv.Span.frames(index, a, b), reason))
    for a, b, _ in result["gaps"]:
        risks.append(iv.Risk(iv.Span.frames(index, a+1, b), "uncertain"))
    # An unconfirmed candidate is a review risk, not an accepted cut.
    chart = iv.partition(index, iv.Evidence(scans=scans, risks=tuple(risks)), cancelled=cancel)
    # Verify that each hazard still blocks the old mapping when an old
    # whole-clip stability claim is present as a separate positive control.
    stale = iv.partition(index, iv.Evidence(scans=scans, stable=(whole,), risks=tuple(risks)),
                         cancelled=cancel)
    hazard_frames = {i for r in risks for i in range(*r.span.bounds(index))}
    failures = stale_blocked = anchor_rechecks = 0
    changed = bool(hazard_frames) or len(ids) != len(index)
    for i in range(len(index)):
        media._stop(cancel)
        key = index.key_at(i)
        section = chart.at(key)
        require(("unscanned" in section.blocked) == (i not in ids), "access mismatch")
        segment = stale.at(key)
        if i in hazard_frames or i not in ids:
            require(segment.blocked, "stale positive evidence")
        if changed:
            require(project(stale, key, old, binding, "foot", P) is None
                    and refusals(stale, iv.Span.frames(index, 0, i+1), old, binding),
                    "old whole-clip calibration")
            stale_blocked += 1
        if segment.start and not segment.blocked:
            moved = Calibration(binding, whole, segment.span, old.anchors, CONTROL)
            require(refusals(stale, iv.Span.frames(index, i, i+1), moved, binding) == ("anchor",)
                    and project(stale, key, moved, binding, "foot", P) is None, "stale anchor")
            anchor_rechecks += 1
        failures += int(project(chart, key, old, binding, "foot", P) is not None)
        require(refusals(chart, iv.Span.frames(index, 0, i+1), old, binding), "action authorization")
    require(failures == 0, "unverified mapping")
    return dict(positive_controls=1, blocked=len(index), unvisited=len(index)-len(ids),
                stale_blocked=stale_blocked, anchor_rechecks=anchor_rechecks,
                risk_frames=len(hazard_frames), scanned_ticks=chart.scanned_ticks,
                sections=[[s.start, s.stop, list(s.blocked)] for s in chart.sections])
