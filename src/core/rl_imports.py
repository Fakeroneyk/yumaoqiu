"""Session-scoped file grants and single-writer import dispatch.

The desktop owns the file picker. Only the host and this process know the path.
The worker owns the archive until it returns its terminal result. Cancellation
signals never wait for storage, media tools or the commit lock.
"""
import base64
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import hashlib
import json
import re
from threading import Event, Lock, Thread
import time

from rl_camera_jobs import CameraJobs
from rl_camera_session import CameraSession
from rl_wire import decode, error
import rl_labels
import rl_quality
from rl_library import relink_hash


_ID = re.compile(r"[0-9a-f]{32}")
_MAX = (1 << 53) - 1
_MODES = ("managed", "reference")
_PHASES = ("waiting", "probe", "copy", "hash", "verify", "retry", "commit")
_QUALITY = ("quality.history", "quality.save", "quality.lookup")
_CODES = ("INVALID", "STALE", "CONFLICT", "BUSY", "NO_SPACE", "MISSING", "DENIED", "UNAVAILABLE")
_HINTS = ("busy", "space", "missing", "denied", "format", "changed", "expired", "archive",
          "stale", "conflict", "tool", "timeout", "invalid", "partial", "cancelled", "origin", "unverified")
_FIELDS = {
    "sample.open": {"fingerprint", "positionMs"},
    "sample.poll": {"operation"},
    "sample.read": {"operation", "offset", "count"},
    "sample.frame": {"operation", "ticks"},
    "sample.close": {"operation"},
    "library.prepare": {"path"},
    "library.locate": {"path", "fingerprint"},
    "library.relink": {"selection", "fingerprint"},
    "library.verify": {"fingerprint"},
    "library.inspect": {"fingerprint"},
    "library.import": {"selection", "mode", "player"},
    "library.query": {"offset"},
    "library.annotate": {"fingerprint", "version", "labels"},
    "library.progress": {"operation"},
    "library.cancel": {"operation"},
}


def _number(value):
    return type(value) is int and 0 <= value <= _MAX


def _identifier(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _require(ok):
    if not ok:
        raise ValueError("invalid command")


def parse(raw):
    obj = decode(raw)
    _require(obj.keys() == {"v", "op", "id", "archive", "rev", "body"})
    op, body = obj["op"], obj["body"]
    _require(type(obj["v"]) is int and obj["v"] == 1 and _identifier(obj["id"])
             and _identifier(obj["archive"]) and _number(obj["rev"]))
    if op == "camera.history":
        from rl_camera_page import validate
        _require(obj["rev"] < 10**12)
        validate(body)
        return obj
    if op in _QUALITY:
        _require(obj["rev"] < 10**12)
        if op == "quality.history":
            rl_quality.query(body)
        else:
            rl_quality.validate(body)
            _require(body["sample"] != obj["id"])
        return obj
    _require(isinstance(op, str) and op in _FIELDS and isinstance(body, dict)
             and (body.keys() == _FIELDS[op] or
                  (op == "library.query" and body.keys() == {"offset", "filters"})))
    if op.startswith("sample."):
        _require(obj["rev"] < 10**12)
        if op == "sample.open":
            _require(type(body["fingerprint"]) is str and re.fullmatch("[0-9a-f]{64}", body["fingerprint"]))
            _require(body["positionMs"] == "end" or _number(body["positionMs"]))
        else:
            _require(_identifier(body["operation"]) and body["operation"] != obj["id"])
            if op == "sample.read":
                _require(type(body["offset"]) is int and 0 <= body["offset"] < 2**63
                         and type(body["count"]) is int and 1 <= body["count"] <= 262144)
            elif op == "sample.frame":
                _require(_number(body["ticks"]) and body["ticks"] <= 1200000)
        return obj
    if op in ("library.locate", "library.relink", "library.verify", "library.inspect"):
        _require(type(body["fingerprint"]) is str and re.fullmatch("[a-f0-9]{64}", body["fingerprint"]))
    if op in ("library.prepare", "library.locate"):
        value = body["path"]
        _require(isinstance(value, str) and value.isascii() and 0 < len(value) <= 43700)
        path = base64.b64decode(value, validate=True).decode("utf8")
        _require(base64.b64encode(path.encode()).decode() == value
                 and re.match(r"^[a-zA-Z]:\\", path) and not any(ord(c) < 32 for c in path))
        body["path"] = path
    elif op in ("library.verify", "library.inspect"):
        pass
    elif op == "library.relink":
        _require(_identifier(body["selection"]) and body["selection"] != obj["id"])
    elif op == "library.import":
        _require(_identifier(body["selection"]) and body["selection"] != obj["id"]
                 and body["mode"] in _MODES and body["player"] is None)
    elif op == "library.query":
        _require(_number(body["offset"]) and body["offset"] <= 2147483647 and body["offset"] % 20 == 0)
        if "filters" in body:
            body["filters"] = rl_labels.from_wire(body["filters"])
    elif op == "library.annotate":
        _require(type(body["fingerprint"]) is str and re.fullmatch("[a-f0-9]{64}", body["fingerprint"])
                 and _number(body["version"]) and body["version"] < 10**12)
        body["labels"] = rl_labels.from_wire(body["labels"])
    else:
        _require(_identifier(body["operation"]))
    return obj


def _ok(key, rev, result):
    return dict(id=key, ok=True, rev=rev, result=result)


def _failure(key, code, hint):
    _require(code in _CODES and hint in _HINTS)
    return dict(id=key, ok=False, error=code,
                retry=code in ("NO_SPACE", "BUSY", "MISSING", "UNAVAILABLE", "STALE"), hint=hint)


def _problem(key, exc):
    code = getattr(exc, "code", None)
    hint = getattr(exc, "hint", None)
    if code in _CODES and hint in _HINTS:
        return _failure(key, code, hint)
    if isinstance(exc, OSError):
        win = getattr(exc, "winerror", None)
        if win in (39, 112) or exc.errno == errno.ENOSPC:
            return error(key, "NO_SPACE")
        if win in (32, 33):
            return error(key, "BUSY")
        if isinstance(exc, FileNotFoundError):
            return _failure(key, "MISSING", "missing")
        if isinstance(exc, PermissionError):
            return error(key, "DENIED")
    return error(key, "UNAVAILABLE")


def _name(value):
    _require(isinstance(value, str) and 0 < len(value) <= 255
             and not value.endswith((" ", "."))
             and not re.search(r"[\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", value)
             and not any(c in '\\/:*?"<>|' or ord(c) < 32 for c in value))
    return base64.b64encode(value.encode("utf8")).decode("ascii")


def _completed(key, rev, result):
    mode, duplicate = result["mode"], result["duplicate"]
    _require(_number(rev) and mode in _MODES and type(duplicate) is bool
             and _number(result["recordings"]) and result["recordings"] > 0
             and re.fullmatch("[a-f0-9]{64}", result["fingerprint"]))
    return _ok(key, rev, dict(state="duplicate" if duplicate else "added", mode=mode,
                              fingerprint=result["fingerprint"], recordings=result["recordings"]))


def _published(req, rev, item):
    if req["op"] != "library.relink":
        return _completed(req["id"], rev, item)
    _require(item["mode"] == "reference" and item["duplicate"] is True
             and item["fingerprint"] == req["body"]["fingerprint"]
             and _number(rev) and _number(item["recordings"]) and item["recordings"] > 0)
    return _ok(req["id"], rev, dict(state="relinked", mode="reference",
                                     fingerprint=item["fingerprint"], recordings=item["recordings"]))


def _payload(body):
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class _Grant:
    archive: str
    rev: int
    key: str
    expires: float
    selection: object
    target: str | None = None


class _Cancelled(Exception):
    pass


class ImportSession:
    """One command reader, at most one background writer; successive runs never overlap."""

    def __init__(self, archive, *, clock=time.monotonic, prepare=None, ingest=None):
        self.archive = archive
        self.clock = clock
        self.prepare = prepare
        self.ingest = ingest
        self.grant = None
        self.issued = set()
        self.job = None
        self.worker = None
        self.stop = Event()
        self.lock = Lock()
        self.last = None
        self.terminal = None
        self.deadline = None
        self.closed = False
        self.sample = None
        self.review = None
        self._camera = CameraSession()
        self.camera_jobs = CameraJobs(self, _problem)

    def __copy__(self):
        raise TypeError("cannot copy a live session or its leases")

    def __deepcopy__(self, memo):
        raise TypeError("cannot copy a live session or its leases")

    # Internal only. The command parser accepts only camera.history.
    def camera_begin(self, archive, rev, fp, head, kind, cancelled):
        return self._camera.begin(self, archive, rev, fp, head, kind, cancelled)

    def camera_scan(self, ticket, cancelled, progress):
        return self._camera.scan(self, ticket, cancelled, progress)

    def camera_observe(self, ticket, keys, deliver, cancelled, progress):
        return self._camera.observe(self, ticket, keys, deliver, cancelled, progress)

    def camera_frame(self, ticket, key, window, selection, cancelled, progress):
        return self._camera.frame(self, ticket, key, window, selection, cancelled, progress)

    def camera_block(self, ticket, frame, offset, cancelled):
        return self._camera.block(self, ticket, frame, offset, cancelled)

    def camera_presented(self, ticket, receipt, window, selection, digest, visible, cancelled):
        return self._camera.presented(self, ticket, receipt, window, selection, digest, visible, cancelled)

    def camera_impact(self, ticket, change, cancelled, progress):
        return self._camera.impact(self, ticket, change, cancelled, progress)

    def camera_impact_page(self, ticket, result, body, cancelled):
        return self._camera.impact_page(self, ticket, result, body, cancelled)

    def camera_prepare(self, ticket, op, change, cancelled, progress):
        return self._camera.prepare(self, ticket, op, change, cancelled, progress)

    def camera_cancel(self, *, _failed=None):
        self.camera_jobs._revoke(failed=_failed)

    @contextmanager
    def command(self):
        with self.camera_jobs.command() as idle, self._camera.command() as available:
            yield idle and available

    @property
    def busy(self):
        return self._camera.busy or (self.worker is not None and self.worker.is_alive())

    def wait(self, timeout=None):
        if self._camera.busy:
            self._camera.wait(timeout)
        elif self.worker is not None:
            self.worker.join(timeout)
        return not self.busy

    def close(self):
        self.closed = True
        self.camera_cancel()
        self.grant = None
        self.review = None
        self.stop.set()
        if self.sample is not None:
            self.sample.cancel()
        self.camera_jobs.close()
        # Never release the writer lease while a publishing worker still owns it.
        self.wait()
        self.job = self.terminal = None

    def _progress(self, phase, done, total):
        _require(phase in _PHASES and _number(done) and _number(total) and done <= total)
        with self.lock:
            self.last = _ok(self.job["id"], self.job["rev"],
                            dict(state="running", phase=phase, done=done, total=total))

    def _run(self, selection, request_hash):
        task = self.job
        key, rev = task["id"], task["rev"]
        saved = None

        def publish(item):
            nonlocal saved
            if saved is not None:
                raise RuntimeError("duplicate publication")
            if self.stop.is_set():
                raise _Cancelled
            try:
                if task["op"] == "library.relink":
                    body = task["body"]
                    saved = self.archive.library_relink(task["archive"], rev, key, body["selection"],
                                                        body["fingerprint"], item, self.stop.is_set)
                else:
                    saved = self.archive.library_commit(task["archive"], rev, key, request_hash,
                                                         item, self.stop.is_set)
            except Exception:
                # The manifest rename is the commit point. A failing receipt rename
                # can leave an already published result. Only return it after the
                # archive validates the entire revision and repairs the receipt.
                saved = self.archive.library_find(task["archive"], key, request_hash)
                if saved is None:
                    raise
            return saved

        try:
            if task["op"] == "camera.history":
                def interrupted():
                    return self.stop.is_set() or self.clock() >= self.deadline

                page = self.archive.camera_page(task["archive"], rev, task["body"], interrupted)
                answer = _ok(key, rev, dict(page, operation=key, archive=task["archive"]))
            elif task["op"] in ("library.verify", "library.inspect"):
                inspecting = task["op"] == "library.inspect"
                read = self.archive.library_inspect if inspecting else self.archive.library_verify
                item = read(task["archive"], rev, task["body"]["fingerprint"], self.stop.is_set, self._progress)
                if self.stop.is_set():
                    raise _Cancelled
                answer = _ok(key, rev, dict(item, state="inspected" if inspecting else "verified"))
            else:
                transfer = self.ingest
                if transfer is None:
                    from rl_ingest import ingest
                    transfer = ingest
                mode = "reference" if task["op"] == "library.relink" else task["body"]["mode"]
                transfer(selection, mode, self.stop.is_set, self._progress, publish)
                if saved is None:
                    raise RuntimeError("no publication")
                answer = _published(task, *saved)
        except Exception as exc:
            # A post-commit cleanup failure or late cancel must not hide a published result.
            answer = _problem(key, exc)
            if saved is not None:
                try:
                    answer = _published(task, *saved)
                except (TypeError, KeyError, ValueError):
                    answer = error(key, "UNAVAILABLE")
            elif isinstance(exc, _Cancelled) or (answer["hint"] == "cancelled" and self.stop.is_set()):
                answer = _ok(key, rev, dict(state="cancelled"))
        with self.lock:
            self.terminal = answer

    def _poll(self, req):
        key, target = req["id"], req["body"]["operation"]
        cancel = req["op"] == "library.cancel"
        grant = self.grant
        if cancel and grant and (target, req["archive"], req["rev"]) == (grant.key, grant.archive, grant.rev):
            self.grant = None
            return _ok(key, grant.rev, dict(state="cancelled"))
        task = self.job
        if (not task or target != task["id"] or req["archive"] != task["archive"]
                or req["rev"] != task["rev"]):
            return error(key, "DENIED")
        if cancel:
            self.stop.set()
        with self.lock:
            # Publishing a terminal reply also promises that the next query
            # can run. A worker may still be unwinding after storing its answer.
            if self.busy:
                return dict(self.last, id=key)
            answer = self.terminal
        if task["op"] == "camera.history":
            # One delivery only. Cancellation also discards an uncollected page.
            worker, stop, deadline = self.worker, self.stop, self.deadline
            self.job = self.terminal = None
            if answer["ok"] and not stop.is_set() and self.clock() < deadline:
                try:
                    self.archive.camera_current(task["rev"])
                except Exception as exc:
                    answer = _problem(key, exc)
            # Even the single successor probe can cross the delivery deadline.
            if self.closed or self.worker is not worker or self.stop is not stop:
                return error(key, "DENIED")
            if stop.is_set():
                return _ok(key, task["rev"], dict(state="cancelled"))
            if self.clock() >= deadline:
                return _failure(key, "UNAVAILABLE", "timeout")
        return dict(answer, id=key)

    def _query(self, key, rev, status, offset, filters=None):
        if filters is None:
            rows = self.archive.library_rows(status["archive"], rev, offset, 20)
        else:
            result = self.archive.library_search(status["archive"], rev, offset, filters)
            rows = result["rows"]
            _require(result.keys() == {"offset", "recordings", "matched", "rows"}
                     and type(result["offset"]) is int and result["offset"] == offset
                     and _number(result["recordings"]) and result["recordings"] == status["recordings"]
                     and _number(result["matched"]) and result["matched"] <= result["recordings"]
                     and len(rows) == min(20, max(0, result["matched"] - offset)))
        _require(isinstance(rows, list) and len(rows) <= 20)
        page = []
        for row in rows:
            _require(row["mode"] in _MODES and _number(row["size"]) and row["size"] > 0
                     and re.fullmatch("[a-f0-9]{64}", row["fingerprint"]))
            page.append(dict(name=_name(row["name"]), mode=row["mode"], size=row["size"],
                             fingerprint=row["fingerprint"]))
            if filters is not None:
                version, prior = row["version"], row["prior"]
                _require(row.keys() == {"name", "mode", "size", "fingerprint", "labels", "version", "prior"}
                         and _number(version) and version <= rev and (prior is None) == (version == 0)
                         and (version or not any(row["labels"].values())))
                page[-1].update(version=version, labels=rl_labels.to_wire(row["labels"]),
                                prior=None if prior is None else rl_labels.to_wire(prior))
        _require(len({t["fingerprint"] for t in page}) == len(page))
        reply = dict(recordings=status["recordings"], offset=offset, rows=page)
        if filters is not None:
            reply["matched"] = result["matched"]
        return _ok(key, rev, reply)

    def _annotate(self, key, archive, revision, body):
        from rl_library import annotation_hash
        if self.grant is not None:
            return error(key, "BUSY")
        if key in self.issued:
            # A used grant cannot authorize a new write. A durable commit,
            # however, still owns its operation ID and its replay result.
            saved = self.archive.library_find(archive, key, annotation_hash(archive, body))
            if saved is None:
                return error(key, "DENIED")
        else:
            try:
                saved = self.archive.library_annotate(archive, revision, key, body)
            except Exception:
                # A receipt can fail after the atomic commit. Recover by the same
                # operation and payload, never issue a second write on uncertainty.
                saved = self.archive.library_find(archive, key, annotation_hash(archive, body))
                if saved is None:
                    raise
        rev, item = saved
        _require(item.keys() == {"fingerprint", "version", "recordings"}
                 and item["fingerprint"] == body["fingerprint"]
                 and _number(item["version"]) and item["version"] == rev and rev > body["version"]
                 and _number(item["recordings"]) and item["recordings"] > 0)
        return _ok(key, rev, item)

    def _quality(self, req, current):
        key, archive, rev = req["id"], req["archive"], req["rev"]
        body, op = req["body"], req["op"]
        if op == "quality.history":
            if current != rev:
                return _failure(key, "STALE", "stale")
            result = self.archive.quality_history(archive, rev, body)
            return _ok(key, rev, result)

        # The archive owns durable IDs. Find a previous commit even after a
        # restart, a later revision or loss of the short-lived sample evidence.
        saved = self.archive.quality_find(archive, key, body)
        if saved is None:
            if op == "quality.lookup":
                return _ok(key, current, dict(state="absent", fingerprint=body["fingerprint"]))
            if current != rev:
                return _failure(key, "STALE", "stale")
            if key in self.issued:
                return error(key, "DENIED")
            if not body["restore"]:
                if self.review is None or not self.review.matches(req):
                    return error(key, "DENIED")
                if self.clock() >= self.review.expires:
                    self.review = None
                    return _failure(key, "DENIED", "expired")
            try:
                saved = self.archive.quality_save(archive, rev, key, body)
            except Exception:
                # Receipt publication can fail after the immutable commit.
                # Resolve this request once and never start another write here.
                saved = self.archive.quality_find(archive, key, body)
                if saved is None:
                    raise
            self.review = None
        rev, item = saved
        _require(item.keys() == {"state", "fingerprint", "version", "recordings"}
                 and item["state"] == "saved" and item["fingerprint"] == body["fingerprint"]
                 and _number(rev) and _number(item["version"]) and item["version"] == rev
                 and rev > body["version"] and _number(item["recordings"]) and item["recordings"] > 0)
        return _ok(key, rev, item)

    def _sample(self, req):
        from rl_sample_job import SampleJob

        key = req["id"]
        if req["op"] == "sample.open":
            if self.busy or self.grant is not None:
                return error(key, "BUSY")
            if key in self.issued:
                return error(key, "DENIED")
            self.review = None
            self.sample = None
            self.issued.add(key)
            job = SampleJob(self.archive, req, self.clock)
            job.thread.start()
            self.job = None
            self.sample, self.worker = job, job.thread
            result = job.state("running")
        else:
            if self.sample is None or not self.sample.matches(req):
                return error(key, "DENIED")
            result = self.sample.exchange(req)
        return _ok(key, req["rev"], result)

    def handle(self, req):
        with self.command() as available:
            if not available:
                return error(req["id"], "BUSY")
            return self._handle(req)

    def _handle(self, req):
        key, op, body = req["id"], req["op"], req["body"]
        if self.closed:
            return error(key, "DENIED")
        if op.startswith("sample."):
            try:
                return self._sample(req)
            except Exception as exc:
                return _problem(key, exc)
        if self.sample is not None:
            if self.busy:
                return error(key, "BUSY")
            self.review = self.sample.take_review()
            self.sample = None
        if op in ("library.cancel", "library.progress"):
            return self._poll(req)
        if self.busy:
            return error(key, "BUSY")
        if self.job is not None and self.job["op"] == "camera.history":
            self.job = self.terminal = None
        if op in _QUALITY and self.grant is not None:
            return error(key, "BUSY")
        if op not in _QUALITY and op != "library.query":
            self.review = None
        try:
            if op in ("library.inspect", "camera.history"):
                # status() may perform synchronous archive recovery. Inspect
                # validates the archive and revision in a read-only worker.
                if self.grant is not None:
                    return error(key, "BUSY")
                return self._start(req, None, None)
            if op in ("library.prepare", "library.locate"):
                self.grant = None
            rev, status = self.archive.status()
            # An earlier save may have committed even if receipt recovery
            # failed. Never retain evidence from a superseded revision.
            if self.review is not None and self.review.revision != rev:
                self.review = None
            if (req["archive"] != status["archive"] or
                    status["readOnly"] and op not in ("library.query", "library.verify",
                                                       "quality.history", "quality.lookup")):
                self.grant = None
                return error(key, "DENIED")
            if op in _QUALITY:
                return self._quality(req, rev)
            if op == "library.annotate":
                return self._annotate(key, req["archive"], req["rev"], body)
            if op in ("library.import", "library.relink"):
                request_hash = (_payload(body) if op == "library.import" else
                                relink_hash(req["archive"], body["selection"], body["fingerprint"]))
                found = self.archive.library_find(req["archive"], key, request_hash)
                if found is not None:
                    return _published(req, *found)
            if rev != req["rev"]:
                self.grant = None
                return _failure(key, "STALE", "stale")
            if op == "library.query":
                return self._query(key, rev, status, body["offset"], body.get("filters"))
            if op == "library.verify":
                if self.grant is not None:
                    return error(key, "BUSY")
                return self._start(req, None, None)
            if op in ("library.prepare", "library.locate"):
                if key in self.issued:
                    return error(key, "DENIED")
                self.issued.add(key)
                target = body.get("fingerprint")
                if target is not None:
                    size = self.archive.library_reference_size(req["archive"], rev, target)
                if self.prepare is None:
                    from rl_ingest import prepare
                    selection = prepare(body["path"], expected=target)
                else:
                    selection = self.prepare(body["path"])
                _require(_number(selection.size) and selection.size > 0 and _number(selection.free))
                _require(_number(selection.copy_bytes) and selection.copy_bytes <= selection.size)
                if target is not None and selection.size != size:
                    return _failure(key, "CONFLICT", "changed")
                answer = dict(name=_name(selection.name), size=selection.size, free=selection.free,
                              copyBytes=0 if target is not None else selection.copy_bytes)
                self.grant = _Grant(req["archive"], rev, key, self.clock()+300, selection, target)
                return _ok(key, rev, answer)
            grant, self.grant = self.grant, None
            if (not grant or grant.target != body.get("fingerprint")
                    or (req["archive"], rev, body["selection"]) != (grant.archive, grant.rev, grant.key)):
                return error(key, "DENIED")
            if self.clock() >= grant.expires:
                return _failure(key, "DENIED", "expired")
            return self._start(req, grant.selection, request_hash)
        except Exception as exc:
            self.grant = None
            return _problem(key, exc)

    def _start(self, req, selection, request_hash):
        key = req["id"]
        if key in self.issued:
            return error(key, "DENIED")
        self.issued.add(key)
        self.worker = self.terminal = None
        self.job = req
        try:
            self.deadline = self.clock() + 120 if req["op"] == "camera.history" else None
            self.stop = Event()
            self._progress("waiting", 0, 0)
            initial = self.last
            self.worker = Thread(target=self._run, args=(selection, request_hash))
            self.worker.start()
        except Exception:
            if self.worker is not None and self.worker.ident is not None:
                # The thread actually started. Never abandon a potential writer
                # or lose its durable result if startup reports an error late.
                self.stop.set()
                self.worker.join()
                if req["op"] != "camera.history" and self.terminal is not None:
                    return self.terminal
            self.worker = self.job = self.terminal = None
            return error(key, "UNAVAILABLE")
        if req["op"] in ("library.inspect", "camera.history"):
            # Publish the initial ID even if the worker finished immediately.
            return initial
        return self._poll(dict(op="library.progress", archive=req["archive"], rev=req["rev"],
                               id=key, body=dict(operation=key)))
