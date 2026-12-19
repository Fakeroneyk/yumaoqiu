"""Generate and verify the local synthetic inputs for EXP-014, using handles only."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
import math
import os
from pathlib import Path
import subprocess

from experiments.exp013 import run as audio


handles = audio.handles
media = audio.media


@dataclass(frozen=True, slots=True)
class Spec:
    """All stop positions are exclusive. Audio indices count samples per channel."""
    name: str
    codec: str
    rate: int | None
    channels: int | None
    samples: int | None
    first: int
    stop: int
    start_pts: int
    end_pts: int
    audio_first: int | None
    audio_stop: int | None
    audio_streams: int = 1
    vfr: bool = False


# These are test oracles, not measurements inferred from a generated file.
SPECS = {
    "g01": Spec("g01", "h264", 48000, 2, 144144, 17, 137, 17017, 137137, 13614, 109710),
    "g02": Spec("g02", "h264", 44100, 2, 132432, 17, 137, 17017, 137137, 12507, 100796),
    "g03": Spec("g03", "hevc", 48000, 1, 148944, 60, 180, 60060, 180180, 48048, 144144),
    "g04": Spec("g04", "hevc", 48000, 1, 134064, 60, 180, 60060, 180180, 48048, 134064),
    "g05": Spec("g05", "h264", 48000, 1, 240240, 50, 91, 170170, 244244, 136136, 195395, vfr=True),
    "g06": Spec("g06", "h264", None, None, None, 17, 137, 17017, 137137, None, None, 0),
}
SPECS["multi"] = replace(SPECS["g01"], name="multi", audio_streams=2)


def _signal(spec):
    if not spec.audio_streams:
        return None
    # Use the full sweep in the test region, independent sweeps on either side.
    lengths = (spec.audio_first, spec.audio_stop - spec.audio_first, spec.samples - spec.audio_stop)
    return b"".join(audio.signal(spec.rate, spec.channels, n) for n in lengths if n)


def _arguments(spec):
    # A finite video generator lets a longer sound track run to its own end.
    args = ["-v", "error", "-xerror", "-nostdin", "-nostats", "-copyts",
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=60000/1001:duration=3.003"]
    if spec.audio_streams:
        args += ["-protocol_whitelist", "pipe", "-f", "s16le", "-ar", str(spec.rate),
                 "-ac", str(spec.channels), "-i", "pipe:0"]
    args += ["-map", "0:v:0"] + ["-map", "1:a:0"] * spec.audio_streams
    args += ["-map_metadata", "-1", "-threads:v", "1", "-g", "30", "-bf", "0",
             "-enc_time_base:v", "1/60000", "-fps_mode:v", "passthrough",
             "-video_track_timescale", "60000"]
    if spec.codec == "hevc":
        args += ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",
                 "-preset:v", "ultrafast", "-x265-params", "pools=2:frame-threads=1:log-level=error"]
    else:
        args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset:v", "veryfast"]
    if spec.vfr:
        # Keep EXP-011's display order. With no following frame to establish
        # the final interval the muxer otherwise falls back to 1001 ticks.
        args += ["-vf", "select='lt(n,60)+between(n,60,119)*not(mod(n,2))+gte(n,120)*not(mod(n,4))',"
                        "setpts=PTS+120",
                 "-bsf:v", "setts=duration='if(eq(N,104),4004,DURATION)'"]
    if spec.audio_streams:
        args += ["-c:a", "aac", "-profile:a", "aac_low", "-b:a", "128k" if spec.channels == 1 else "224k"]
    timescale = math.lcm(120000, spec.rate or 1)
    return [*args, "-movie_timescale", str(timescale), "-f", "mp4", "-fd", "1", "fd:"]


def _encode(writer, spec, pcm):
    with media._tool("ffmpeg.exe", handles.never) as exe:
        child = subprocess.run([exe, *_arguments(spec)], input=pcm,
                               stdin=subprocess.DEVNULL if pcm is None else None,
                               stdout=writer, stderr=subprocess.PIPE, cwd=media._BIN,
                               env={"SystemRoot": os.environ["SystemRoot"]}, timeout=30,
                               close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
    size = writer.seek(0, 2)
    if child.returncode != 0 or child.stderr != b"" or not 0 < size < 4 * 1024 * 1024:
        raise ValueError("synthetic encode")
    return size


def _verify(spec, meta):
    streams = meta["streams"]
    if len(streams) != 1 + spec.audio_streams:
        raise ValueError("synthetic stream count")
    frames = [[] for _ in streams]
    for row in meta["frames"]:
        stream = row["stream_index"]
        if (type(stream) is not int or not 0 <= stream < len(streams)
                or type(row["pts"]) is not int or type(row["duration"]) is not int):
            raise ValueError("synthetic frame")
        frames[stream].append(row)
    for i, stream in enumerate(streams):
        if (type(stream["index"]) is not int or stream["index"] != i
                or type(stream["start_pts"]) is not int or type(stream["duration_ts"]) is not int):
            raise ValueError("synthetic stream")

    if spec.vfr:
        steps = [1001] * 60 + [2002] * 30 + [4004] * 15
        origin = 120120
    else:
        steps = [1001] * 180
        origin = 0
    video = streams[0]
    if (video["codec_type"] != "video" or video["codec_name"] != spec.codec
            or video["pix_fmt"] != ("yuv420p10le" if spec.codec == "hevc" else "yuv420p")
            or (video["width"], video["height"]) != (320, 180) or video["time_base"] != "1/60000"
            or video["start_pts"] != origin or video["duration_ts"] != sum(steps)):
        raise ValueError("synthetic video stream")
    pts = [origin]
    for row, step in zip(frames[0], steps, strict=True):
        if row["pts"] != pts[-1] or row["duration"] != step:
            raise ValueError("synthetic display interval")
        pts.append(row["pts"] + step)
    if (pts[spec.first], pts[spec.stop]) != (spec.start_pts, spec.end_pts):
        raise ValueError("synthetic window")

    for i, stream in enumerate(streams[1:], 1):
        if (stream["codec_type"] != "audio" or stream["codec_name"] != "aac" or stream["profile"] != "LC"
                or stream["time_base"] != f"1/{spec.rate}" or stream["sample_rate"] != str(spec.rate)
                or type(stream["channels"]) is not int or stream["channels"] != spec.channels
                or stream["start_pts"] != 0 or stream["duration_ts"] != spec.samples):
            raise ValueError("synthetic audio stream")
        for row, sample in zip(frames[i], range(0, spec.samples, 1024), strict=True):
            if (row["pts"] != sample or row["nb_samples"] != 1024
                    or row["duration"] != min(1024, spec.samples - sample)):
                raise ValueError("synthetic audio frame")
    return dict(video_frames=len(steps), video_tb=video["time_base"], first_pts=origin, last_pts=pts[-2],
                last_duration=steps[-1], audio_streams=len(streams) - 1, audio_frames=list(map(len, frames[1:])))


def _inspect(clip, spec):
    args = ["-show_entries", "stream=index,codec_type,codec_name,profile,pix_fmt,width,height,start_pts,"
            "time_base,duration_ts,sample_rate,channels:frame=stream_index,pts,duration,nb_samples:"
            "frame_side_data=", "-of", "json=compact=1", *media._INPUT]
    raw = media._run("ffprobe.exe", args, clip, lambda out: out.read(131073), handles.never)
    if len(raw) > 131072:
        raise ValueError("synthetic metadata size")
    details = _verify(spec, audio.rl_wire.decode(raw))
    return dict(details, probe_sha256=audio.sha(raw))


@contextmanager
def source(folder, spec):
    """Yield (locked read-only handle, paths-free metadata) for exactly one fixture."""
    if type(spec) is not Spec or SPECS.get(spec.name) is not spec:
        raise ValueError("unsupported synthetic case")
    if not isinstance(folder, Path) or not folder.is_relative_to(audio.ROOT / ".local") or ".." in folder.parts:
        raise ValueError("synthetic workspace")
    audio.files.require_local(folder)
    with ExitStack() as stack:
        for path in (*reversed(folder.parents), folder):
            if path != Path(folder.anchor):
                stack.enter_context(audio.files.pin(path))
        pcm = _signal(spec)
        with handles.temporary(folder) as dest:
            size = _encode(dest, spec, pcm)
            clip = stack.enter_context(handles.readonly(dest))
        fingerprint = handles.digest(clip)
        details = _inspect(clip, spec)
        record = dict(details, source=fingerprint, bytes=size, pcm_sha256=audio.sha(pcm) if pcm else None,
                      encode_args=_arguments(spec))
        clip.seek(0)
        yield clip, record
        if handles.digest(clip) != fingerprint:
            raise ValueError("synthetic input changed")
