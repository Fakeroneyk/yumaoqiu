"""One playback owner, one protected source and at most one active output."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import io
from pathlib import Path
import threading

import rl_ingest as ingest
import rl_media as media
from rl_audio.window import plan
from rl_clip import preview, sound
from rl_timeline.index import FrameKey
from rl_timeline.reader import _open_video

from .tools import locked


@contextmanager
def _operation(*, staging=False):
    # Keep caller code outside this boundary. A user's own exceptions retain
    # their original type and identity when unwinding either context manager.
    with ingest._translate(staging=staging):
        try:
            yield
        except RuntimeError:
            raise media.IngestError("UNAVAILABLE", "tool") from None
        except (ValueError, TypeError, KeyError, IndexError, OverflowError):
            raise media.IngestError("INVALID", "format") from None


def _busy():
    raise media.IngestError("BUSY", "busy")


class _Source:
    def __init__(self, stream, cancelled):
        self.stream = stream
        self.identity = preview._identity(stream)
        self._cancelled = cancelled
        self._stopped = False
        self.checking = False
        self._deferred = None

    def on_exit(self, resources):
        # A cancellation hook can synchronously close either caller scope.
        # Abort the call, but keep its files and programs pinned until the
        # reader has released its lock and any running child has been reaped.
        if self.checking:
            if self._deferred is None:
                self._deferred = ExitStack()
            self._deferred.enter_context(resources.pop_all())

    @contextmanager
    def operation(self, *, staging=False):
        with _operation(staging=staging), ExitStack() as cleanup:
            try:
                yield
            finally:
                if self._deferred is not None:
                    cleanup.enter_context(self._deferred)
                    self._deferred = None

    def check(self):
        if self.checking:
            _busy()
        self.checking = True
        try:
            if self._stopped or self._cancelled():
                self._stopped = True
                return True
            if (self._deferred is not None or self.stream.closed
                    or preview._identity(self.stream) != self.identity):
                raise media.IngestError("CONFLICT", "changed")
            return False
        finally:
            self.checking = False


@dataclass(frozen=True, slots=True)
class _Request:
    """A content key alone can name identical pictures from different source intervals."""
    _window: object
    source: FrameKey
    preview: FrameKey


class _Window:
    def __init__(self, parent, clip, reader):
        self._session = parent
        self._clip = clip
        self._reader = reader
        self._token = object()
        self._busy = False

    def _ensure(self):
        self._session._ensure()
        if self._session._window is not self or self._clip.stream.closed:
            raise media.IngestError("CONFLICT", "changed")

    @contextmanager
    def _access(self):
        self._ensure()
        if self._busy:
            _busy()
        self._busy = True
        try:
            with self._session._source.operation():
                self._reader._check()
                self._ensure()
                yield
        finally:
            self._busy = False

    @property
    def clip(self):
        with self._access():
            return self._clip

    def key_for(self, source):
        """Bind a verified source frame to this particular opening of the window."""
        with self._access():
            return _Request(self._token, source, self._clip.mapping.to_preview(source))

    def read(self, request):
        with self._access():
            media._require(type(request) is _Request and request._window is self._token
                           and type(request.source) is FrameKey and type(request.preview) is FrameKey)
            mapping = self._clip.mapping
            media._require(mapping.to_source(request.preview) == request.source
                           and mapping.to_preview(request.source) == request.preview)
            return self._reader.read(request.preview)


class _Session:
    def __init__(self, source, tools, video, size, track):
        self._owner = threading.current_thread()
        self._source = source
        self._tools = tools
        self._video = video
        self._size = size
        self._track = track
        self._busy = False
        self._window = None
        self._active = True
        self._output = None

    def _ensure(self):
        if not self._active:
            raise media.IngestError("CONFLICT", "changed")
        if threading.current_thread() is not self._owner or self._source.checking:
            _busy()

    @property
    def index(self):
        self._ensure()
        if self._busy and (self._window is None or self._window._busy):
            _busy()
        with self._source.operation():
            self._video._check()
            self._ensure()
            return self._video.index

    @contextmanager
    def _borrow(self):
        self._ensure()
        if self._busy:
            _busy()
        self._busy = True
        try:
            yield
        finally:
            self._busy = False

    def read(self, key):
        with self._borrow(), self._source.operation():
            return self._video.read(key)

    def preview(self, first, last, scratch):
        return self._show(scratch, keys=(first, last))

    def sample(self, position, scratch):
        """Display a camera-check sample starting on the frame visible at position."""
        return self._show(scratch, position=position)

    @contextmanager
    def _show(self, scratch, *, keys=None, position=None):
        with self._borrow(), ExitStack() as output:
            with self._source.operation(staging=True):
                source = self._source
                media._stop(source.check)
                if not isinstance(scratch, Path):
                    raise media.IngestError("DENIED", "denied")
                index = self._video.index
                if keys is not None:
                    first, last = keys
                    media._require(type(first) is FrameKey and type(last) is FrameKey)
                    frames, end = preview._interval(index, first, last)
                    audio = plan(index, first, last, self._track)
                else:
                    from rl_sample import SampleSpan
                    span = SampleSpan(index, position)
                    frames, end = span.frames, span.end_pts
                    audio = plan(index, span.first, span.last, self._track, sample=span)
                clip, reader = preview._render(
                    output, source.stream, source.identity, index.fingerprint, audio,
                    end, frames, self._size, scratch, source.check, self._tools)
                window = _Window(self, clip, reader)
            self._output = output
            self._window = window
            try:
                yield window
            finally:
                self._window = None
                self._output = None
                source.on_exit(output)

    def _close(self):
        self._active = False
        # Also revoke a window if a caller releases the outer context first.
        if self._output is not None:
            self._output.close()


@contextmanager
def open_session(source, fingerprint, cancelled):
    """Exclusively borrow a pinned read-only source. Do not expose a path or executable."""
    with ExitStack() as stack:
        with _operation():
            media._require(callable(cancelled))
            media._stop(cancelled)
            if (not isinstance(source, io.IOBase) or source.closed or source.writable()
                    or not source.readable() or not source.seekable()):
                raise media.IngestError("DENIED", "denied")
            origin = _Source(source, cancelled)
            tools = stack.enter_context(locked(origin.check))
            video = stack.enter_context(_open_video(source, fingerprint, origin.check, tools, parallel=True))
            size = preview._fit(*preview._profile(source, video.index, origin.check, tools=tools))
            track = sound._scan(source, fingerprint, origin.check, tools.run)
            media._stop(origin.check)
            session = _Session(origin, tools, video, size, track)
            stack.callback(session._close)
        try:
            yield session
        finally:
            origin.on_exit(stack)
