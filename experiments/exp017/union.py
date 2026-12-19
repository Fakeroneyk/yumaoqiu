"""EXP-017. Project a single bounded FFprobe answer into both legacy schemas."""
from io import BytesIO
import json
import re

import rl_media as media
from rl_clip import preview, sound
from rl_wire import decode


ARGS = ["-show_entries",
        "stream=index,codec_type,codec_name,profile,pix_fmt,width,height,sample_aspect_ratio,"
        "color_transfer,color_primaries,color_space,sample_rate,time_base,start_pts,duration_ts,"
        "channels,channel_layout,nb_frames:stream_disposition=attached_pic:"
        "stream_side_data=side_data_type,rotation", "-of", "json", *media._INPUT]

_COMMON = {"index", "codec_type", "codec_name"}
_CLOCK = {"profile", "time_base", "start_pts", "duration_ts", "nb_frames"}
_AUDIO = {"sample_rate", "channels", "channel_layout"}
_IMAGE = {"width", "height", "sample_aspect_ratio", "pix_fmt", "color_transfer",
          "color_primaries", "color_space", "side_data_list"}
_LIMIT = 65536
_REQUIRE = media._require


def _packet(rows):
    data = {"programs": [], "stream_groups": [], "streams": rows}
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    _REQUIRE(len(raw) <= _LIMIT)
    return raw


def _project(payload):
    _REQUIRE(type(payload) is bytes and len(payload) <= _LIMIT)
    doc = decode(payload)
    _REQUIRE(doc.keys() == {"streams", "programs", "stream_groups"}
             and doc["programs"] == [] and doc["stream_groups"] == [])
    rows = doc["streams"]
    _REQUIRE(type(rows) is list and 1 <= len(rows) <= 32)
    images, audio = [], []
    for i, row in enumerate(rows):
        _REQUIRE(type(row) is dict and type(row["index"]) is int and row["index"] == i)
        disposition = row["disposition"]
        _REQUIRE(type(disposition) is dict and disposition.keys() == {"attached_pic"})
        cover = disposition["attached_pic"]
        kind = row["codec_type"]
        _REQUIRE(type(cover) is int and cover in (0, 1) and (kind == "video" or not cover))
        _REQUIRE(kind in ("audio", "video", "subtitle", "data", "attachment"))
        if kind == "audio":
            # Do not discard unexpected audio keys to make the legacy equality test pass.
            info = {k: v for k, v in row.items() if k != "disposition"}
            _REQUIRE(info.keys() <= _COMMON | _CLOCK | _AUDIO)
            audio.append(info)
            images.append({k: v for k, v in row.items() if k not in _CLOCK | _AUDIO})
        else:
            _REQUIRE(row.keys() <= _COMMON | _CLOCK | _IMAGE | {"disposition"})
            images.append({k: v for k, v in row.items() if k not in _CLOCK})
    return _packet(images), _packet(audio)


def split(raw):
    try:
        return _project(raw)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError):
        raise media.IngestError("INVALID", "format") from None


def acquire(run, stream, cancelled):
    media._stop(cancelled)
    pair = run("ffprobe.exe", ARGS.copy(), stream, lambda out: split(out.read(_LIMIT + 1)), cancelled)
    media._stop(cancelled)
    return pair


class _Recorded:
    """Replay only the original profile parser. Never start a second tool here."""

    def __init__(self, data):
        self.data = data

    def run(self, name, args, stream, parse, cancelled):
        _REQUIRE(name == "ffprobe.exe" and args == preview._STREAMS and stream is None)
        return parse(BytesIO(self.data))


def validate(pair, index, key, *, output=False):
    """Validate a captured pair in memory. The measurement driver owns the file locks."""
    try:
        _REQUIRE(type(pair) is tuple and len(pair) == 2
                 and all(type(raw) is bytes and len(raw) <= _LIMIT for raw in pair))
        _REQUIRE(type(key) is str and re.fullmatch("[a-f0-9]{64}", key))
        size = preview._profile(None, index, lambda: False, output=output, tools=_Recorded(pair[0]))
        tracks = sound._info(BytesIO(pair[1]), key)
        return size, tracks[0] if tracks else None
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError):
        raise media.IngestError("INVALID", "format") from None
