"""Require a complete, current binding and a continuous verified camera interval."""
from dataclasses import dataclass

from rl_timeline.index import FrameKey
from .intervals import Chart, Span
from .plane import Plane, Point, project_point, valid_plane


@dataclass(frozen=True, slots=True)
class Binding:
    """Checked version identifiers, target court and normalized display transform."""
    camera: str
    court: str
    target: str
    direction: str
    rotation: int
    revision: str


@dataclass(frozen=True, slots=True)
class Calibration:
    binding: Binding
    extent: Span     # Declared applicability. May predate a newly discovered cut.
    verified: Span   # Exact stable section when this binding was checked.
    anchors: tuple[FrameKey, ...]
    plane: Plane


def _validate(binding):
    if (type(binding) is not Binding or type(binding.rotation) is not int
            or binding.rotation not in (0, 90, 180, 270)
            or type(binding.direction) is not str
            or binding.direction not in ("baseline-a", "baseline-b", "sideline-a", "sideline-b")
            or any(type(s) is not str or not 0 < len(s) <= 128 or not s.isprintable()
                   or s.strip() != s for s in
                   (binding.camera, binding.court, binding.target, binding.revision))):
        raise ValueError("calibration identity")


def _domain(chart, request, calibration, current):
    if type(chart) is not Chart:
        raise ValueError("camera chart")
    video = chart.video
    start, stop = Span.bounds(request, video)
    section = chart.at(request.start)
    reasons = list(section.blocked)
    if stop > section.stop:
        reasons.append("boundary")
    if current is None:
        reasons.append("inactive")
    else:
        _validate(current)
    if calibration is None:
        return reasons + ["no-calibration"]
    if type(calibration) is not Calibration or type(calibration.anchors) is not tuple:
        raise ValueError("calibration")
    _validate(calibration.binding)
    if current is not None and current != calibration.binding:
        reasons.append("binding")
    a, b = Span.bounds(calibration.extent, video)
    if not a <= start < stop <= b:
        reasons.append("outside")
    if Span.bounds(calibration.verified, video) != (section.start, section.stop):
        reasons.append("recheck")

    # Do not short circuit validation of later frame identities on stale input.
    supported = bool(calibration.anchors)
    for anchor in calibration.anchors:
        i = video.ordinal(anchor)
        if not (a <= i < b and section.start <= i < section.stop):
            supported = False
    if not supported:
        reasons.append("anchor")
    return reasons


def refusals(chart: Chart, request: Span, calibration: Calibration | None,
             current: Binding | None) -> tuple[str, ...]:
    """Empty only for one fully eligible action. Invalid inputs raise ValueError."""
    reasons = _domain(chart, request, calibration, current)
    if calibration is not None and not valid_plane(calibration.plane):
        reasons.append("geometry")
    return tuple(reasons)


def project(chart: Chart, frame: FrameKey, calibration: Calibration | None,
            current: Binding | None, kind: str, point: Point) -> Point | None:
    """Single visible foot contact or landing. Caller supplies live authorization."""
    if type(chart) is not Chart:
        raise ValueError("camera chart")
    i = chart.video.ordinal(frame)
    request = Span.frames(chart.video, i, i + 1)
    if (_domain(chart, request, calibration, current) or type(kind) is not str
            or kind not in ("foot", "landing")):
        return None
    return project_point(calibration.plane, point)
