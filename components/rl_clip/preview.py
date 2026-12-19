"""Produce a verified, read-only MP4 window without accepting media paths."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from fractions import Fraction
import io
import math
from pathlib import Path
from typing import BinaryIO

import rl_ingest as ingest
import rl_media as media
from rl_audio.window import Window, plan
from rl_preview.mapping import PreviewMap
from rl_timeline.index import FrameKey
from rl_timeline.reader import _open_video, open_video
from rl_wire import decode

from . import sound, writer


_STREAMS = ["-show_entries",
            "stream=index,codec_type,codec_name,pix_fmt,width,height,sample_aspect_ratio,"
            "color_transfer,color_primaries,color_space:stream_disposition=attached_pic:"
            "stream_side_data=side_data_type,rotation", "-of", "json", *media._INPUT]
_MAX_OUTPUT = 64 * 1024 * 1024
_SOURCE_TB = Fraction(1, 60000)
_PREVIEW_TB = Fraction(1, 120000)


@dataclass(frozen=True, slots=True)
class Clip:
    stream: BinaryIO = field(repr=False)
    mapping: PreviewMap
    audio: Window
    fingerprint: str
    duration: Fraction


def _streams(out):
    payload = out.read(65537)
    media._require(len(payload) <= 65536)
    rows = decode(payload)["streams"]
    media._require(type(rows) is list and 1 <= len(rows) <= 32)
    for i, row in enumerate(rows):
        index = row["index"]
        cover = row["disposition"]["attached_pic"]
        media._require(type(index) is int and index == i and type(cover) is int and cover in (0, 1))
        media._require(row["codec_type"] == "video" or not cover)
    return rows


def _profile(file, index, cancelled, *, output=False, tools=None):
    run = media._run if tools is None else tools.run
    rows = run("ffprobe.exe", _STREAMS, file, _streams, cancelled)
    video = [r for r in rows if r["codec_type"] == "video" and not r["disposition"]["attached_pic"]]
    media._require(len(video) == 1 and video[0]["index"] == index.stream)
    info = video[0]
    media._require(info.get("sample_aspect_ratio") == "1:1" and not info.get("side_data_list"))
    media._require(info.get("color_transfer") in (None, "bt709", "bt470bg", "smpte170m", "iec61966-2-1"))
    media._require(info.get("color_primaries") in (None, "bt709", "bt470bg", "smpte170m"))
    media._require(info.get("color_space") in (None, "bt709", "bt470bg", "smpte170m"))
    w, height = info["width"], info["height"]
    media._require(type(w) is type(height) is int and 0 < w <= 8192 and 0 < height <= 8192)
    media._require(w * height <= media._MAX_PIXELS)
    if output:
        media._require(index.stream == 0 and index.time_base == _PREVIEW_TB
                       and info.get("codec_name") == "h264" and info.get("pix_fmt") == "yuv420p")
        media._require(len(rows) == 1 or (len(rows) == 2 and rows[1]["codec_type"] == "audio"
                                          and rows[1].get("codec_name") == "aac"))
    else:
        media._require(index.time_base == _SOURCE_TB and info.get("codec_name") in ("h264", "hevc")
                       and info.get("pix_fmt") in ("yuv420p", "yuv420p10le"))
    return w, height


def _fit(w, height):
    # Keep square pixels and the exact source aspect ratio, with even output dimensions.
    common = math.gcd(w, height)
    x, y = w // common, height // common
    scale = min(common, 1280 // x, 720 // y)
    scale -= scale % 2
    media._require(scale > 0)
    return x * scale, y * scale


def _interval(index, first, last):
    start, stop = index.ordinal(first), index.ordinal(last) + 1
    frames = stop - start
    media._require(1 <= frames <= 1024 and index.time_base == _SOURCE_TB)
    if stop < len(index):
        end = index.key_at(stop).pts
    else:
        ticks = index.duration / index.time_base
        media._require(ticks.denominator == 1)
        end = index.key_at(0).pts + ticks.numerator
    media._require(end < 2**63 and 0 < (end - first.pts) * index.time_base <= 8)
    return frames, end


def _arguments(window, end, frames, size):
    media._require(type(window) is Window and hasattr(window, "sample"))
    if window.sample is not None:
        sound._verify_sample(window)
        span = window.sample
        media._require(window.source.time_base == _SOURCE_TB and type(end) is int and end == span.end_pts
                       and type(frames) is int and frames == span.frames)
    video = window.source
    width, height = size
    timescale = 120000
    args = ["-v", "error", "-xerror", "-nostdin", "-nostats", "-copyts", "-noautorotate",
            "-max_alloc", "268435456", "-err_detect", "explode", "-max_pixels", str(media._MAX_PIXELS),
            *media._INPUT, "-map", f"0:{video.stream}"]
    if window.status == "present":
        media._require(window.offset == 0)
        track = window.track
        # A second lossy encode can erase short stereo transients. Reserve the
        # higher rate only for the bounded, ten-second inspection clip.
        stereo_rate = "480k" if window.sample is not None else "224k"
        timescale = math.lcm(timescale, track.rate)
        # Decode from the start; crop in samples after the source priming edit.
        args += ["-map", f"0:{track.stream}", "-af",
                 f"atrim=start_sample={window.skip}:end_sample={window.skip + window.count},asetpts=PTS-STARTPTS",
                 "-c:a", "aac", "-profile:a", "aac_low", "-b:a", "128k" if track.channels == 1 else stereo_rate]
    else:
        args += ["-an"]
    tail = end - window.last.pts
    args += ["-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1", "-sn", "-dn",
             "-vf", f"trim=start_pts={window.first.pts}:end_pts={end},setpts=PTS-STARTPTS,"
                    f"scale={width}:{height},setsar=1,format=yuv420p",
             "-c:v", "libx264", "-threads:v", "1", "-preset", "veryfast", "-g", "30", "-bf", "0",
             "-enc_time_base:v", "1/60000", "-fps_mode:v", "passthrough",
             "-movie_timescale", str(timescale), "-video_track_timescale", "120000",
             "-stats_enc_pre:v", "pipe:2", "-stats_enc_pre_fmt:v", "{n} {pts} {ptsi} {tb} {tbi}",
             "-bsf:v", f"setts=duration='if(eq(N,{frames - 1}),{tail},DURATION)'",
             "-fs", str(_MAX_OUTPUT), "-f", "mp4", "-fd", "1", "fd:"]
    return args


def _identity(file):
    return ingest._identity(ingest._handle(file))


def _confirm(file, identity, fingerprint, cancelled):
    if _identity(file) != identity:
        raise media.IngestError("CONFLICT", "changed")
    actual = ingest._digest(file, identity[-1], cancelled, lambda *_: None, "checking")
    if actual != fingerprint or _identity(file) != identity:
        raise media.IngestError("CONFLICT", "changed")


def _make(stack, source, expected, first, last, scratch, cancelled):
    media._stop(cancelled)
    if (not isinstance(source, io.IOBase) or source.closed or source.writable()
            or not source.readable() or not source.seekable() or not isinstance(scratch, Path)):
        raise media.IngestError("DENIED", "denied")
    media._require(type(first) is FrameKey and type(last) is FrameKey)
    original = _identity(source)

    def check():
        if cancelled():
            return True
        if source.closed or _identity(source) != original:
            raise media.IngestError("CONFLICT", "changed")
        return False

    with open_video(source, expected, check) as video:
        index = video.index
        frames, end = _interval(index, first, last)
        size = _fit(*_profile(source, index, check))
        audio = plan(index, first, last, sound.scan(source, expected, check))
    clip, _ = _render(stack, source, original, expected, audio, end, frames, size, scratch, check)
    return clip


def _render(stack, source, original, expected, audio, end, frames, size, scratch, check, tools=None):
    """Generate and verify the output under the same locks as the supplied source plan."""
    args = _arguments(audio, end, frames, size)
    encode = (writer.encode(source, scratch, args, frames, check) if tools is None else
              writer._encode(source, scratch, args, frames, check, tools.tool))
    output, stats = stack.enter_context(encode)
    generated = _identity(output)
    media._require(0 < generated[-1] <= _MAX_OUTPUT)
    key = ingest._digest(output, generated[-1], check, lambda *_: None, "checking")
    reader = (open_video(output, key, check) if tools is None else
              _open_video(output, key, check, tools))
    preview = stack.enter_context(reader)
    media._require(_profile(output, preview.index, check, output=True, tools=tools) == size)
    mapping = PreviewMap(audio.source, preview.index, audio.first, audio.last, key, stats,
                         sample=audio.sample)
    if tools is None:
        sound.verify(output, key, audio, check)
    else:
        sound._verify(output, key, audio, check, tools.run)
    _confirm(source, original, expected, check)
    _confirm(output, generated, key, check)
    output.seek(0)
    media._stop(check)
    return Clip(output, mapping, audio, key, mapping.preview.duration), preview


@contextmanager
def open_preview(source, expected_sha256, first, last, scratch, cancelled):
    """Borrow a protected source exclusively. Expose the validated window until exit."""
    if not callable(cancelled):
        raise media.IngestError("INVALID", "format")
    with ExitStack() as stack:
        with ingest._translate(staging=True):
            try:
                clip = _make(stack, source, expected_sha256, first, last, scratch, cancelled)
            except RuntimeError:
                # The probe may fail to start a pipe reader after launching the tool.
                # Its runner reaps the child before this boundary translates the error.
                raise media.IngestError("UNAVAILABLE", "tool") from None
            except (ValueError, TypeError, KeyError, IndexError, OverflowError):
                raise media.IngestError("INVALID", "format") from None
        # Never translate exceptions raised by the consumer as media failures.
        yield clip
