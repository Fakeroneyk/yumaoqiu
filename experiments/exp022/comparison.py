"""Prove frame and byte equivalence before interpreting the seek performance."""
from contextlib import contextmanager
from fractions import Fraction
import hashlib
from time import perf_counter_ns

from experiments.exp015 import fixture
from experiments.exp022 import seek
from experiments.exp022.discover import h, require, same, suite
from rl_audio.window import plan as sound_plan
from rl_clip import preview, writer
from rl_session.session import open_session
from rl_timeline.index import Timeline


WINDOWS = ((0, 120), (1291, 120), (1307, 120), (1319, 120), (1320, 120), (1439, 1))
SIZE = (320, 180)
CLOCK = Fraction(1, 60000)


def timeline(data):
    keys = set(data["keys"])
    return Timeline(data["sha256"], 0, CLOCK, (
        (t, i in keys, data["tail"] if i == 1439 else None) for i, t in enumerate(data["pts"])))


def _expected(index, first, count):
    a = index.key_at(first)
    b = index.key_at(first + count - 1)
    until = index.duration if first + count == len(index) else index.elapsed(index.key_at(first + count))
    pts = [index.key_at(i).pts for i in range(first, first + count)]
    ticks = int((until - index.elapsed(a)) / CLOCK)
    args = preview._arguments(sound_plan(index, a, b, None), a.pts + ticks, count, SIZE)
    return ticks, pts, args


def _attempts(row, data, first, pts, args):
    eligible = [k for k in data["keys"] if 0 < k <= first]
    expected = eligible[-3:][::-1] + [0]
    steps = row["attempts"]
    require(type(steps) is list and 0 < len(steps) <= len(expected), "attempt count")
    previous = row["started"]
    for i, step in enumerate(steps):
        start, end = step["start_ns"], step["end_ns"]
        require(type(start) is type(end) is int and previous <= start < end <= row["ready"], "attempt timing")
        previous = end
        k = expected[i]
        us = None
        cmd = args.copy()
        if k:
            us = (data["pts"][k] * 50) // 3
            split = cmd.index("-protocol_whitelist")
            cmd[split:split] = ["-seek_timestamp", "1", "-ss", str(us) + "us", "-noaccurate_seek"]
        record = dict(anchor=k, us=us, args=cmd, start_ns=start, end_ns=end, error=None)
        if i + 1 < len(steps):
            missing = step["missing"]
            require(type(missing) is int and 0 < missing < len(pts), "missing prefix")
            record.update(error="INVALID", missing=missing,
                          suffix_sha256=hashlib.sha256(h.expected_log(pts[missing:])).hexdigest())
        require(same(step, record), "attempt record")
    # The encoder and all retries share one deadline. RGB verification and
    # cleanup happen after the final successful check and have separate clocks.
    require(steps[-1]["end_ns"] - steps[0]["start_ns"] < writer._TIMEOUT * 1_000_000_000,
            "attempt deadline")


def _check_images(item, data, first, ticks, pts):
    require(same(item["source"], [data["sha256"], 0, first, first + len(pts) - 1]), "source binding")
    suite.check_sha(item["sha256"])
    require(item["sha256"] != data["sha256"] and type(item["bytes"]) is int
            and 0 < item["bytes"] <= preview._MAX_OUTPUT, "output")
    require(item["stats"] == h.expected_log(pts).decode("ascii"), "encoder timestamps")
    require(same(item["frames"], [[p, (p - pts[0]) * 2] for p in pts])
            and same(item["ticks"], ticks), "display timeline")
    require(type(item["rgb"]) is list and len(item["rgb"]) == len(pts), "image count")
    for digest in item["rgb"]:
        suite.check_sha(digest)


def verify(rows, data):
    """Recompute anchors, trims and the full display clock independently of the seek code."""
    index = timeline(data)
    require(type(rows) is list and len(rows) == len(WINDOWS) * 2, "pair count")
    previous = retries = fallback = 0
    for slot, (first, count) in enumerate(WINDOWS):
        ticks, pts, args = _expected(index, first, count)
        baseline = None
        for i, mode in enumerate(("sequential", "seek")):
            row = rows[2 * slot + i]
            require(same([row["mode"], row["first"], row["count"]], [mode, first, count]), "order")
            times = [row[key] for key in ("started", "ready", "checked", "closed")]
            require(all(type(t) is int for t in times) and previous < times[0] < times[1] < times[2] < times[3],
                    "sequence")
            require(row["released"] is True, "residue")
            previous = times[-1]
            _check_images(row["clip"], data, first, ticks, pts)
            if mode == "sequential":
                require(row["attempts"] == [], "reference must be sequential")
                baseline = row["clip"]
            else:
                _attempts(row, data, first, pts, args)
                retries += len(row["attempts"]) - 1
                fallback += int(len(row["attempts"]) > 1 and row["attempts"][-1]["us"] is None)
                require(same(baseline, row["clip"]), "different output for identical interval")
    return dict(pairs=len(WINDOWS), compared_frames=sum(n for _, n in WINDOWS),
                retries=retries, sequential_fallback=fallback)


def _rgb(stream, count, session):
    args = ["-nostdin", "-nostats", "-xerror", "-noautorotate", "-err_detect", "explode",
            "-max_pixels", str(h.media._MAX_PIXELS), *h.media._INPUT, "-map", "0:0", "-an",
            "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-threads:v", "1",
            "-f", "rawvideo", "pipe:1"]
    raw = session._tools.run("ffmpeg.exe", args, stream,
                             lambda out: fixture._hash_frames(out, range(count), SIZE[0] * SIZE[1] * 3),
                             fixture._deadline(90))
    return [raw[n] for n in range(count)]


def _clip(clip, index, first, count, session):
    mapping, stream = clip.mapping, clip.stream
    require(not stream.writable() and len(mapping) == count and clip.audio.status == "absent"
            and mapping.source is index and mapping.preview.time_base == Fraction(1, 120000), "clip profile")
    frames = []
    for n in range(count):
        a = index.key_at(first + n)
        b = mapping.preview.key_at(n)
        require(mapping.to_source(b) == a and mapping.to_preview(a) == b
                and mapping.at(mapping.preview.elapsed(b)) == a, "mapping")
        frames.append([a.pts, b.pts])
    require(mapping.at(clip.duration) == index.key_at(first + count - 1), "end of clip")
    ticks = clip.duration / CLOCK
    require(ticks.denominator == 1, "fractional tick")
    rgb = _rgb(stream, count, session)
    require(suite.sha(stream) == clip.fingerprint, "changed output")
    bound = [mapping.source.fingerprint, mapping.source.stream, mapping.source.ordinal(clip.audio.first),
             mapping.source.ordinal(clip.audio.last)]
    return dict(source=bound, sha256=clip.fingerprint, bytes=stream.seek(0, 2), stats=mapping.stats.decode("ascii"),
                frames=frames, ticks=ticks.numerator, rgb=rgb)


@contextmanager
def _sequential(session, a, b, scratch):
    with session.preview(a, b, scratch) as window:
        yield window.clip


def compare(folder, stream, data, rows):
    """Run only inside discover.generated. Retain diagnostics even if a pair fails."""
    scratch = folder / "scratch"
    scratch.mkdir()
    with h.files.pin(scratch), open_session(stream, data["sha256"], h.never) as session:
        index = session.index
        expected = timeline(data)
        require(index.stream == 0 and session._size == SIZE and session._track is None
                and len(index) == len(expected) == 1440 and index.duration == expected.duration,
                "source profile")
        for n in range(len(index)):
            require(index.seek(index.elapsed(index.key_at(n))) == expected.seek(expected.elapsed(expected.key_at(n))),
                    "source index")
        for first, count in WINDOWS:
            a, b = index.key_at(first), index.key_at(first + count - 1)
            for mode in ("sequential", "seek"):
                row = dict(mode=mode, first=first, count=count, attempts=[], started=perf_counter_ns())
                rows.append(row)
                trial = (_sequential(session, a, b, scratch) if mode == "sequential" else
                         seek.anchored(session, a, b, scratch, row["attempts"]))
                with trial as clip:
                    row["ready"] = perf_counter_ns()
                    row["clip"] = _clip(clip, index, first, count, session)
                    row["checked"] = perf_counter_ns()
                row["closed"] = perf_counter_ns()
                row["released"] = clip.stream.closed and not any(scratch.iterdir())
                require(row["released"], "temporary output not released")
            require(same(rows[-1]["clip"], rows[-2]["clip"]), "pair mismatch")
    scratch.rmdir()
    return verify(rows, data)
