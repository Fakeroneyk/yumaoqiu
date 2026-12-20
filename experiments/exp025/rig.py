"""EXP-025A. Strictly local, paired sources and two independent reads per picture."""
from contextlib import contextmanager
import json
import os
import subprocess
from threading import Event, Thread
from time import perf_counter_ns

import capture as c
from reference import check_picture, digest, require
import rl_media as media
import clocks
import flow
import landmarks
import watch


CASES = {name+"-"+mode: (name, mode) for name in landmarks.NAMES for mode in ("intra", "gop")}
CASES["tail"] = ("cross", "tail")


def path(key):
    require(type(key) is str and key in CASES, "unknown recording")
    return key+".mp4"


def encoding(mode):
    require(type(mode) is str and mode in clocks.MODES, "encoder profile")
    offset = r"mod(N\,2)" if mode == "tail" else r"mod(min(N\,36)\,2)"
    return ["-protocol_whitelist", "pipe", "-f", "rawvideo", "-s", "320x180",
            "-pix_fmt", "rgb24", "-framerate", "12", "-i", "pipe:0", "-map", "0:v:0",
            "-vf", "settb=1/60000,setpts=9000+5000*N+1000*"+offset,
            "-fps_mode", "passthrough", "-enc_time_base:v", "1/60000",
            "-c:v", "libx264", "-preset", "veryfast", "-g", "1" if mode == "intra" else "16",
            "-bf", "0" if mode == "intra" else "2",
            "-x264-params", "scenecut=0:b-adapt=0:b-pyramid=none:open-gop=0",
            "-qp", "3", "-pix_fmt", "yuv420p", "-threads:v", "1", *c._OUT]


def child(exe, args, source, output):
    return subprocess.Popen([exe, *args], stdin=source, stdout=output, stderr=subprocess.PIPE,
                            close_fds=True, cwd=media._BIN, creationflags=subprocess.CREATE_NO_WINDOW,
                            env={"SystemRoot": os.environ["SystemRoot"]})


@contextmanager
def guard(proc, deadline, cancel):
    """The caller owns and reaps the child even if monitoring cannot start."""
    stop, errors = Event(), []

    def check():
        media._stop(cancel)
        deadline.check()

    def monitor():
        while not stop.wait(0.025):
            try:
                check()
            except BaseException as error:
                errors.append(error)
                watch.terminate(proc)
                return

    check()
    watcher = Thread(target=monitor, name="paired-film-guard")
    try:
        watcher.start()
        yield
        require(proc.wait() == 0, "failed codec")
    finally:
        stop.set()
        if watcher.ident is not None:
            watcher.join()
        if errors:
            raise errors[0]
    check()


def encode(stack, folder, tools, key, frames, cancel):
    target = folder/path(key)
    name, mode = CASES[key]
    landmarks.originals(name, frames)
    args = ["-nostdin", "-v", "error", "-xerror", "-n", *encoding(mode)]
    with tools.tool("ffmpeg.exe", cancel) as exe, c.ingest._private(target, True) as output:
        with watch.owned(child(exe, args, subprocess.PIPE, output)) as proc:
            with guard(proc, flow.Deadline(idle=30, total=30), cancel):
                _, stderr = proc.communicate(b"".join(frames))
                require(not stderr, "encoder reported an error")
        os.fsync(output.fileno())
        size = os.fstat(output.fileno()).st_size
        require(0 < size < c.LIMIT, "encoding size")
        sha = c.file_digest(output)
    handle = stack.enter_context(c.files._file(target))
    require(c.file_digest(handle) == sha, "encoding changed")
    return handle, sha, size


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate probe key")
    return dict(pairs)


def parse(out):
    data = out.read(262145)
    require(len(data) <= 262144, "probe limit")
    report = json.loads(data, object_pairs_hook=unique, parse_constant=lambda _: require(False, "number"))
    require(type(report) is dict and report.keys() == {"streams", "packets_and_frames", "programs",
            "stream_groups"} and report["programs"] == report["stream_groups"] == [], "probe shape")
    return report


def check_details(info, axis):
    expected = dict(codec="h264", width=320, height=180, rotation="0", frames=clocks.N, stream=0,
                    durationMs=(axis["stop"]-axis["pts"][0])//60)
    require(type(info) is dict and info.keys() == expected.keys(), "inspection fields")
    clocks.fields(info, **expected)


def unpack(pipe, side, axis, deadline, cancel):
    pictures = []
    peak = flow.Peak()
    flow.header(side)
    for pts, duration in zip(axis["pts"], axis["transport"], strict=True):
        media._stop(cancel)
        view, _ = flow.read_frame(pipe, side, pts, duration, "0", deadline, peak)
        pictures.append(view.tobytes())
        del view
    flow.finish(pipe, side)
    require(len(pictures) == clocks.N and peak.frames == 1 and not peak.retained(), "frame count")
    return tuple(pictures)


def continuous(tools, handle, axis, cancel):
    with tools.tool("ffmpeg.exe", cancel) as exe:
        handle.seek(0)
        with watch.owned(child(exe, flow.arguments(media._INPUT), handle, subprocess.PIPE)) as proc:
            deadline = flow.Deadline(idle=30, total=60)
            with guard(proc, deadline, cancel):
                return unpack(proc.stdout.raw, proc.stderr, axis, deadline, cancel)


def census(counts):
    # Each source: encode + tee + 41 seeks, packet/frame probe + 2 inspection + 2 reader probes.
    require(c.canonical(dict(counts)) == c.canonical({"ffmpeg.exe": 559, "ffprobe.exe": 65}),
            "tool count")


def check(stack, folder, key, tools, original, cancel):
    name, mode = CASES[key]
    before = perf_counter_ns()
    handle, fp, size = encode(stack, folder, tools, key, original, cancel)
    start = perf_counter_ns()
    probe = ["-show_entries", clocks.ENTRIES, "-of", "json", *media._INPUT]
    report = tools.run("ffprobe.exe", probe, handle, parse, cancel)
    axis = clocks.table(mode, report, size)
    info = c.inspection.describe(handle, fp, cancel, lambda *_: None)
    check_details(info, axis)
    with c.reader._open_video(handle, fp, cancel, tools) as video:
        anchors = clocks.check_index(axis, video.index, fp)
        scanned = perf_counter_ns()
        pictures = continuous(tools, handle, axis, cancel)
        streamed = perf_counter_ns()
        for i in reversed(range(clocks.N)):
            expected = video.index.key_at(i)
            check_picture(video.read(expected), expected, pictures[i])
    sought = perf_counter_ns()
    require(c.file_digest(handle) == fp, "modified source")
    witness = landmarks.Check(name, original)
    evidence = [witness.picture(i, picture) for i, picture in enumerate(pictures)]
    asset = dict(sha256=fp, bytes=size, axis=axis, details=info, seek_from=anchors, evidence=evidence,
                 decoded=[digest(p) for p in pictures], probe_sha=digest(c.canonical(report)))
    timing = dict(encode=start-before, inspect=scanned-start, tee=streamed-scanned,
                  seek=sought-streamed, verify=perf_counter_ns()-sought)
    return handle, asset, timing
