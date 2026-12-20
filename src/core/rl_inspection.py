"""Session-only video details from a borrowed, pinned source. No file paths on the wire."""
from io import FileIO
from pathlib import Path
import re
import sys

import rl_ingest as ingest
import rl_media as media
from rl_media import IngestError

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "components"))
from rl_timeline import reader


# Keep the timeline reader's stream selection, decode limits and inherited fd.
# Include both track transforms and any additional per-frame display matrices.
_PROBE = [arg + ":stream_tags=rotate:stream_side_data=side_data_type,displaymatrix,rotation"
          if arg.startswith("stream=") else arg for arg in reader._PROBE]
_SCAN = [arg + "displaymatrix" if arg.endswith(":frame_side_data=") else arg
         for arg in reader._SCAN]
_MATRIX = b"|side_datum/3x3_displaymatrix:displaymatrix="


def _transform(meta):
    """Accept only exact quarter turns. Even a mirror may report rotation -180."""
    tags = meta.get("tags", {})
    sides = meta.get("side_data_list", [])
    if not isinstance(tags, dict) or "rotate" in tags or not isinstance(sides, list):
        return "unknown", b""
    matrices = []
    for item in sides:
        if not isinstance(item, dict) or type(item.get("side_data_type")) is not str:
            return "unknown", b""
        if item.get("side_data_type") == "Display Matrix":
            matrices.append(item)
        elif "displaymatrix" in item or "rotation" in item:
            return "unknown", b""
    if not matrices:
        return "0", b""
    if len(matrices) != 1:
        return "unknown", b""
    degrees = matrices[0].get("rotation")
    if type(degrees) is not int or not -180 <= degrees <= 180 or degrees % 90:
        return "unknown", b""
    # FFprobe's fixed-width 16.16 linear and 2.30 perspective coefficients.
    # Reject scaling, shearing and unhandled translations, even if rounded to 0°.
    angle = degrees % 360
    a, b = {0: (65536, 0), 90: (0, -65536), 180: (-65536, 0), 270: (0, 65536)}[angle]
    rows = ((a, b, 0), (-b, a, 0), (0, 0, 1 << 30))
    matrix = "\n" + "".join(f"{i:08d}: {x:12d}{y:12d}{z:12d}\n"
                            for i, (x, y, z) in enumerate(rows))
    if matrices[0].get("displaymatrix") != matrix:
        return "unknown", b""
    return str(angle), matrix.replace("\n", r"\n").encode("ascii")


class _Frames:
    """Compare frame side data, passing only the original fields to reader._rows."""

    def __init__(self, output, meta):
        self.output = output
        self.rotation, self.matrix = _transform(meta)

    def readline(self, limit):
        line = self.output.readline(1024)
        if not line:
            return line
        media._require(line.endswith(b"\n"))
        row, separator, value = line.partition(_MATRIX)
        if separator:
            if not self.matrix or value.removesuffix(b"\n").removesuffix(b"\r") != self.matrix:
                self.rotation = "unknown"
            row += b"\n"
        elif self.matrix:
            self.rotation = "unknown"
        media._require(len(row) < limit)
        return row


def _details(output, meta, fingerprint, *, camera=False):
    frames = _Frames(output, meta)
    timeline = reader._timeline(frames, meta, fingerprint)
    millis = int(timeline.duration * 1000)  # Exact positive Fraction, truncated only for display.
    media._require(0 <= millis <= ingest._SAFE)
    if camera:
        if frames.rotation not in ("0", "90", "180", "270"):
            raise IngestError("DENIED", "denied")
        return timeline, int(frames.rotation)
    return dict(codec=meta["codec_name"], width=meta["width"], height=meta["height"],
                rotation=frames.rotation, frames=len(timeline), stream=timeline.stream,
                durationMs=millis)


def describe(source, fingerprint, cancelled, progress, *, camera=False):
    """The owner keeps the read lock and directories pinned through its revision recheck."""
    if not callable(cancelled) or not callable(progress):
        raise IngestError("DENIED", "denied")
    with ingest._translate():
        media._stop(cancelled)
        if (type(source) is not FileIO or source.closed or source.writable()
                or not source.readable() or not source.seekable() or type(fingerprint) is not str
                or not re.fullmatch("[0-9a-f]{64}", fingerprint)):
            raise IngestError("DENIED", "denied")
        identity = reader._identity(source)
        media._require(0 < identity[-1] <= ingest._SAFE)
        if ingest._digest(source, identity[-1], cancelled, progress, "hash") != fingerprint:
            raise IngestError("CONFLICT", "changed")
        progress("probe", 0, 0)
        media._stop(cancelled)
        if source.closed or reader._identity(source) != identity:
            raise IngestError("CONFLICT", "changed")
        try:
            meta = media._run("ffprobe.exe", _PROBE, source, media._probe, cancelled)
            result = media._run("ffprobe.exe", _SCAN, source,
                                lambda out: _details(out, meta, fingerprint, camera=camera), cancelled)
        except (ValueError, TypeError, KeyError, OverflowError):
            raise IngestError("INVALID", "format") from None
        except RuntimeError:
            raise IngestError("UNAVAILABLE", "tool") from None
        media._stop(cancelled)
        if source.closed or reader._identity(source) != identity:
            raise IngestError("CONFLICT", "changed")
        return result
