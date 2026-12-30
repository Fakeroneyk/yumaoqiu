"""Synthetic encoded pairs for the camera image tests, generated in a fresh pinned batch."""
from fractions import Fraction
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

from host import ROOT, files, require
import rl_inspection
import rl_media
from rl_timeline import reader


def _running():
    return False


def _encode(run, kind, width, height, pixels):
    rgb = kind == "rgb"
    base = kind + ".mp4"
    with rl_media._tool("ffmpeg.exe", _running) as tool:
        def video(*args, data=b""):
            result = subprocess.run(
                [tool, "-nostdin", "-v", "error", "-n", *args], input=data, capture_output=True,
                cwd=run, env={"SystemRoot": os.environ["SystemRoot"]}, timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW)
            require(result.returncode == 0 and not result.stderr and not result.stdout, "encode synthetic")

        video("-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{width}x{height}",
              "-framerate", "2", "-i", "pipe:0", "-frames:v", "2", "-c:v", "libx264rgb" if rgb else "libx264",
              "-preset", "ultrafast", "-crf", "0", "-pix_fmt", "rgb24" if rgb else "yuv420p",
              "-g", "1", "-threads:v", "1", "-video_track_timescale", "1000", base, data=pixels)
        for angle in (0, 90, 180, 270):
            video("-display_rotation:v:0", str(angle), "-i", base, "-map", "0:v:0", "-c", "copy",
                  "-video_track_timescale", "1000", f"{kind}_{angle}.mp4")


def _frames(run, kind, width, height):
    pixels = b"".join(bytes((3*x+7, 7*y+3, (13*x+29*y+89*t+37) % 256))
                      for t in range(2) for y in range(height) for x in range(width))
    _encode(run, kind, width, height, pixels)
    size = width * height * 3
    reference = pixels if kind == "rgb" else None
    for angle in (0, 90, 180, 270):
        name = f"{kind}_{angle}"
        with files._file(run / (name + ".mp4")) as source:
            fingerprint = sha256(source.read()).hexdigest()
            line, rotation = rl_inspection.describe(source, fingerprint, _running, lambda *_: None, camera=True)
            require(rotation == angle and len(line) == 2, "registered display transform")
            # Independent reference. FFmpeg applies the display matrix during decode.
            args = [*rl_media._INPUT, "-map", "0:v:0", "-an", "-fps_mode", "passthrough",
                    "-pix_fmt", "rgb24", "-threads:v", "1", "-f", "rawvideo", "pipe:1"]
            display = rl_media._run("ffmpeg.exe", args, source, lambda out: out.read(2*size+1), _running)
            require(len(display) == 2*size and display[:size] != display[size:], "distinct displayed pair")
            if angle == 0:
                if reference is None:
                    reference = display  # Use decoded colors after chroma subsampling.
                require(display == reference, "unrotated reference")
            with reader.open_video(source, fingerprint, _running) as live:
                for ordinal in range(2):
                    key = line.key_at(ordinal)
                    require(key.fingerprint == fingerprint and key.stream == 0 and key.pts == ordinal*500
                            and key.time_base == Fraction(1, 1000), "source frame key")
                    picture = live.read(key)
                    require(picture.key == key and (picture.width, picture.height) == (width, height),
                            "original frame geometry")
                    span = slice(ordinal*size, (ordinal+1)*size)
                    raw, expected = picture.rgb24, display[span]
                    require(raw == reference[span], "reader must not rotate")
                    token = f"{name}_{ordinal}"
                    for suffix, data in ((".rgb", raw), (".expected", expected)):
                        with (run / (token + suffix)).open("xb") as output:
                            output.write(data)
                    yield dict(id=token, width=width, height=height, rotation=rotation, ordinal=ordinal,
                               sha256=sha256(raw).hexdigest(), expected_sha256=sha256(expected).hexdigest(),
                               key=dict(fingerprint=key.fingerprint, stream=key.stream, pts=key.pts,
                                        numerator=key.time_base.numerator, denominator=key.time_base.denominator))


def create(run: Path) -> list[dict]:
    """Caller owns host.fresh() pins until all consumers finish reading the files."""
    require(run.parent.parent == ROOT / ".local" and run == run.resolve(strict=True), "local test batch")
    with patch.object(rl_media, "_BIN", ROOT / "out/app/ddadca0cf491/core/media"):
        return [*_frames(run, "rgb", 65, 35), *_frames(run, "yuv", 64, 36)]
