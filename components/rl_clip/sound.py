"""AAC validation for the caller's fingerprint-checked, locked video handles."""
from dataclasses import fields
from fractions import Fraction
from math import floor
import re

import rl_ingest as ingest
import rl_media as media
from rl_audio.window import Track, Window
from rl_wire import decode


_BLOCK = 1024
_INFO = ["-select_streams", "a", "-show_entries",
         "stream=index,codec_name,profile,codec_type,sample_rate,time_base,start_pts,"
         "duration_ts,channels,channel_layout,nb_frames",
         "-of", "json=compact=1", *media._INPUT]
_ROWS = ["-select_streams", "a", "-show_entries",
         "packet=stream_index,pts,dts,duration,flags:"
         "packet_side_data=side_data_type,skip_samples,discard_padding,skip_reason,discard_reason:"
         "frame=stream_index,pts,duration,nb_samples,channels,channel_layout",
         "-of", "compact=p=1:nk=1", "-err_detect", "explode", *media._INPUT]
_PCM = ["-xerror", "-nostdin", "-nostats", "-err_detect", "explode", *media._INPUT,
        "-map", "0:1", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]


def _info(stream, fingerprint):
    raw = stream.read(65537)
    media._require(len(raw) <= 65536)
    meta = decode(raw)
    media._require(meta.keys() == {"programs", "stream_groups", "streams"}
                   and meta["programs"] == [] and meta["stream_groups"] == [])
    streams = meta["streams"]
    media._require(type(streams) is list and len(streams) <= 1)
    if not streams:
        return ()  # The runner reserves None for a failed read.
    info = streams[0]
    media._require(type(info) is dict and info.get("sample_rate") in ("44100", "48000"))
    rate = info["sample_rate"]
    track = Track(fingerprint, info["index"], int(rate), info["channels"],
                  info["start_pts"], info["duration_ts"])
    count = (track.samples + _BLOCK - 1) // _BLOCK
    layout = "mono" if track.channels == 1 else "stereo"
    media._require(info == dict(index=track.stream, codec_name="aac", profile="LC", codec_type="audio",
                                sample_rate=rate, time_base=f"1/{rate}", start_pts=0,
                                duration_ts=track.samples, channels=track.channels,
                                channel_layout=layout, nb_frames=str(count + 1)))
    return (track,)


def _probe(handle, fingerprint, cancelled, run):
    media._stop(cancelled)
    media._require(type(fingerprint) is str and re.fullmatch("[a-f0-9]{64}", fingerprint)
                   and not handle.closed and not handle.writable()
                   and handle.readable() and handle.seekable())
    rows = run("ffprobe.exe", _INFO, handle, lambda out: _info(out, fingerprint), cancelled)
    return rows[0] if rows else None


def _expect(stream, text):
    row = stream.readline(128)
    expected = text.encode("ascii")
    media._require(row in (expected + b"\n", expected + b"\r\n"))


def _frames(stream, track, keep):
    # This AAC-LC profile has one discarded priming packet. Check its skip
    # instruction separately from the actual PTS and length of every frame.
    index = track.stream
    _expect(stream, f"packet|{index}|-1024|-1024|1024|KD_|Skip Samples|1024|0|0|0")
    layout = "mono" if track.channels == 1 else "stereo"
    rows = []
    for pts in range(0, track.samples, _BLOCK):
        duration = min(_BLOCK, track.samples - pts)
        _expect(stream, f"packet|{index}|{pts}|{pts}|{duration}|K__")
        _expect(stream, f"frame|{index}|{pts}|{duration}|1024|{track.channels}|{layout}")
        if keep:
            rows.append((pts, _BLOCK))
    media._require(stream.read(1) == b"")
    return rows


def scan(source, fingerprint: str, cancelled) -> Track | None:
    """Validate the complete source track in constant space, without exporting PCM."""
    return _scan(source, fingerprint, cancelled, media._run)


def _scan(source, fingerprint, cancelled, run):
    with ingest._translate():
        track = _probe(source, fingerprint, cancelled, run)
        if track is not None:
            run("ffprobe.exe", _ROWS, source, lambda out: _frames(out, track, False), cancelled)
        media._stop(cancelled)
        return track


def _pcm(stream, size):
    # Reject excess here so the runner can terminate a still-writing child.
    data = stream.read(size + 1)
    media._require(len(data) == size)
    return data


def verify(preview, fingerprint: str, window: Window, cancelled) -> None:
    """Require exactly the window's audio in the zero-based preview, or none."""
    return _verify(preview, fingerprint, window, cancelled, media._run)


def _verify_window(window: Window) -> None:
    media._require(type(window) is Window and all(hasattr(window, f.name) for f in fields(Window))
                   and type(window.status) is str)
    try:
        window.validate_sample()
        window.validate_track()
    except (AttributeError, ValueError, TypeError, OverflowError):
        raise media.IngestError("INVALID", "format") from None
    values = window.start, window.stop, window.skip, window.offset, window.count
    if window.track is None:
        media._require(window.status == "absent" and all(v is None for v in values))
    else:
        media._require(all(type(v) is int and -(2**63) < v < 2**63 for v in values)
                       and window.status == ("present" if window.count else "empty"))


def _verify_sample(window: Window) -> None:
    _verify_window(window)
    media._require(window.sample is not None)
    track = window.track
    if track is None:
        return
    # Check the intersection independently, including early audio ends. Round
    # both absolute times, never the length or the uncropped last frame.
    begin = window.first.pts * window.source.time_base
    end = begin + window.sample.duration
    start = floor(begin * track.rate + Fraction(1, 2))
    stop = floor(end * track.rate + Fraction(1, 2))
    first = max(start, track.start)
    count = max(0, min(stop, track.start + track.samples) - first)
    # At a disjoint boundary the earlier interval is exhausted in full.
    skip = min(first - track.start, track.samples)
    offset = min(first - start, stop - start)
    media._require(window.start == start and window.stop == stop and window.count == count
                   and window.skip == skip and window.offset == offset)


def _verify(preview, fingerprint, window, cancelled, run):
    with ingest._translate():
        media._require(type(window) is Window and hasattr(window, "sample"))
        if window.sample is None:
            _verify_window(window)
            limit = 8
        else:
            _verify_sample(window)
            limit = 10
        track = _probe(preview, fingerprint, cancelled, run)
        if window.status != "present":
            media._require(track is None)
        else:
            media._require(window.offset == 0 and type(track) is Track)
            try:
                track.validate()
            except ValueError:
                raise media.IngestError("INVALID", "format") from None
            media._require(track.stream == 1
                           and track.rate == window.track.rate and track.channels == window.track.channels
                           and track.samples == window.count and track.samples <= limit * track.rate)
            rows = run("ffprobe.exe", _ROWS, preview, lambda out: _frames(out, track, True), cancelled)
            size = len(rows) * _BLOCK * track.channels * 2
            pcm = run("ffmpeg.exe", _PCM, preview, lambda out: _pcm(out, size), cancelled)
            try:
                window.trim(fingerprint, 1, track, rows, pcm)
            except ValueError:
                raise media.IngestError("INVALID", "format") from None
        media._stop(cancelled)
