"""Measured child for EXP-015. All media comes from the same newly generated file."""
from contextlib import contextmanager
from dataclasses import replace
from fractions import Fraction
import hashlib
import os
from pathlib import Path
import sys
from time import perf_counter_ns as now
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp015 import run as suite, fixture
from experiments.exp015.run import h, require
from rl_timeline.index import FrameKey
from rl_timeline.reader import open_video
from rl_clip import preview
from rl_clip.preview import open_preview


def key(fingerprint, n, original=True):
    return FrameKey(fingerprint, 0, n * (1001 if original else 2002),
                    Fraction(1, 60000 if original else 120000))


def reads(stream, fingerprint, positions, *, original, timed):
    size = (3840, 2160) if original else (1280, 720)
    limit = 750 if original else 150
    keys = [key(fingerprint, n, original) for n in positions]
    rounds = []
    start = now()
    with open_video(stream, fingerprint, h.never) as reader:
        index_ns = now() - start
        require(len(reader.index) == (240 if original else 120), "frame count")
        for n, target in zip(positions, keys, strict=True):
            require(reader.index.key_at(n) == target, "key not in index")
        for _ in range(2 if timed else 1):
            elapsed, rgb = [], []
            for target in keys:
                start = now()
                picture = reader.read(target)
                elapsed.append(now() - start)
                require(picture.key == target and (picture.width, picture.height) == size
                        and len(picture.rgb24) == size[0] * size[1] * 3, "read")
                rgb.append(hashlib.sha256(picture.rgb24).hexdigest())
                del picture
            row = dict(ns=elapsed, rgb=rgb)
            if timed:
                row["summary"] = suite.timing(elapsed, 30, limit)
            rounds.append(row)
    start = now()
    reference = fixture.reference(stream, sorted(positions), *size)
    ref_ns = now() - start
    result = dict(size=list(size), order=list(positions), sha256=fingerprint,
                  index_ns=index_ns, rounds=rounds, reference_ns=ref_ns,
                  reference={str(k): v for k, v in reference.items()})
    suite.validate_reads(result, positions, size, limit if timed else None)
    return result


def verify_clip(clip, fingerprint, first):
    size = os.fstat(clip.stream.fileno()).st_size
    require(0 < size <= 64 << 20 and not clip.stream.writable()
            and clip.duration == Fraction(1001, 500)
            and suite.sha(clip.stream) == clip.fingerprint, "clip identity")
    window = clip.audio
    begin = 8008 * first // 10
    require(window.status == "present" and window.start == window.skip == begin
            and window.stop == begin + 96096 and window.count == 96096 and window.offset == 0
            and window.track.samples == 192192 and window.track.rate == 48000
            and window.track.channels == 1 and window.track.fingerprint == fingerprint,
            "audio range")
    mapping = clip.mapping
    require(len(mapping) == 120 and len(mapping.source) == 240
            and mapping.source.duration == Fraction(1001, 250), "source duration")
    for n in range(120):
        a, b = key(fingerprint, first + n), key(clip.fingerprint, n, False)
        require(mapping.source.key_at(first + n) == a and mapping.preview.key_at(n) == b
                and mapping.to_preview(a) == b and mapping.to_source(b) == a, "mapping")
    require(mapping.at(clip.duration) == key(fingerprint, first + 119), "last frame")
    return dict(sha256=clip.fingerprint, bytes=size, first=first, mapped=len(mapping),
                audio=[window.start, window.count])


def make(source, fingerprint, first, scratch):
    a, b = key(fingerprint, first), key(fingerprint, first + 119)
    start = now()
    with open_preview(source, fingerprint, a, b, scratch, h.never) as clip:
        ready = now()
        row = verify_clip(clip, fingerprint, first)
        row.update(ready_ns=ready - start, validation_ns=now() - ready)
        row["reads"] = reads(clip.stream, clip.fingerprint, suite.ORDER if first == 60 else (0, 119),
                             original=False, timed=first == 60)
        cleanup = now()
    row["cleanup_ns"] = now() - cleanup
    require(clip.stream.closed and not any(scratch.iterdir()), "release")
    return row


def diagnose(source, fingerprint, scratch):
    # A separate call, after all primary measurements. Every hook delegates to the
    # unmodified implementation. Only tool opening is nested within media runs.
    media, writer, ingest = h.media, preview.writer, preview.ingest
    original_tool = media._tool
    events, checks = [], []

    def timed(call, kind):
        def record(*args, **kwargs):
            if kind == "encode":
                label = kind
            else:
                is_digest = kind == "digest"
                side = "source" if args[0 if is_digest else 2] is source else "preview"
                if is_digest:
                    operation = "digest"
                elif args[0] == "ffmpeg.exe":
                    operation = "pcm"
                else:
                    operation = "frames" if "-show_frames" in args[1] or args[1] == preview.sound._ROWS else "probe"
                label = side + "_" + operation
            start = now()
            value = call(*args, **kwargs)
            events.append(dict(step=label, ns=now() - start))
            return value
        return record

    @contextmanager
    def tool(*args, **kwargs):
        start = now()
        with original_tool(*args, **kwargs) as exe:
            checks.append(now() - start)
            yield exe

    a, b = key(fingerprint, 60), key(fingerprint, 179)
    with (patch.object(media, "_tool", tool),
          patch.object(media, "_run", timed(media._run, "read")),
          patch.object(ingest, "_digest", timed(ingest._digest, "digest")),
          patch.object(writer, "_run", timed(writer._run, "encode"))):
        start = now()
        with open_preview(source, fingerprint, a, b, scratch, h.never) as clip:
            ready_ns = now() - start
            verify_clip(clip, fingerprint, 60)
    require(clip.stream.closed and not any(scratch.iterdir()), "diagnostic cleanup")
    return dict(ready_ns=ready_ns, events=events, tool_checks_ns=checks, sha256=clip.fingerprint)


def reject_invalid(source, fingerprint, scratch):
    a, b = key(fingerprint, 0), key(fingerprint, 119)
    bad = ("1" if fingerprint.startswith("0") else "0") + fingerprint[1:]
    denied = []
    for name, identity, start, end, reason in (
        ("fingerprint", bad, a, b, "CONFLICT"),
        ("time_base", fingerprint, replace(a, time_base=Fraction(1, 30)), b, "INVALID"),
        ("out_of_range", fingerprint, a, key(fingerprint, 240), "INVALID"),
    ):
        try:
            with open_preview(source, identity, start, end, scratch, h.never):
                raise ValueError("accepted invalid input")
        except h.media.IngestError as exc:
            require(exc.code == reason, "wrong failure")
            denied.append(name)
        require(not any(scratch.iterdir()), "invalid input residue")
    return denied


def execute(folder, plan, progress):
    fingerprint = plan["sha256"]
    scratch = folder / "scratch"
    scratch.mkdir()
    with h.files.pin(scratch), h.files._file(folder / "input.mp4") as source:
        suite.confirm(source, plan)
        clips = []
        for first in suite.WINDOWS:
            progress["phase"] = "window_" + str(len(clips))
            clips.append(make(source, fingerprint, first, scratch))
            progress["completed_ns"].append(clips[-1]["ready_ns"])
        progress["phase"] = "source"
        original = reads(source, fingerprint, tuple(60 + i for i in suite.ORDER),
                         original=True, timed=True)
        progress["phase"] = "edges"
        edges = reads(source, fingerprint, (0, 119, 120, 239), original=True, timed=False)
        progress["phase"] = "negative"
        negative = reject_invalid(source, fingerprint, scratch)
        progress["phase"] = "diagnostic"
        trace = diagnose(source, fingerprint, scratch)
        suite.confirm(source, plan)
    scratch.rmdir()
    return dict(sha256=fingerprint, clips=clips, source=original, edges=edges, negative=negative,
                trace=trace, residue=0)


def main():
    require(len(sys.argv) == 2, "arguments")
    with suite.workspace(sys.argv[1]) as folder:
        progress = dict(phase="initialize", completed_ns=[])
        try:
            require({p.name for p in folder.iterdir()} == suite.FILES | {"samples.json"}, "workspace")
            before = suite.config()
            require(suite.load(folder / "start.json")["config"] == before, "worker configuration")
            plan = suite.load(folder / "plan.json")
            result = execute(folder, plan, progress)
            progress["phase"] = "verification"
            suite.validate(result, plan)
            require(before == suite.config(), "changed worker")
            suite.publish(folder / "worker.json", result)
        except Exception as exc:
            frame = exc.__traceback__
            lines = []
            while frame:
                lines.append(frame.tb_lineno)
                frame = frame.tb_next
            progress.update(error=type(exc).__name__, lines=lines)
            if isinstance(exc, h.media.IngestError):
                progress.update(code=exc.code, hint=exc.hint)
            suite.publish(folder / "failure.json", progress)
            raise


if __name__ == "__main__":
    main()
