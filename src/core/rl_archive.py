"""One Windows writer. Reads legacy snapshots and publishes immutable import deltas."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import re
from threading import RLock, current_thread
from uuid import uuid4

import rl_files as files
import rl_quality as quality
from rl_library import (
    ID as _ID, HASH as _HASH, Catalog, LibraryError, argument, checked, check_cancel,
    digest as _digest, encode as _encode, read_json as _read_json,
    publishing, require as _require, valid_id, write_new as _write_new,
)
from rl_wire import TOKEN
from rl_library import annotation_hash, relink_hash, valid_hash
from rl_labels import clean


_NAME = re.compile(r"[0-9]{12}\.json")
_TEMP = re.compile(r"\.[0-9a-f]{32}\.tmp")
_LAYOUT = {"manifest.json", "commits", "receipts", "writer.lock"}


def _receipt(archive, rev, digest):
    return _encode({"archive": archive, "rev": rev, "sha256": digest})


def _initialize(root, *, create_camera=False):
    # Publish the complete directory in one same-volume Windows rename.
    # A crash before publication leaves only unreferenced bootstrap files.
    stage = root.with_name(f".archive-{uuid4().hex}.new")
    files.native(stage).mkdir()
    with files.pin(stage):
        archive = uuid4().hex
        features = ["recordingLabels", "recordingQuality"]
        if create_camera:
            features.append("cameraHistory")
        manifest = _encode({"archive": archive, "format": 1, "features": features})
        _write_new(stage / "manifest.json", manifest)
        _write_new(stage / "writer.lock", b"\x00")
        state = {"archive": archive, "format": 1, "rev": 0, "parent": _digest(manifest),
                 "operation": "initialize", "recordings": []}
        first = _encode({"state": state, "sha256": _digest(_encode(state))})
        for kind, data in (("commits", first), ("receipts", _receipt(archive, 0, _digest(first)))):
            folder = stage / kind
            files.native(folder).mkdir()
            with files.pin(folder):
                _write_new(folder / "000000000000.json", data)
    try:
        files.native(stage).rename(files.native(root))
    except (FileExistsError, PermissionError):
        # A concurrent first launch may have published first. Only open the winner.
        # Never replace its archive or try to clean up ambiguous data.
        files.native(root).lstat()


def _names(directory):
    result = []
    for name in os.listdir(files.native(directory)):
        if not _TEMP.fullmatch(name):
            _require(_NAME.fullmatch(name))
            result.append(name)
    result.sort()
    for rev, name in enumerate(result):
        _require(name == f"{rev:012}.json")
    return result


@contextmanager
def _history():
    # Keep the validated chain stable across both renames. Raw Win32 handles
    # avoid exhausting the CRT descriptor table on long histories. Short-lived
    # streams may reopen each path for reads only after its identity is pinned.
    handles = {}

    def protect(path, *, directory=False):
        if path not in handles:
            handles[path] = files._acquire(path, directory=directory)
        return path

    try:
        yield protect
    finally:
        while handles:
            files._close(handles.popitem()[1])


def _check_revision(envelope, archive, rev, parent, catalog, previous_count, verify_copy, protect):
    _require(envelope.keys() == {"state", "sha256"})
    state = envelope["state"]
    _require(isinstance(state, dict) and {"format", "archive", "rev", "parent"} <= state.keys())
    _require(_digest(_encode(state)) == envelope["sha256"] and state["parent"] == parent)
    _require(type(state["rev"]) is int and state["rev"] == rev and state["archive"] == archive)
    _require(type(state["format"]) is int)
    if state["format"] == 5:
        import rl_camera_archive as camera
        _require(rev > 0 and previous_count == len(catalog.rows))
        camera.apply(catalog, state, protect)
        return len(catalog.rows)
    if state["format"] in (2, 3, 4):
        _require(rev > 0 and previous_count == len(catalog.rows))
        if state["format"] == 4:
            catalog.apply_quality(state, protect)
        elif state["format"] == 3:
            catalog.apply_annotation(state, protect)
        else:
            catalog.apply(state, verify_copy, protect)
        return len(catalog.rows)
    _require(state["format"] == 1 and not catalog.operations)
    _require(state.keys() == {"format", "archive", "rev", "operation", "recordings", "parent"})
    _require(isinstance(state["operation"], str) and TOKEN.fullmatch(state["operation"]))
    media = state["recordings"]
    _require(isinstance(media, list))
    _require(all(isinstance(x, str) and _HASH.fullmatch(x) for x in media))
    _require(len(set(media)) == len(media))
    if rev == 0:
        _require(not media and state["operation"] == "initialize")
    return len(media)


class Archive:
    def __init__(self, *, create_camera=False):
        argument(type(create_camera) is bool)
        self._create_camera = create_camera
        self._camera_intent = self._camera_handoff = None
        self._camera_busy = False
        self._page_cache = None
        self._page_owner = None
        self._pins = ExitStack()
        self._root = Path.cwd() / "archive"
        self._writer = None
        self._last = None
        self._lock = RLock()
        self._closed = False

    def __copy__(self):
        raise TypeError("cannot copy a live session or its leases")

    def __deepcopy__(self, memo):
        raise TypeError("cannot copy a live session or its leases")

    def close(self):
        with self._lock:
            self._closed = True
            self._camera_intent = self._camera_handoff = None
            self._page_cache = None
            self._page_owner = None
            self._pins.close()

    def _open(self):
        root = self._root
        work = root.parent
        files.require_local(work)
        with ExitStack() as pins:
            for part in reversed(work.parents):
                if part != Path(work.anchor):
                    pins.enter_context(files.pin(part))
            pins.enter_context(files.pin(work))
            try:
                files.native(root).lstat()
            except FileNotFoundError:
                _initialize(root, create_camera=self._create_camera)
            pins.enter_context(files.pin(root))
            for kind in ("commits", "receipts"):
                pins.enter_context(files.pin(root / kind))
            self._writer = pins.enter_context(files.lease(root / "writer.lock"))
            self._pins = pins.pop_all()

    def status(self):
        with self._lock:
            rev, info, _ = self._scan()
            return rev, info

    def _scan(self):
        with ExitStack() as pins:
            return self._replay(pins)

    def _replay(self, pins, *, inspection_cancelled=None, require_receipts=False):
        _require(not self._closed)
        # Inspection reads only an already-open, fully receipted archive.
        # Normal status/refresh owns initialization and crash recovery.
        if inspection_cancelled is not None:
            check_cancel(inspection_cancelled)
            _require(self._writer is not None)
        if self._writer is None:
            self._open()
        protect = pins.enter_context(_history())
        root = self._root
        layout = set(os.listdir(files.native(root)))
        _require(layout == _LAYOUT or layout == _LAYOUT | {"videos"})
        if "videos" in layout:
            protect(root / "videos", directory=True)
        meta, parent = _read_json(protect(root / "manifest.json"))
        declared = meta.keys() == {"archive", "format", "features"}
        cameras = declared and meta["features"] == ["recordingLabels", "recordingQuality", "cameraHistory"]
        reviews = cameras or (declared and meta["features"] == ["recordingLabels", "recordingQuality"])
        editable = reviews or (declared and meta["features"] == ["recordingLabels"])
        _require(editable or meta.keys() == {"archive", "format"})
        _require(type(meta["format"]) is int and meta["format"] == 1)
        archive = meta["archive"]
        _require(isinstance(archive, str) and _ID.fullmatch(archive))
        commits = _names(root / "commits")
        receipts = _names(root / "receipts")
        if len(receipts) > len(commits):
            # Another process can advance the revision during the two listings.
            commits = _names(root / "commits")
        _require(commits and len(commits) - len(receipts) in (0, 1))
        if inspection_cancelled is not None or (require_receipts and not self._writer):
            _require(len(commits) == len(receipts))
        if self._last:
            old_rev, _ = self._last
            _require(len(commits) > old_rev)
        catalog = Catalog(root, editable_labels=editable, editable_quality=reviews)
        if cameras:
            catalog.cameras = {}
        count = 0
        for rev, name in enumerate(commits):
            if inspection_cancelled is not None:
                check_cancel(inspection_cancelled)
            row, digest = _read_json(protect(root / "commits" / name))
            count = _check_revision(row, archive, rev, parent, catalog, count,
                                    verify_copy=rev >= len(receipts), protect=protect)
            if self._last and self._last[0] == rev:
                _require(digest == self._last[1])
            receipt = _receipt(archive, rev, digest)
            target = root / "receipts" / name
            if rev < len(receipts):
                _require(files.read(protect(target), len(receipt)) == receipt)
            elif self._writer:
                # Only a fully validated final commit with a missing receipt is repairable.
                if catalog.cameras:
                    import rl_camera_archive as camera
                    camera.verify_all(catalog)
                temp = target.with_name(f".{uuid4().hex}.tmp")
                _write_new(temp, receipt)
                with publishing(temp, target, receipt):
                    pass
            parent = digest
        self._last = rev, digest
        return rev, {"archive": archive, "readOnly": not self._writer, "recordings": count}, catalog

    def _current(self, archive, *, inspection_cancelled=None, require_receipts=False):
        argument(valid_id(archive))
        with ExitStack() as pins:
            rev, info, catalog = self._replay(pins, inspection_cancelled=inspection_cancelled,
                                               require_receipts=require_receipts)
        if archive != info["archive"]:
            raise LibraryError("DENIED", "denied")
        # M0 never published recordings. Synthetic legacy snapshots may have a
        # count but no trustworthy metadata, so never fabricate recording rows.
        _require(info["recordings"] == len(catalog.rows))
        return rev, catalog

    @checked
    def library_find(self, archive, op, request_hash):
        _, catalog = self._current(archive)
        return catalog.find(op, request_hash)

    @checked
    def library_rows(self, archive, rev, offset, limit):
        argument(type(rev) is int and 0 <= rev < 10 ** 12)
        current, catalog = self._current(archive)
        if current != rev:
            raise LibraryError("STALE", "stale")
        return catalog.page(offset, limit)

    @checked
    def library_search(self, archive, rev, offset, filters):
        argument(type(rev) is int and 0 <= rev < 10**12)
        current, catalog = self._current(archive)
        if current != rev:
            raise LibraryError("STALE", "stale")
        try:
            return catalog.labels.page(catalog.rows, offset, filters)
        except ValueError:
            raise LibraryError("INVALID", "invalid") from None

    @checked
    def library_annotate(self, archive, rev, op, item):
        argument(type(item) is dict and item.keys() == {"fingerprint", "version", "labels"}
                 and valid_hash(item["fingerprint"]) and type(item["version"]) is int
                 and 0 <= item["version"] < 10**12)
        try:
            body = dict(item, labels=clean(item["labels"]))
        except ValueError:
            raise LibraryError("INVALID", "invalid") from None
        return self._commit(archive, rev, op, annotation_hash(archive, body), body, lambda: False, kind=3)

    @staticmethod
    def _quality_input(body, *, reading=False):
        try:
            if reading:
                quality.query(body)
            else:
                quality.validate(body)
        except ValueError:
            raise LibraryError("INVALID", "invalid") from None

    @checked
    def quality_history(self, archive, rev, body):
        argument(type(rev) is int and 0 <= rev < 10**12)
        self._quality_input(body, reading=True)
        current, catalog = self._current(archive, require_receipts=True)
        if current != rev:
            raise LibraryError("STALE", "stale")
        catalog.recording(body["fingerprint"])
        return catalog.quality.page(body, catalog.editable_quality)

    @checked
    def quality_find(self, archive, op, body):
        self._quality_input(body)
        argument(valid_id(op) and op != body["sample"])
        _, catalog = self._current(archive, require_receipts=True)
        result = catalog.find(op, quality.request_hash(archive, body))
        if result is not None and result[1].get("state") != "saved":
            raise LibraryError("CONFLICT", "conflict")
        return result

    @checked
    def quality_save(self, archive, rev, op, body):
        self._quality_input(body)
        argument(valid_id(archive) and valid_id(op) and op != body["sample"])
        # Snapshot the validated nested maps before the first filesystem call.
        body = dict(body, clip=body["clip"].copy(), answers=body["answers"].copy())
        return self._commit(archive, rev, op, quality.request_hash(archive, body), body,
                            lambda: False, kind=4)

    @contextmanager
    def _camera_snapshot(self, archive, *, writer=False):
        argument(valid_id(archive))
        if writer and self._camera_busy:
            raise LibraryError("BUSY", "busy")
        if writer:
            self._camera_busy = True
        try:
            with ExitStack() as pins:
                rev, info, catalog = self._replay(pins, require_receipts=True)
                if (archive != info["archive"] or catalog.cameras is None
                        or (writer and info["readOnly"])):
                    raise LibraryError("DENIED", "denied")
                _require(info["recordings"] == len(catalog.rows))
                yield rev, catalog
        finally:
            if writer:
                self._camera_busy = False

    @checked
    def camera_page(self, archive, rev, body, cancelled):
        """Only the asynchronous reader uses this path. Never initialize or repair."""
        import rl_camera_page
        # Discard on failure. The reentrant lock permits a callback to replace
        # this request, in which case the older call must not return or publish.
        previous, self._page_cache = self._page_cache, None
        owner = self._page_owner = object()
        writer = self._writer
        argument(valid_id(archive) and type(rev) is int and 0 <= rev < 10**12 and callable(cancelled))
        rl_camera_page.validate(body)
        body = body.copy()
        with ExitStack() as pins:
            current, info, catalog = self._replay(pins, inspection_cancelled=cancelled,
                                                 require_receipts=True)
            if archive != info["archive"]:
                raise LibraryError("DENIED", "denied")
            if current != rev:
                raise LibraryError("STALE", "stale")
            _require(info["recordings"] == len(catalog.rows))
            fp = body["fingerprint"]
            catalog.recording(fp)
            history = candidate = None
            if catalog.cameras is not None:
                import rl_camera_archive as camera
                history, candidate = camera.page_history(catalog, fp, cancelled, self._last, writer, previous)
            result = rl_camera_page.page(body, history, catalog.cameras is not None, cancelled)
            check_cancel(cancelled)
            self.camera_current(rev)
        if self._page_owner is not owner or self._writer is not writer:
            raise LibraryError("DENIED", "cancelled")
        self._page_cache = candidate
        return result

    @checked
    def camera_current(self, rev):
        """Pinned append-only log. Probe one successor without replaying on the command reader."""
        _require(not self._closed and self._last is not None)
        if self._last[0] == rev:
            path = self._root / "commits" / f"{rev + 1:012}.json"
            try:
                files.native(path).lstat()
            except FileNotFoundError:
                return
        raise LibraryError("STALE", "stale")

    @checked
    def camera_history(self, archive, rev, fingerprint, cancelled=lambda: False):
        """Read historical notes and references only. Does not grant access to media."""
        import rl_camera_archive as camera
        argument(type(rev) is int and 0 <= rev < 10**12 and callable(cancelled))
        with self._camera_snapshot(archive) as (current, catalog):
            if current != rev:
                raise LibraryError("STALE", "stale")
            return camera.history(catalog, fingerprint, cancelled)

    @checked
    def camera_find(self, archive, op, fingerprint, raw):
        """Receipt recovery never requires a connected source or initiates a save."""
        import rl_camera_archive as camera
        request_hash = camera.request(archive, fingerprint, raw)
        with self._camera_snapshot(archive) as (_, catalog):
            hit = catalog.find(op, request_hash, camera=True)
            if hit:
                camera.history(catalog, fingerprint, lambda: False)
            return hit

    @contextmanager
    def _camera_admission(self, archive, cancelled, lease=None):
        """Already-open writer only. No initialization or missing-receipt repair."""
        from rl_camera_archive import SourceLease
        if self._closed or not self._writer:
            raise LibraryError("DENIED", "denied")
        if self._camera_busy:
            raise LibraryError("BUSY", "busy")
        argument(callable(cancelled))

        def revoked():
            if self._closed or not self._writer:
                return True
            stopped = cancelled()
            return stopped is not False or self._closed or not self._writer

        self._camera_busy = True
        try:
            with ExitStack() as pins:
                # No caller can release the source from its cancellation hook.
                argument(lease is None or type(lease) is SourceLease)
                source = SourceLease()
                pins.callback(source.close)
                rev, info, catalog = self._replay(pins, inspection_cancelled=revoked, require_receipts=True)
                if info["archive"] != archive or info["readOnly"] or catalog.cameras is None:
                    raise LibraryError("DENIED", "denied")
                _require(info["recordings"] == len(catalog.rows))
                yield catalog, revoked, source
                check_cancel(revoked)
                self.camera_current(rev)
                if lease is not None:
                    source.handoff(lease)
        finally:
            self._camera_busy = False

    @checked
    def camera_admit(self, archive, rev, fp, head, kind, cancelled):
        """Capture the exact global and per-recording tips in this writer only."""
        import rl_camera_archive as camera
        argument(type(archive) is str and valid_id(archive) and type(fp) is str and valid_hash(fp)
                 and type(rev) is int and 0 <= rev < 10**12 - 1)
        with self._camera_admission(archive, cancelled) as (catalog, revoked, _):
            self._camera_intent = self._camera_handoff = None
            intent = camera.admit(catalog, archive, self._last, rev, fp, head, kind, revoked)
        token = object()
        self._camera_intent = token, intent, None
        return token

    @contextmanager
    def _camera_delivery(self, revision, ticket, revoked, *, prepared=False):
        # A connection can wait for another archive operation between preparing
        # the request and returning it. Do not run outside hooks after checking.
        with self._lock:
            if self._closed or not self._writer:
                raise LibraryError("DENIED", "denied")
            self.camera_current(revision)
            # The successor probe can block. Sample the clock after that I/O,
            # then check for reentrant changes without another external call.
            check_cancel(revoked)
            yield self._camera_authority(revision, ticket, prepared=prepared)

    def _camera_authority(self, revision, ticket, *, prepared=False):
        """Caller holds the archive lock. No I/O or hooks after the last clock sample."""
        if self._closed or not self._writer:
            raise LibraryError("DENIED", "denied")
        if self._last[0] != revision:
            raise LibraryError("STALE", "stale")
        if prepared:
            # A different connection may have obtained AND consumed its own
            # admission while we waited. An empty slot cannot prove ownership.
            if ticket is None or ticket is not self._camera_handoff:
                raise LibraryError("DENIED", "denied")
            self._camera_handoff = None
        elif self._camera_intent is None or ticket is not self._camera_intent[0]:
            raise LibraryError("DENIED", "denied")
        # Expose the exact verified observation ledger only inside this locked handoff.
        return None if prepared else self._camera_intent[2]

    def _take_camera_intent(self, ticket):
        if self._camera_busy:
            raise LibraryError("BUSY", "busy")
        if self._camera_intent is None or ticket is not self._camera_intent[0]:
            raise LibraryError("DENIED", "denied")
        _, intent, seen = self._camera_intent
        # An unrelated thread must neither use nor consume the holder's ticket.
        if intent.owner is not current_thread():
            raise LibraryError("DENIED", "denied")
        self._camera_intent = None
        return intent, seen

    @checked
    def camera_scan(self, ticket, cancelled, progress, lease=None):
        """An admitted scan can only produce one result for a later preparation."""
        import rl_camera_archive as camera
        intent, prior = self._take_camera_intent(ticket)
        argument(callable(progress))
        if intent.action is not camera.changes.Scan or prior is not None:
            raise LibraryError("DENIED", "denied")
        with self._camera_admission(intent.archive, cancelled, lease) as (catalog, revoked, source):
            intent.verify_source(catalog, self._last)
            result = camera.scan(catalog, intent, revoked, progress,
                                 lambda: self.camera_current(intent.revision), source)
        self._camera_intent = ticket, intent, result
        return result.result

    @checked
    def camera_observe(self, ticket, keys, deliver, cancelled, progress, lease=None):
        """Retain only successful observations, for this exact holder and history tip."""
        import rl_camera_archive as camera
        intent, seen = self._take_camera_intent(ticket)
        if intent.action is camera.changes.Scan:
            raise LibraryError("DENIED", "denied")
        argument(callable(progress) and callable(deliver) and type(keys) is tuple and 1 <= len(keys) <= 1024)
        with self._camera_admission(intent.archive, cancelled, lease) as (catalog, revoked, source):
            intent.verify_source(catalog, self._last)
            seen, count = camera.observe(catalog, intent, seen, keys, deliver, revoked, progress,
                                         lambda: self.camera_current(intent.revision), source)
        self._camera_intent = ticket, intent, seen
        return count

    @checked
    def _camera_frame(self, ticket, key, cancelled, progress, lease):
        import rl_camera_archive as camera
        intent, seen = self._take_camera_intent(ticket)
        if intent.action is camera.changes.Scan:
            raise LibraryError("DENIED", "denied")
        argument(callable(progress) and lease is not None)
        with self._camera_admission(intent.archive, cancelled, lease) as (catalog, revoked, source):
            intent.verify_source(catalog, self._last)
            seen, transfer = camera.frame(catalog, intent, seen, key, revoked, progress,
                                          lambda: self.camera_current(intent.revision), source)
        self._camera_intent = ticket, intent, seen
        return transfer

    @checked
    def camera_impact(self, ticket, change, cancelled, progress, lease=None):
        """A successful read-only comparison keeps the same admission and observed frames."""
        import rl_camera_archive as camera
        intent, seen = self._take_camera_intent(ticket)
        if intent.action is camera.changes.Scan:
            raise LibraryError("DENIED", "denied")
        argument(callable(progress))
        with self._camera_admission(intent.archive, cancelled, lease) as (catalog, revoked, source):
            intent.verify(catalog, self._last, change)
            result = camera.impact(catalog, intent, seen, change, revoked, progress, source)
        self._camera_intent = ticket, intent, seen
        return result

    @checked
    def _pin_comparison(self, ticket, stamp, cancelled, lease):
        """Only the owning camera session supplies the retained file identity."""
        import rl_camera_archive as camera
        intent, seen = self._take_camera_intent(ticket)
        argument(stamp is not None and lease is not None and intent.action is not camera.changes.Scan)
        with self._camera_admission(intent.archive, cancelled, lease) as (catalog, revoked, source):
            intent.verify_source(catalog, self._last)
            camera.pin_comparison(catalog, intent, stamp, revoked, source)
        self._camera_intent = ticket, intent, seen

    @checked
    def camera_prepare_admitted(self, ticket, op, change, cancelled, progress, lease=None):
        """Burn exactly one matching grant before any call into media or user callbacks."""
        import rl_camera_archive as camera
        intent, seen = self._take_camera_intent(ticket)
        argument(type(op) is str and valid_id(op) and callable(progress))
        with self._camera_admission(intent.archive, cancelled, lease) as (catalog, revoked, source):
            change = camera.resolve(intent, seen, change, catalog, self._last)
            raw = camera.prepare(catalog, intent.archive, intent.revision, op, intent.fingerprint,
                                 change, revoked, progress, admitted=True, seen=seen, lease=source)
        # A delivery marker only. The original admission is already burned.
        self._camera_handoff = ticket
        return raw

    @checked
    def camera_prepare(self, archive, rev, op, fingerprint, change, cancelled, progress):
        """Trusted core only. The canonical bytes are tied to a live registered source."""
        import rl_camera_archive as camera
        argument(type(rev) is int and 0 <= rev < 10**12 and valid_id(op) and valid_hash(fingerprint)
                 and callable(cancelled) and callable(progress))
        with self._camera_snapshot(archive, writer=True) as (current, catalog):
            if current != rev:
                raise LibraryError("STALE", "stale")
            raw = camera.prepare(catalog, archive, rev, op, fingerprint, change, cancelled, progress)
            _require(not self._closed)
            return raw

    @checked
    def camera_save(self, archive, rev, op, fingerprint, raw, cancelled, progress):
        """Verify against a fresh pinned source and publish exactly one global revision."""
        import rl_camera_archive as camera
        argument(valid_id(op) and type(rev) is int and 0 <= rev < 10**12
                 and callable(cancelled) and callable(progress))
        request_hash = camera.request(archive, fingerprint, raw)
        with self._camera_snapshot(archive, writer=True) as (current, catalog):
            hit = catalog.find(op, request_hash, camera=True)
            if hit is not None:
                if hit[0] != rev + 1:
                    raise LibraryError("CONFLICT", "conflict")
                camera.history(catalog, fingerprint, cancelled)
                return hit
            if current != rev:
                raise LibraryError("STALE", "stale")
            return self._commit(archive, rev, op, request_hash, (fingerprint, raw, progress),
                                cancelled, kind=5, camera_catalog=catalog)

    def _reference(self, archive, rev, fingerprint):
        argument(valid_hash(fingerprint) and type(rev) is int and 0 <= rev < 10**12)
        current, catalog = self._current(archive)
        if current != rev:
            raise LibraryError("STALE", "stale")
        return catalog.reference(fingerprint)

    @checked
    def library_reference_size(self, archive, rev, fingerprint):
        return self._reference(archive, rev, fingerprint)[2]["size"]

    @checked
    def library_verify(self, archive, rev, fingerprint, cancelled, progress):
        from rl_sources import verified
        argument(callable(cancelled) and callable(progress))
        check_cancel(cancelled)
        op, request, row = self._reference(archive, rev, fingerprint)
        with verified(self._root.parent, archive, op, request, row, cancelled, progress):
            # A second window may have committed while this reader was hashing.
            current, catalog = self._current(archive)
            if rev != current or catalog.reference(fingerprint) != (op, request, row):
                raise LibraryError("STALE", "stale")
            check_cancel(cancelled)
            return dict(fingerprint=fingerprint, mode="reference", recordings=len(catalog.rows))

    @checked
    def library_inspect(self, archive, rev, fingerprint, cancelled, progress):
        from rl_sources import inspected
        argument(callable(cancelled) and callable(progress) and valid_hash(fingerprint)
                 and type(rev) is int and 0 <= rev < 10**12)
        check_cancel(cancelled)
        current, catalog = self._current(archive, inspection_cancelled=cancelled)
        if current != rev:
            raise LibraryError("STALE", "stale")
        op, request, row = catalog.recording(fingerprint)
        with inspected(self._root.parent, archive, op, request, row, cancelled, progress) as facts:
            current, catalog = self._current(archive, inspection_cancelled=cancelled)
            if current != rev or catalog.recording(fingerprint) != (op, request, row):
                raise LibraryError("STALE", "stale")
            _require(type(facts) is dict and facts.keys() ==
                     {"codec", "width", "height", "rotation", "frames", "stream", "durationMs"})
            _require(facts["codec"] in ("h264", "hevc") and facts["rotation"] in
                     ("0", "90", "180", "270", "unknown"))
            for field, low, high in (("width", 1, 8192), ("height", 1, 8192), ("frames", 1, 20000000),
                                     ("stream", 0, 31), ("durationMs", 0, 9007199254740991)):
                _require(type(facts[field]) is int and low <= facts[field] <= high)
            _require(facts["width"] * facts["height"] <= 8192 * 4320)
            check_cancel(cancelled)
            return dict(facts, fingerprint=fingerprint, mode=row["mode"], recordings=len(catalog.rows))

    @checked
    def library_relink(self, archive, rev, op, selection, fingerprint, item, cancelled):
        argument(valid_id(selection) and valid_id(op) and selection != op and valid_hash(fingerprint))
        if (type(item) is not dict or item.get("mode") != "reference" or item.get("staged") is not None
                or item.get("fingerprint") != fingerprint):
            raise LibraryError("CONFLICT", "changed")
        request = relink_hash(archive, selection, fingerprint)
        return self._commit(archive, rev, op, request, item, cancelled, kind=2, target=fingerprint)

    @checked
    def library_commit(self, archive, rev, op, request_hash, item, cancelled):
        return self._commit(archive, rev, op, request_hash, item, cancelled, kind=2)

    def _commit(self, archive, rev, op, request_hash, item, cancelled, *, kind, target=None,
                camera_catalog=None):
        argument(type(rev) is int and 0 <= rev < 10 ** 12 and callable(cancelled))
        if kind == 5:
            _require(self._camera_busy and camera_catalog is not None)
            current, catalog = rev, camera_catalog
        else:
            if self._camera_busy:
                raise LibraryError("BUSY", "busy")
            current, catalog = self._current(archive)
        if not self._writer:
            raise LibraryError("DENIED", "denied")
        hit = catalog.find(op, request_hash, camera=kind == 5)
        if hit is not None:
            if kind == 4 and hit[1].get("state") != "saved":
                raise LibraryError("CONFLICT", "conflict")
            return hit
        if current != rev:
            raise LibraryError("STALE", "stale")
        if target is not None:
            from rl_sources import check_destination, pin_destination
            # Never turn a failed association into an ordinary import. Check
            # the target on the same validated revision used for publication.
            _, _, row = catalog.reference(target)
            if row["size"] != item.get("size"):
                raise LibraryError("CONFLICT", "changed")
        next_rev = rev + 1
        _require(next_rev < 10 ** 12)
        state = dict(archive=archive, rev=next_rev, format=kind, parent=self._last[1],
                     operation=op, request=request_hash)
        with ExitStack() as pins:
            if kind == 5:
                import rl_camera_archive as camera
                result, source_check = camera.stage(catalog, pins, state, item, cancelled)
            elif kind == 4:
                result = catalog.prepare_quality(pins, state, item)
            elif kind == 3:
                result = catalog.prepare_annotation(pins, state, item)
            else:
                if target is not None:
                    pin_destination(pins, self._root.parent, archive, op, target)
                result = catalog.prepare(pins, state, item, cancelled)
            data = _encode(dict(state=state, sha256=_digest(_encode(state))))
            digest = _digest(data)
            name = f"{next_rev:012}.json"
            commits, receipts = self._root / "commits", self._root / "receipts"
            pending = commits / f".{uuid4().hex}.tmp"
            proof = receipts / f".{uuid4().hex}.tmp"
            _write_new(pending, data)
            receipt = _receipt(archive, next_rev, digest)
            _write_new(proof, receipt)
            # Keep the old chain and the newly renamed commit locked until the
            # receipt is published. Only a missing final receipt is recoverable.
            with publishing(proof, receipts / name, receipt):
                with publishing(pending, commits / name, data, retain=pins):
                    _require(self._replay(pins)[0] == rev)
                    if target is not None:
                        check_destination(pins, self._root.parent, state, item)
                    check_cancel(cancelled)
                    if kind == 5:
                        _require(not self._closed and self._writer and self._camera_busy)
                        source_check()
                        # Directory and identity rechecks can take time. A stop
                        # or lease release during them still precedes publication.
                        check_cancel(cancelled)
                        _require(not self._closed and self._writer and self._camera_busy)
                self._last = next_rev, digest
            return next_rev, result
