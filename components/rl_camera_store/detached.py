"""Read-only camera history for an unavailable source, after full chain verification."""
from dataclasses import dataclass
from fractions import Fraction
import json

from rl_camera.intervals import Section, Span
from rl_camera_history import changes
from rl_camera_history.journal import Head, Journal, _digest, _poll
from rl_camera_history.review import Association
from rl_timeline.index import FrameKey
from .axis import Scope, _restore


@dataclass(frozen=True, slots=True)
class SurveyNote:
    """Describe a previous calibration without exporting a plane or active binding."""
    court: str
    extent: Span
    anchors: tuple[FrameKey, ...]
    target: str
    direction: str
    parameters: str


@dataclass(frozen=True, slots=True)
class Event:
    revision: int
    kind: str
    detail: (changes.Scan | changes.Adopt | changes.Edit | changes.Adjust | changes.Undo |
             changes.Confirm | SurveyNote | changes.Remove | changes.Link)


@dataclass(frozen=True, slots=True)
class History:
    scope: Scope
    head: Head
    time_base: Fraction
    frames: int
    first_pts: int
    end_pts: int
    events: tuple[Event, ...]
    sections: tuple[Section, ...]
    camera: str | None
    pending: tuple[int, ...]
    adopted: tuple[int, ...]
    active_edits: tuple[int, ...]
    courts: tuple[str, ...]
    links: tuple[Association, ...]


def _describe(video, raw):
    # Only canonical records returned by the fully replayed journal reach here.
    row = json.loads(raw)
    action = changes.load(video, row["change"])
    if type(action) is changes.Survey:
        action = SurveyNote(_digest(raw), action.extent, action.anchors,
                            action.target, action.direction, action.parameters)
    return Event(row["base"] + 1, row["change"]["kind"], action)


def read_history(scope, ref, body, records, expected, *, read_page=None, cancelled=None) -> History:
    """Use one verified archive snapshot, including the d10 page reader and trusted tip.

    No live source grants are accepted. The caller checks global archive ordering
    and authenticates the registration and object references before this call.
    """
    video = _restore(scope, ref, body, cancelled=cancelled)
    book = Journal.replay(video, scope.archive, scope.rotation, records, expected,
                          read_page=read_page, cancelled=cancelled)
    events = []
    for raw in book.records():
        _poll(cancelled)
        events.append(_describe(video, raw))
    view = book.view
    first = video.key_at(0).pts
    end = first + (video.duration / video.time_base).numerator
    history = History(scope, book.head, video.time_base, len(video), first, end,
                      tuple(events), view.chart.sections, view.camera, view.pending,
                      view.adopted, tuple(rev for rev, _ in view.edits),
                      tuple(item.binding.court for item in view.courts), view.links)
    _poll(cancelled)
    return history
