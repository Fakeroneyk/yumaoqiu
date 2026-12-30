"""One internal camera preparation per connection. Never decode or authorize wire data here."""
from contextlib import closing, contextmanager
from math import isfinite
from threading import Event, Lock, current_thread

from rl_library import LibraryError, argument, check_cancel, valid_id


_LIFETIME = 120
_SCAN_LIMIT = 21600  # Same maximum as a source decode, separately from preparation.


def _running(stop):
    check_cancel(stop)
    return False


class _Request:
    """Private to the connection. Only the unrelated ticket leaves this module."""

    def __init__(self, archive, rev):
        self.archive = archive
        self.revision = rev
        self.owner = current_thread()
        self.ticket = object()
        self.intent = None
        self.display = None
        self.synchronous = False
        self.window = self.selection = None
        self.transfer = self.stamp = None
        self.revoked = Event()
        self.finished = Event()
        self.last = self.end = None

    def discard_frame(self):
        if self.transfer is not None:
            self.transfer.pixels = None
        self.transfer = self.stamp = self.selection = None

    def stopped(self, session, cancelled):
        if self.revoked.is_set() or cancelled() is not False:
            self.revoked.set()
            return True
        now = session.clock()
        if not isfinite(now) or session.closed or self.archive is not session.archive:
            self.revoked.set()
        elif self.last is None:
            self.last, self.end = now, now + _LIFETIME
        elif not self.last <= now < self.end:
            self.revoked.set()
        else:
            self.last = now
        return self.revoked.is_set()


class CameraSession:
    """No waiting or application callbacks while holding the connection lock."""

    def __init__(self):
        self._lock = Lock()
        self._commands = 0
        self._pending = self._active = None

    @property
    def busy(self):
        return self._active is not None

    def wait(self, timeout):
        with self._lock:
            work = self._active
            if work is None or work.owner is current_thread():
                return
            finished = work.finished
        finished.wait(timeout)

    def _cancel(self):
        if self._pending is not None:
            self._pending.discard_frame()
        self._pending = None
        if self._active is not None:
            self._active.revoked.set()

    def cancel(self):
        with self._lock:
            self._cancel()

    @contextmanager
    def command(self):
        # A new ordinary command (including a status refresh) changes context.
        with self._lock:
            self._cancel()
            self._commands += 1
            available = self._active is None
        try:
            yield available
        finally:
            with self._lock:
                self._commands -= 1

    def _claim(self, session, ticket=None, *, opening, rev=None, keep_frame=False):
        with self._lock:
            if session.closed:
                raise LibraryError("DENIED", "denied")
            if (self._commands or session.busy or session.grant is not None
                    or session.sample is not None):
                raise LibraryError("BUSY", "busy")
            if opening:
                req = _Request(session.archive, rev)
            else:
                req = self._pending
                if req is None or ticket is not req.ticket or req.owner is not current_thread():
                    raise LibraryError("DENIED", "denied")
                req.finished = Event()
            if self._pending is not None and not keep_frame:
                self._pending.discard_frame()
            self._pending = None
            self._active = req
            return req

    def _run(self, session, req, cancelled, operation, *, opening=False, retain=False,
             scanning=False, acknowledge=False):
        # The last check and handoff are serialized against close, cancel and
        # rebind. Check the clock before any caller-supplied cancellation hook.
        try:
            argument(callable(cancelled))
            if req.stopped(session, lambda: False):
                raise LibraryError("DENIED", "expired")

            def revoked():
                return req.stopped(session, cancelled)

            if scanning:
                # The initial ticket must still be valid at the start. No restart
                # or second scan is allowed on a returned result.
                req.end = req.last + _SCAN_LIMIT
            # Each nested call gets its own short lease. A later cancellation
            # hook cannot rewrite the source between its last check and delivery.
            from rl_camera_archive import SourceLease
            with closing(SourceLease()) as lease:
                result = operation(revoked, lease)
                continuing = opening or retain or scanning
                ticket = result if opening else req.intent
                delivery = req.archive._camera_delivery(req.revision, ticket, revoked, prepared=not continuing)
                with delivery as seen, self._lock:
                    if req.revoked.is_set() or session.closed or req.archive is not session.archive:
                        raise LibraryError("DENIED", "cancelled")
                    # Close before making a new request available. The outer
                    # context also releases the source on every error path.
                    lease.close()
                    if acknowledge:
                        # Both locks are held. No callback, optional digest, external
                        # ordinal or fallible file release may follow the mark.
                        if seen is None:
                            raise LibraryError("DENIED", "denied")
                        seen.mark(result)
                        result = True
                    if opening:
                        req.intent = result
                        result = req.ticket
                    if scanning:
                        req.end = req.last + _LIFETIME
                    if continuing:
                        self._pending = req
                    self._active = None
                    req.finished.set()
                    return result
        finally:
            with self._lock:
                if self._active is req:
                    req.discard_frame()
                    self._active = None
                    req.finished.set()

    def begin(self, session, archive, rev, fp, head, kind, cancelled):
        req = self._claim(session, opening=True, rev=rev)
        return self._run(session, req, cancelled, lambda stop, lease: req.archive.camera_admit(
            archive, rev, fp, head, kind, stop), opening=True)

    def scan(self, session, ticket, cancelled, progress):
        req = self._claim(session, ticket, opening=False)
        return self._run(session, req, cancelled, lambda stop, lease: req.archive.camera_scan(
            req.intent, stop, progress, lease), scanning=True)

    def observe(self, session, ticket, keys, deliver, cancelled, progress):
        req = self._claim(session, ticket, opening=False)
        req.display = None

        def observe_now(stop, lease):
            if req.window is not None:
                raise LibraryError("DENIED", "denied")
            req.synchronous = True
            return req.archive.camera_observe(req.intent, keys, deliver, stop, progress, lease)

        return self._run(session, req, cancelled, observe_now, retain=True)

    def frame(self, session, ticket, key, window, selection, cancelled, progress):
        req = self._claim(session, ticket, opening=False)
        req.display = None

        def decode(stop, lease):
            argument(type(window) is type(selection) is object and window is not selection)
            if req.synchronous or (req.window is not None and req.window is not window):
                raise LibraryError("DENIED", "denied")
            req.window = window
            req.selection = selection
            req.transfer = req.archive._camera_frame(req.intent, key, stop, progress, lease)
            req.stamp = lease.stamp
            return req.transfer.info

        return self._run(session, req, cancelled, decode, retain=True)

    def block(self, session, ticket, info, offset, cancelled):
        req = self._claim(session, ticket, opening=False, keep_frame=True)

        def read(stop, lease):
            if req.transfer is None:
                raise LibraryError("DENIED", "denied")
            result = req.transfer.take(info, offset)
            req.archive._pin_comparison(req.intent, req.stamp, stop, lease)
            return result

        return self._run(session, req, cancelled, read, retain=True)

    def presented(self, session, ticket, receipt, window, selection, digest, visible, cancelled):
        req = self._claim(session, ticket, opening=False, keep_frame=True)
        # Consume the sole pending delivery before consulting even the clock.
        transfer, stamp, choice = req.transfer, req.stamp, req.selection
        req.discard_frame()

        def verify(stop, lease):
            if transfer is None or window is not req.window or selection is not choice:
                raise LibraryError("DENIED", "denied")
            ordinal = transfer.confirm(receipt, digest, visible)
            req.archive._pin_comparison(req.intent, stamp, stop, lease)
            return ordinal

        return self._run(session, req, cancelled, verify, retain=True, acknowledge=True)

    def impact(self, session, ticket, change, cancelled, progress):
        req = self._claim(session, ticket, opening=False)

        def compare(stop, lease):
            from rl_camera_impact_page import Index
            result = req.archive.camera_impact(req.intent, change, stop, progress, lease)
            index = Index(result, lambda: _running(stop))
            req.display = (result, index, lease.stamp)
            return result

        req.display = None
        return self._run(session, req, cancelled, compare, retain=True)

    def impact_page(self, session, ticket, result, body, cancelled):
        req = self._claim(session, ticket, opening=False)

        def fetch(stop, lease):
            from rl_camera_impact_page import PageSizeError
            if req.display is None or req.display[0] is not result:
                raise LibraryError("DENIED", "denied")
            _, index, stamp = req.display
            try:
                reply = index.page(result, body, lambda: _running(stop))
            except PageSizeError:
                # Retain this very same preview for a smaller page. As with
                # successful reads, revocation and expiry still take precedence.
                reply = None
            except ValueError:
                raise LibraryError("INVALID", "invalid") from None
            req.archive._pin_comparison(req.intent, stamp, stop, lease)
            return reply

        page = self._run(session, req, cancelled, fetch, retain=True)
        if page is None:
            raise LibraryError("INVALID", "partial")
        return page

    def prepare(self, session, ticket, op, change, cancelled, progress):
        req = self._claim(session, ticket, opening=False)

        def prepare_admitted(stop, lease):
            argument(type(op) is str and valid_id(op))
            # Picker, sample and history job IDs may never have reached the
            # durable operation table. The connection still owns those IDs.
            if op in session.issued:
                raise LibraryError("DENIED", "denied")
            return req.archive.camera_prepare_admitted(req.intent, op, change, stop, progress, lease)

        return self._run(session, req, cancelled, prepare_admitted, opening=False)
