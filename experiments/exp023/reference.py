"""EXP-023A lab labels. Never an input to the camera detector."""
from fractions import Fraction
import hashlib

import numpy as np

from rl_timeline.index import Timeline, FrameKey
from rl_timeline.reader import Picture

W, H, COUNT = 320, 180, 24
SIZE = W * H * 3
CASES = ("play", "occlusion", "light", "cut", "flash", "pan", "lines",
         "zoom", "roll", "fade", "repeat", "side", "noise", "vfr", "rot90")
CONTROLS = ("marks", "marks90")
REMUX = {"rot90": "flash", "marks90": "marks"}


def require(value, label):
    if not value:
        raise ValueError(label)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def plan(name):
    require(type(name) is str and name in CASES + CONTROLS, "unknown case")
    source = {"rot90": "flash", "marks90": "marks", "noise": "play", "vfr": "flash"}.get(name, name)
    pts = [5000 * i + (9000 + (i % 2) * 1000 if name == "vfr" else 0) for i in range(COUNT)]
    return dict(source=source, rotation="90" if name in REMUX else "0",
                pts=pts, stop=pts[-1] + 5000, qp=39 if name == "noise" else 10,
                cuts=[7, 8] if source == "flash" else [12] if source == "cut" else [],
                pan=[[6, 16]] if source == "pan" else [],
                dx=[2 * min(11, max(0, i - 5)) for i in range(COUNT)] if source == "pan" else [],
                lines=[12] if source == "lines" else [], zoom=[12] if source == "zoom" else [],
                roll=[12] if source == "roll" else [], fade=[[6, 16]] if source == "fade" else [],
                occlusion=[[8, 16]] if source == "occlusion" else [])


def markers():
    frame = np.zeros((H, W, 3), dtype=np.uint8)
    for row, col, color in ((0, 0, (255, 0, 0)), (0, W - 32, (0, 255, 0)),
                            (H - 32, W - 32, (0, 0, 255)), (H - 32, 0, (255, 255, 255))):
        frame[row:row+32, col:col+32] = color
    frame[47:67, 230:250] = (255, 255, 0)
    return frame.tobytes()


def colors(raw, width, height):
    data = np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3))
    table = {(1, 0, 0): "R", (0, 1, 0): "G", (0, 0, 1): "B", (1, 1, 1): "W"}
    return "".join(table.get(tuple(data[y, x] > 128), "?")
                   for x, y in ((16, 16), (width - 16, 16),
                                (width - 16, height - 16), (16, height - 16)))


def display(raw, rotation):
    require(type(raw) is bytes and len(raw) == SIZE, "pixel buffer")
    require(type(rotation) is str and rotation in ("0", "90", "180", "270"), "orientation")
    frame = np.frombuffer(raw, dtype=np.uint8).reshape((H, W, 3))
    result = np.rot90(frame, int(rotation) // 90)
    return result.shape[1], result.shape[0], result.tobytes()


def check_axis(name, fingerprint, index):
    p = plan(name)
    require(type(index) is Timeline and type(fingerprint) is str and index.fingerprint == fingerprint
            and type(index.stream) is int and index.stream == 0
            and index.time_base == Fraction(1, 60000) and len(index) == COUNT
            and [index.key_at(i).pts for i in range(COUNT)] == p["pts"]
            and index.duration == Fraction(p["stop"] - p["pts"][0], 60000), "source frame table")
    for i in range(COUNT):
        key = index.key_at(i)
        require(index.seek(index.elapsed(key)) == (key, key), "not independently seekable")


def check_picture(frame, key, sequential):
    require(type(frame) is Picture and type(key) is FrameKey and type(frame.key) is FrameKey
            and frame.key == key and type(frame.width) is int and type(frame.height) is int
            and (frame.width, frame.height) == (W, H) and type(frame.rgb24) is bytes
            and type(sequential) is bytes and len(sequential) == SIZE and frame.rgb24 == sequential, "frame mismatch")
