"""EXP-022. Only the start of video decoding varies between the two runs."""
from contextlib import ExitStack, contextmanager
from time import perf_counter_ns

from experiments.exp015.run import h
from experiments.exp022 import encode
import rl_ingest as ingest
from rl_audio.window import plan
from rl_clip import preview, sound, writer
from rl_preview.mapping import PreviewMap
from rl_timeline import reader


media = h.media


def options(window):
    """Nearest anchor and up to two earlier ones, then one sequential attempt."""
    index = window.source
    if window.track is None:
        anchor, _ = index.seek(index.elapsed(window.first))
        for _ in range(3):
            n = index.ordinal(anchor)
            microseconds = anchor.pts * anchor.time_base * 1_000_000
            us = microseconds.numerator // microseconds.denominator
            if n == 0 or not 0 < us < 1 << 63:
                break
            yield n, us
            anchor, _ = index.seek(index.elapsed(index.key_at(n - 1)))
    yield 0, None


def _command(base, us):
    if us is None:
        return base.copy()
    media._require(type(us) is int and 0 < us < 1 << 63)
    position = base.index("-protocol_whitelist")
    media._require(base[position:position + len(media._INPUT)] == media._INPUT)
    return base[:position] + ["-seek_timestamp", "1", "-ss", f"{us}us", "-noaccurate_seek"] + base[position:]


def _encode(stack, owner, scratch, window, size, tools, check, attempts):
    count, end = preview._interval(window.source, window.first, window.last)
    base = preview._arguments(window, end, count, size)
    first = window.source.ordinal(window.first)
    pts = [window.source.key_at(first + i).pts for i in range(count)]
    for n, us in options(window):
        args = _command(base, us)
        check()
        row = dict(anchor=n, us=us, args=args, start_ns=perf_counter_ns())
        attempts.append(row)
        # Only context entry may retry. A caller error or a bad output must
        # never cause a second yield or silently substitute another clip.
        try:
            result = stack.enter_context(encode.attempt(owner.stream, scratch, args, pts, check, tools.tool))
        except media.IngestError as exc:
            row.update(end_ns=perf_counter_ns(), error=exc.code)
            if us is None or type(exc) is not encode.ShortSeek:
                raise
            row.update(missing=exc.missing, suffix_sha256=exc.digest)
            check()
            if any(scratch.iterdir()):
                raise media.IngestError("UNAVAILABLE", "partial") from exc
        else:
            row.update(end_ns=perf_counter_ns(), error=None)
            return result
    raise AssertionError("sequential attempt missing")


@contextmanager
def anchored(session, first, last, scratch, attempts):
    """Private single-owner experiment. Use the live, locked 017K session."""
    deadline = perf_counter_ns() + writer._TIMEOUT * 1_000_000_000
    owner = session._source
    tools = session._tools

    def check():
        media._stop(owner.check)
        if perf_counter_ns() >= deadline:
            raise media.IngestError("UNAVAILABLE", "timeout")
        return False

    with session._borrow(), ExitStack() as stack:
        with owner.operation(staging=True):
            check()
            index = session._video.index
            window = plan(index, first, last, session._track)
            stream, stats = _encode(stack, owner, scratch, window, session._size, tools, check, attempts)
            generated = preview._identity(stream)
            media._require(0 < generated[-1] <= preview._MAX_OUTPUT)
            key = ingest._digest(stream, generated[-1], check, lambda *_: None, "checking")
            output = stack.enter_context(reader._open_video(stream, key, check, tools))
            media._require(preview._profile(stream, output.index, check, output=True, tools=tools) == session._size)
            mapping = PreviewMap(index, output.index, first, last, key, stats)
            sound._verify(stream, key, window, check, tools.run)
            preview._confirm(owner.stream, owner.identity, index.fingerprint, check)
            preview._confirm(stream, generated, key, check)
            stream.seek(0)
            check()
            clip = preview.Clip(stream, mapping, window, key, output.index.duration)
        yield clip
