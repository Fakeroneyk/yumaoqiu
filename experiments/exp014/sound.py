"""EXP-014. Read a single zero-based AAC-LC track of the pinned synthetic MP4."""
import re

from experiments.exp013 import run as audio
from rl_audio.window import Track, Window
from rl_wire import decode


_BLOCK = 1024
_PROBE = ["-select_streams", "a", "-show_entries",
          "stream=index,codec_name,profile,codec_type,sample_rate,time_base,start_pts,"
          "duration_ts,channels,channel_layout,nb_frames:"
          "frame=stream_index,pts,nb_samples,duration,channels,channel_layout",
          "-of", "json=compact=1", "-err_detect", "explode", *audio.media._INPUT]
_EXTRACT = ["-xerror", "-nostdin", "-err_detect", "explode", *audio.media._INPUT,
            "-map", "0:1", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]


def check_start(window: Window) -> None:
    """A zero-based MP4 would play delayed sound early. Empty windows stay silent."""
    if type(window) is not Window:
        raise ValueError("audio window")
    if window.status == "present" and window.offset != 0:
        raise ValueError("delayed audio")


def _read(handle, tool, args, limit):
    try:
        raw = audio.media._run(tool, args, handle, lambda out: out.read(limit + 1), audio.handles.never)
    except audio.media.IngestError as exc:
        if exc.code == "INVALID":
            raise ValueError("invalid media") from exc
        raise
    if type(raw) is not bytes or len(raw) > limit:
        raise ValueError("audio output limit")
    return raw


def _scan(raw: bytes, fingerprint: str) -> tuple[Track | None, list[tuple[int, int]]]:
    metadata = decode(raw)
    streams, frames = metadata.get("streams"), metadata.get("frames")
    if (metadata.keys() != {"streams", "frames", "programs", "stream_groups"}
            or metadata["programs"] != [] or metadata["stream_groups"] != []
            or type(streams) is not list or type(frames) is not list):
        raise ValueError("audio metadata")
    if not streams and not frames:
        return None, []
    if len(streams) != 1 or type(streams[0]) is not dict:
        raise ValueError("ambiguous audio")
    info = streams[0]
    rate = info.get("sample_rate")
    if rate not in ("44100", "48000"):
        raise ValueError("audio rate")
    track = Track(fingerprint, info.get("index"), int(rate), info.get("channels"),
                  info.get("start_pts"), info.get("duration_ts"))
    if track.samples * 1000 > track.rate * 5005:
        raise ValueError("audio duration limit")
    layout = "mono" if track.channels == 1 else "stereo"
    count = (track.samples + _BLOCK - 1) // _BLOCK
    # For these fixtures the MP4 includes one AAC priming packet. Decode
    # starts at zero after the edit, with full 1024-sample output blocks.
    if info != dict(index=1, codec_name="aac", profile="LC", codec_type="audio",
                    sample_rate=rate, time_base=f"1/{rate}", start_pts=0,
                    duration_ts=track.samples, channels=track.channels,
                    channel_layout=layout, nb_frames=str(count + 1)):
        raise ValueError("unexpected audio stream")
    if len(frames) != count:
        raise ValueError("audio frame count")
    rows = []
    for i, frame in enumerate(frames):
        pts = i * _BLOCK
        duration = min(_BLOCK, track.samples - pts)
        # Reject boolean values, even when a JSON decoder equates them to 0 or 1.
        if (type(frame) is not dict or
                any(type(frame.get(k)) is not int for k in
                    ("stream_index", "pts", "nb_samples", "duration", "channels")) or
                frame != dict(stream_index=1, pts=pts, nb_samples=_BLOCK, duration=duration,
                              channels=track.channels, channel_layout=layout)):
            raise ValueError("audio frame")
        rows.append((frame["pts"], frame["nb_samples"]))
    return track, rows


def read_audio(handle, fingerprint: str) -> tuple[Track | None, list[tuple[int, int]], bytes]:
    """Borrow the caller's verified video handle. Return untrimmed interleaved PCM."""
    if (handle.closed or handle.writable() or not handle.readable() or not handle.seekable()
            or type(fingerprint) is not str or not re.fullmatch("[a-f0-9]{64}", fingerprint)):
        raise ValueError("audio source")
    metadata = _read(handle, "ffprobe.exe", _PROBE, 65536)
    track, frames = _scan(metadata, fingerprint)
    if track is None:
        return None, [], b""
    size = len(frames) * _BLOCK * track.channels * 2
    pcm = _read(handle, "ffmpeg.exe", _EXTRACT, size)
    if len(pcm) != size:
        raise ValueError("incomplete audio")
    return track, frames, pcm
