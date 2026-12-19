"""EXP-021. Observe 017K calls on the diagnostic thread, outside the timing trials."""
from contextlib import contextmanager
import sys
from time import perf_counter_ns

from experiments.exp020.run import require
from rl_session import session, tools
from rl_timeline import reader


_CALLS = {
    session.open_session.__wrapped__.__code__: "open",
    session._Session.preview.__wrapped__.__code__: "window",
    session.locked.__wrapped__.__code__: "tools",
    session.media._tool.__wrapped__.__code__: "pin",
    reader._open_video.__wrapped__.__code__: "index",
    session.ingest._digest.__code__: "digest",
    session.preview._profile.__code__: "video",
    session.preview._fit.__code__: "fit",
    session.sound._scan.__code__: "source_audio",
    session.sound._verify.__code__: "output_audio",
    session.preview._render.__code__: "render",
    session.preview.writer._run.__code__: "encode",
    session.preview._confirm.__code__: "confirm",
    tools._Tools.run.__code__: "run",
}
_PROBES = {
    tuple(reader._PROBE): "select",
    ("-threads", "8", *reader._SCAN): "parallel_frames",
    tuple(reader._SCAN): "frames",
    tuple(session.preview._STREAMS): "streams",
    tuple(session.sound._INFO): "info",
    tuple(session.sound._ROWS): "packets",
    tuple(session.sound._PCM): "pcm",
}
_HANDLES = {"index": "source", "digest": "stream", "video": "file", "confirm": "file"}


def _stage(name, args, source):
    if name == "pin":
        return args["name"]
    if name in _HANDLES:
        return ("source_" if args[_HANDLES[name]] is source else "output_") + name
    if name == "run":
        probe = _PROBES.get(tuple(args["args"]), "unknown")
        if args["name"] != ("ffmpeg.exe" if probe == "pcm" else "ffprobe.exe"):
            return "wrong_program"
        return ("source_" if args["stream"] is source else "output_") + probe
    return name


@contextmanager
def trace(source):
    """Record entry spans in call order. Generator resumption on cleanup is separate."""
    spans, pending, stack = [], [], []

    def record(frame, event, value):
        if event not in ("call", "return"):
            return
        code = frame.f_code
        name = _CALLS.get(code)
        if name is None:
            return
        if event == "call":
            if not stack and name not in ("open", "window"):
                return
            row = [_stage(name, frame.f_locals, source), perf_counter_ns()]
            pending.append(row)
            stack.append((code, row))
        elif stack:
            stop = perf_counter_ns()
            entered, row = stack.pop()
            require(entered is code, "profile stack")
            row.append(stop)
            # Both public context managers yield a non-null object on entry.
            # Their second call/return pair closes the resources and returns None.
            if not stack:
                if value is not None:
                    spans.extend(pending)
                pending.clear()

    require(sys.getprofile() is None, "existing profiler")
    try:
        sys.setprofile(record)
        yield spans
        require(sys.getprofile() is record and not stack and not pending, "incomplete profile")
    finally:
        if sys.getprofile() is record:
            sys.setprofile(None)


_CHILDREN = {
    "open": ("tools", "source_index", "source_video", "fit", "source_audio"),
    "tools": ("ffprobe.exe", "ffmpeg.exe"),
    "source_index": ("source_digest", "source_select", "source_parallel_frames"),
    "source_video": ("source_streams",),
    "source_audio": ("source_info", "source_packets"),
    "window": ("render",),
    "render": ("encode", "output_digest", "output_index", "output_video", "output_audio",
               "source_confirm", "output_confirm"),
    "output_index": ("output_digest", "output_select", "output_frames"),
    "output_video": ("output_streams",),
    "output_audio": ("output_info", "output_packets", "output_pcm"),
    "source_confirm": ("source_digest",),
    "output_confirm": ("output_digest",),
}
_OPEN = ("tools", "source_digest", "source_index", "source_video", "source_audio")
_WINDOW = ("encode", "output_digest", "output_index", "output_video", "output_audio", "source_digest")


def _bounds(start, stop):
    require(type(start) is type(stop) is int and 0 < start < stop < 2**63, "profile clock")


def verify(spans, intervals):
    """Charge every nanosecond once. Indexing excludes the embedded full digest."""
    require(type(spans) is list and type(intervals) is list and len(intervals) == 5, "profile data")
    rows = iter(spans)

    def visit(stage, lower, upper, costs, bucket):
        row = next(rows, None)
        require(type(row) is list and len(row) == 3 and type(row[0]) is str
                and row[0] == stage, "profile order")
        _, start, stop = row
        _bounds(start, stop)
        require(lower <= start and stop <= upper, "profile overlap or nesting")
        if stage in costs:
            bucket = stage
        # Claim only the parent's own time. Children can inherit its bucket
        # (the probe) or accrue their time separately (the full digest).
        cursor = start
        own = stop - start
        for child in _CHILDREN.get(stage, ()):
            cursor, duration = visit(child, cursor, stop, costs, bucket)
            own -= duration
        costs[bucket] += own
        return stop, stop - start

    previous, phases = 0, []
    for i, interval in enumerate(intervals):
        require(type(interval) is list and len(interval) == 2, "profile interval")
        begin, end = interval
        _bounds(begin, end)
        require(previous <= begin and end - intervals[0][0] < 600_000_000_000, "profile order")
        costs = dict.fromkeys(_WINDOW if i else _OPEN, 0)
        costs["other"] = 0
        _, elapsed = visit("window" if i else "open", begin, end, costs, "other")
        costs["other"] += end - begin - elapsed
        phases.append(costs)
        previous = end
    end_marker = object()
    require(next(rows, end_marker) is end_marker, "extra profile events")
    return dict(open=phases[0], windows=phases[1:])
