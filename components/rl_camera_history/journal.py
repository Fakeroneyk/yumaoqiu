"""Append-only camera revision reducer. No path, file, or lock acquisition on disk.

The archive supplies verified bytes and the trusted expected tip on reopen.
For a write it stages this reducer under its writer lock, publishing the new
view only after the enclosing archive commit and receipt have succeeded.
"""
from dataclasses import dataclass
import hashlib
import json
import sys
from threading import RLock

from rl_camera import calibration
from rl_camera.intervals import Cancelled, Evidence, Span, partition
from rl_timeline.index import Timeline
from . import changes, impact, review
from .changes import Adopt, Scan, hex_id, number, require


@dataclass(frozen=True, slots=True)
class Head:
    revision: int
    seal: str


@dataclass(frozen=True, slots=True)
class Access:
    """Supplied by the trusted archive layer. None means no live verified source."""
    archive: str
    revision: int
    head: Head
    video: Timeline | None
    rotation: int
    writable: bool


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _axis(video, archive, rotation):
    require(type(video) is Timeline and type(rotation) is int and rotation in (0, 90, 180, 270),
            "timeline or rotation")
    # Windows Timeline stores signed int64 display ticks and uint32 decode
    # anchors as immutable packed little-endian bytes. No per-frame JSON.
    require(sys.byteorder == "little" and video._pts.itemsize == 8, "timeline packing")
    return _digest(_json(dict(format="camera-axis-1", archive=hex_id(archive, 32),
                              fingerprint=video.fingerprint, stream=video.stream, rotation=rotation,
                              timeBase=str(video.time_base), duration=str(video.duration),
                              pts=_digest(video._timestamps), anchors=_digest(video._anchors))))


def _head(head):
    require(type(head) is Head, "history tip")
    number(head.revision, 0)
    hex_id(head.seal)
    return head


def _poll(cancelled):
    if cancelled is not None:
        require(callable(cancelled), "cancellation")
        value = cancelled()
        require(type(value) is bool, "cancellation")
        if value:
            raise Cancelled()


class Journal:
    """One archive, recording, presentation timeline and display orientation."""

    def __init__(self, video, archive, rotation):
        self._axis = _axis(video, archive, rotation)
        self._video = video
        self._archive = archive
        self._rotation = rotation
        self._lock = RLock()
        self._head = Head(0, self._axis)
        self._view = review.View(partition(video, Evidence()))
        self._operations = {}
        self._scans = {}
        self._scopes = {}
        self._links = {}
        self._writing = False

    @property
    def view(self):
        with self._lock:
            return self._view

    @property
    def head(self):
        with self._lock:
            return self._head

    def records(self):
        with self._lock:
            return tuple(raw for raw, _ in self._operations.values())

    def _live(self, status):
        if type(status) is not Access or type(status.head) is not Head:
            return False
        return (type(status.archive) is str and status.archive == self._archive
                and type(status.rotation) is int and status.rotation == self._rotation
                and status.video is self._video and type(status.writable) is bool
                and type(status.revision) is int and self._head.revision <= status.revision < 10**12
                and type(status.head.revision) is int and type(status.head.seal) is str
                and status.head == self._head)

    def _encode(self, op, action, revision, head):
        number(revision, 0)
        require(_head(head).revision <= revision < 10**12-1, "archive sequence")
        return self._envelope(hex_id(op, 32), changes.dump(self._video, action), revision, head)

    def _envelope(self, op, fields, revision, head):
        return _json(dict(format="camera-review-1", archive=self._archive, axis=self._axis,
                          operation=op, base=revision, previous=head.revision,
                          parent=head.seal, change=fields))

    def prepare(self, op, action, status):
        """Freeze a request for a specific observed archive and camera head."""
        with self._lock:
            require(self._live(status) and status.writable, "inactive writer")
            return self._encode(op, action, status.revision, status.head)

    def _parse(self, raw):
        require(type(raw) is bytes, "request bytes")
        try:
            data = json.loads(raw)
            require(type(data) is dict, "request")
            op, revision = data["operation"], data["base"]
            parent = Head(data["previous"], data["parent"])
            action = changes.load(self._video, data["change"])
            # Canonical equality also rejects duplicate keys, floats in integer
            # fields, alternate encodings, unknown keys and changed identities.
            require(self._encode(op, action, revision, parent) == raw, "request mismatch")
        except (KeyError, RecursionError, TypeError) as exc:
            raise ValueError("request format") from exc
        return op, revision, parent, action

    def find(self, raw):
        """Exact prior request lookup. A reused operation ID is a conflict."""
        with self._lock:
            op = self._parse(raw)[0]
            prior = self._operations.get(op)
            if prior is None:
                return None
            require(prior[0] == raw, "operation conflict")
            return prior[1]

    def current_risk(self, scan, index):
        with self._lock:
            return review.current_risk(self._view, self._scans, scan, index)

    def preview(self, scan):
        """Return the prospective chart, not a usable camera or court binding."""
        with self._lock:
            return review.advance(self._view, Adopt(number(scan)), self._scans, 0, None,
                                  self._rotation, self._archive, None, None)

    def _check_scopes(self, action):
        # Scope belongs to the event identity for its entire lifetime,
        # including undone decisions, unaccepted scans and recovered history.
        opinions = ()
        if type(action) is Scan:
            opinions = action.evidence.opinions
        elif type(action) is changes.Edit:
            opinions = (action.opinion,)
        additions = {}
        for opinion in opinions:
            old = self._scopes.get(opinion.event, opinion.scope)
            require(old == opinion.scope, "event scope changed")
            additions[opinion.event] = opinion.scope
        return additions

    def impact(self, action, live, *, read_page=None, cancelled=None, limit=None):
        """Compare one manual choice against this exact writer and head, without an operation."""
        with self._lock:
            require(callable(live) and not self._writing, "writer")
            self._writing = True
            try:
                _poll(cancelled)
                status = live()
                require(self._live(status) and status.writable and status.revision < 10**12-1,
                        "inactive writer")
                require(type(action) is not Scan, "manual choice required")
                fields = changes.dump(self._video, action)
                if limit is not None:
                    # Size of the canonical envelope. The final operation adds
                    # exactly 32 ASCII characters inside an existing JSON string.
                    empty = self._envelope("", fields, status.revision, status.head)
                    require(type(limit) is int and len(empty)+32 <= limit, "event limit")
                choice = changes.load(self._video, fields)
                self._check_scopes(choice)
                _poll(cancelled)
                next_view = review.advance(self._view, choice, self._scans, status.revision+1,
                                           impact._PROPOSED, self._rotation, self._archive,
                                           read_page, cancelled)
                result = impact.compare(status, fields["kind"], choice, self._view, next_view,
                                        self._scans, self._operations, self._links, lambda: _poll(cancelled))
                _poll(cancelled)
                current = live()
                require(self._live(current) and current.writable and current.revision == status.revision,
                        "stale writer")
                _poll(cancelled)
                return result
            finally:
                self._writing = False

    def _append(self, raw, live, read_page, cancelled):
        _poll(cancelled)
        op, base, parent, action = self._parse(raw)
        require(parent == self._head and op not in self._operations, "stale or reused operation")

        def check():
            if live is not None:
                status = live()
                require(self._live(status) and status.writable and status.revision == base,
                        "inactive or stale writer")

        check()
        additions = self._check_scopes(action)
        receipt = Head(base+1, _digest(raw))
        new = review.advance(self._view, action, self._scans, receipt.revision, receipt.seal,
                             self._rotation, self._archive, read_page, cancelled)
        _poll(cancelled)
        check()
        _poll(cancelled)
        self._scopes.update(additions)
        if type(action) is Scan:
            self._scans[receipt.revision] = action
        if type(action) is changes.Link:
            self._links[new.links[-1]] = receipt.revision
        self._operations[op] = raw, receipt
        self._view, self._head = new, receipt
        return receipt

    def commit(self, raw, live, *, read_page=None, cancelled=None):
        """Commit to this in-memory branch only. No implicit retry on conflict."""
        with self._lock:
            require(callable(live) and not self._writing, "writer")
            self._writing = True
            try:
                return self._append(raw, live, read_page, cancelled)
            finally:
                self._writing = False

    @classmethod
    def replay(cls, video, archive, rotation, records, expected, *, read_page=None, cancelled=None):
        """Rebuild a fresh branch. Callers never observe a verified prefix on failure."""
        book = cls(video, archive, rotation)
        _head(expected)
        require(type(records) is tuple, "immutable records")
        for raw in records:
            book._append(raw, None, read_page, cancelled)
        _poll(cancelled)
        require(book.head == expected, "incomplete or changed history")
        return book

    def _selected(self, status, binding):
        if (not self._live(status) or self._view.pending or type(binding) is not calibration.Binding
                or type(binding.rotation) is not int
                or any(type(s) is not str for s in (binding.camera, binding.court, binding.target,
                                                    binding.direction, binding.revision))):
            return None
        return next((c for c in self._view.courts if c.binding == binding), None)

    def refusals(self, status, binding, request: Span):
        with self._lock:
            chosen = self._selected(status, binding)
            return calibration.refusals(self._view.chart, request, chosen, binding if chosen else None)

    def project(self, status, binding, frame, kind, point):
        with self._lock:
            chosen = self._selected(status, binding)
            return calibration.project(self._view.chart, frame, chosen, binding if chosen else None,
                                       kind, point)
