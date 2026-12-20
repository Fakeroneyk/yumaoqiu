"""Read exactly one tee framehash and RGB payload at a time from the pinned tool."""
import hashlib
import re
from time import perf_counter_ns
import weakref

import numpy as np

from deadline import Deadline, read_rgb


W, H = 320, 180
BYTES = W*H*3
HEADER = (b"#format: frame checksums\n", b"#version: 2\n", b"#hash: SHA256\n",
          b"#software: Lavf62.13.102\n", b"#tb 0: 1/60000\n", b"#media_type 0: video\n",
          b"#codec_id 0: rawvideo\n", b"#dimensions 0: 320x180\n", b"#sar 0: 0/1\n",
          b"#stream#, dts,        pts, duration,     size, hash\n")
ROW = re.compile(rb"0, +(-?\d+), +(-?\d+), +(\d+), +172800, ([a-f0-9]{64})\n")
TEE = "[f=framehash:hash=sha256:flush_packets=1]pipe:2|[f=rawvideo:flush_packets=1]pipe:1"


def arguments(source):
    # All input streams have been checked to contain exactly one video at #0.
    return ["-v", "error", "-max_alloc", "268435456", "-xerror", "-nostdin", "-nostats",
            "-copyts", "-noautorotate", *source, "-map", "0:0", "-fps_mode", "passthrough",
            "-c:v", "rawvideo", "-enc_time_base:v", "1/60000", "-threads:v", "1",
            "-pix_fmt", "rgb24", "-f", "tee", TEE]


class Peak:
    """Weak references to the explicit parent-side RGB views. No frame queue."""
    def __init__(self):
        self.refs = []
        self.frames = self.read_ns = self.transform_ns = self.verify_ns = 0

    def retained(self):
        self.refs = [ref for ref in self.refs if ref() is not None]
        return len(self.refs)

    def add(self, view):
        self.refs.append(weakref.ref(view))
        self.frames = max(self.frames, self.retained())


def header(side):
    for line in HEADER:
        if side.readline(160) != line:
            raise ValueError("unexpected framehash header")


def read_frame(pipe, side, pts, duration, angle, deadline, peak):
    if (type(pts) is not int or type(duration) is not int or duration <= 0
            or type(angle) is not str or angle not in ("0", "90") or peak.retained()):
        raise ValueError("frame input or outstanding frame")
    start = perf_counter_ns()
    line = side.readline(160)
    parsed = ROW.fullmatch(line)
    if parsed is None or tuple(map(int, parsed.groups()[:3])) != (pts, pts, duration):
        raise ValueError("source tick or packet layout")
    raw = read_rgb(pipe, BYTES, deadline)
    peak.add(raw)
    now = perf_counter_ns()
    peak.read_ns += now-start
    sha = hashlib.sha256(raw).hexdigest()
    if sha.encode("ascii") != parsed[4]:
        raise ValueError("tee hash")
    converted = perf_counter_ns()
    shown, visible = raw, sha
    if angle == "90":
        image = np.frombuffer(raw, np.uint8).reshape(H, W, 3)
        shown = memoryview(np.rot90(image).tobytes())
        peak.add(shown)
    end = perf_counter_ns()
    peak.transform_ns += end-converted
    if shown is not raw:
        visible = hashlib.sha256(shown).hexdigest()
    peak.verify_ns += converted-now + (perf_counter_ns()-end)
    return shown, [pts, duration, sha, visible]


def finish(pipe, side):
    if side.read(1) or pipe.read(1):
        raise ValueError("extra metadata or picture")
