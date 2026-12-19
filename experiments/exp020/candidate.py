"""EXP-020 only. Combined path for the 017J synthetic input, never a desktop entry."""
from contextlib import ExitStack, contextmanager
import io
from pathlib import Path
import threading
from time import perf_counter_ns as now

from experiments.exp020.run import suite
from experiments.exp017 import union
from experiments.exp018.verify_tools import _Owned
from experiments.exp019.worker import arguments
from rl_audio.window import plan
from rl_clip import preview, sound, writer
import rl_ingest as ingest
import rl_media as media
from rl_session import session, tools
from rl_timeline import reader
from rl_timeline.index import FrameKey

from . import gate


@contextmanager
def _stage(timeline, name):
    if timeline is None:
        yield
    else:
        started = now()
        try:
            yield
        finally:
            timeline.append([name, started, now()])


class _Metadata:
    """One pair, consumed by the two original parsers for the same pinned stream."""

    def __init__(self, stream, index, key, check, tool):
        self._stream = stream
        self._identity = preview._identity(stream)
        self._index = index
        self._key = key
        self._owner = threading.current_thread()
        self._check = check
        self._tool = tool
        self._state = "new"
        self._pair = None

    def _confirm(self):
        if self._owner is not threading.current_thread():
            session._busy()
        media._stop(self._check)
        self._tool._configured()
        source = self._stream
        if (source.closed or source.writable() or not source.readable() or not source.seekable()
                or preview._identity(source) != self._identity or self._index.fingerprint != self._key):
            raise media.IngestError("CONFLICT", "changed")

    def run(self, name, args, stream, parse, cancelled):
        self._confirm()
        media._require(stream is self._stream and cancelled is self._check)
        if self._state == "image":
            media._require(name == "ffprobe.exe" and args is preview._STREAMS and parse is preview._streams)
            position = 0
        elif self._state == "audio":
            media._require(name == "ffprobe.exe" and args is sound._INFO)
            position = 1
        else:
            rows = self._state == "packets" and name == "ffprobe.exe" and args is sound._ROWS
            pcm = self._state == "samples" and name == "ffmpeg.exe" and args is sound._PCM
            media._require(rows or pcm)
            self._state = "running"
            value = self._tool.run(name, args, stream, parse, cancelled)
            self._confirm()
            self._state = "samples" if rows else "done"
            return value
        self._state = "running"
        with self._tool.tool("ffprobe.exe", cancelled):
            self._confirm()
            value = parse(io.BytesIO(self._pair[position]))
        self._confirm()
        self._state = "profiled" if position == 0 else "packets"
        return value

    def inspect(self, *, window=None, expected=None, stats=None):
        media._require(self._state == "new")
        self._state = "acquiring"
        try:
            self._confirm()
            self._pair = union.acquire(self._tool.run, self._stream, self._check)
            self._confirm()
            self._state = "image"
            size = preview._profile(self._stream, self._index, self._check,
                                    output=window is not None, tools=self)
            media._require(self._state == "profiled")
            self._state = "audio"
            if window is None:
                fitted = preview._fit(*size)
                track = sound._scan(self._stream, self._key, self._check, self.run)
                media._require(self._state == ("samples" if track is not None else "packets"))
                self._confirm()
                return fitted, track
            media._require(size == expected)
            mapping = preview.PreviewMap(window.source, self._index, window.first, window.last,
                                         self._key, stats)
            sound._verify(self._stream, self._key, window, self._check, self.run)
            media._require(self._state == ("done" if window.status == "present" else "packets"))
            self._confirm()
            return mapping
        finally:
            self._state = "closed"
            self._pair = None


def _render(output, origin, audio, frames, end, size, scratch, tool, timeline):
    check, source = origin.check, origin.stream
    with _stage(timeline, "encode"):
        args = arguments(audio, end, frames, size, 8)
        stream, stats = output.enter_context(writer._encode(source, scratch, args, frames, check, tool.tool))
    with _stage(timeline, "readback"):
        identity = preview._identity(stream)
        media._require(0 < identity[-1] <= preview._MAX_OUTPUT)
        key = ingest._digest(stream, identity[-1], check, lambda *_: None, "checking")
        video = output.enter_context(reader._open_video(stream, key, check, tool, parallel=True))
        metadata = _Metadata(stream, video.index, key, check, tool)
        mapping = metadata.inspect(window=audio, expected=size, stats=stats)
        preview._confirm(source, origin.identity, audio.source.fingerprint, check)
        preview._confirm(stream, identity, key, check)
        stream.seek(0)
        media._stop(check)
        return preview.Clip(stream, mapping, audio, key, video.index.duration), video


class _Source(session._Source):
    """Bind the configured package even before the first user callback."""

    def __init__(self, source, cancelled, binding):
        super().__init__(source, cancelled)
        self._binding = binding

    def check(self):
        if super().check():
            return True
        self._binding._configured()
        return False


class _Session(session._Session):
    def __init__(self, origin, tool, video, size, track, timeline):
        super().__init__(origin, tool, video, size, track)
        self._timeline = timeline

    def preview(self, first, last, scratch):
        self._ensure()
        return _Owned(self._open(first, last, scratch))

    @contextmanager
    def _open(self, first, last, scratch):
        with self._borrow(), ExitStack() as output:
            with self._source.operation(staging=True):
                origin = self._source
                media._stop(origin.check)
                if not isinstance(scratch, Path):
                    raise media.IngestError("DENIED", "denied")
                media._require(type(first) is FrameKey and type(last) is FrameKey)
                index = self._video.index
                frames, end = preview._interval(index, first, last)
                audio = plan(index, first, last, self._track)
                clip, video = _render(output, origin, audio, frames, end, self._size, scratch,
                                      self._tools, self._timeline)
                window = session._Window(self, clip, video)
            self._output = output
            self._window = window
            try:
                yield window
            finally:
                self._window = None
                self._output = None
                origin.on_exit(output)


def open_session(source, fingerprint, cancelled, *, parallel=True, timeline=None):
    """Exercise only the known 4K fixture. The caller retains its exclusive source lock."""
    return _Owned(_open_session(source, fingerprint, cancelled, parallel, timeline))


@contextmanager
def _open_session(source, fingerprint, cancelled, parallel, timeline):
    with ExitStack() as stack:
        with session._operation():
            media._require(type(fingerprint) is str and fingerprint == suite.SYNTHETIC
                           and callable(cancelled) and type(parallel) is bool
                           and (timeline is None or type(timeline) is list))
            binding = gate._Guard(cancelled)
            binding._check()
            if (not isinstance(source, io.IOBase) or source.closed or source.writable()
                    or not source.readable() or not source.seekable()):
                raise media.IngestError("DENIED", "denied")
            origin = _Source(source, cancelled, binding)
            with _stage(timeline, "tools"):
                locked = gate.locked if parallel else tools.locked
                tool = stack.enter_context(locked(origin.check))
            with _stage(timeline, "index"):
                video = stack.enter_context(reader._open_video(source, fingerprint, origin.check,
                                                               tool, parallel=True))
            with _stage(timeline, "metadata"):
                size, track = _Metadata(source, video.index, fingerprint, origin.check, tool).inspect()
            media._stop(origin.check)
            active = _Session(origin, tool, video, size, track, timeline)
            stack.callback(active._close)
        try:
            yield active
        finally:
            origin.on_exit(stack)
