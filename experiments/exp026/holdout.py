"""EXP-026 blind controls v1. Synthetic scenes and truth checks only."""
from functools import lru_cache
from typing import NamedTuple

import numpy as np


_H, _W, _P = 180, 320, 32
_WHITE = (238, 232, 217)


class _Spec(NamedTuple):
    scene: str
    numerator: int
    denominator: int
    dx: int = 0
    dy: int = 0
    horizontal: int = 0
    vertical: int = 0


_BASE = tuple(_Spec(scene, n, d, horizontal=h, vertical=v)
              for scene in ("home", "paint", "away")
              for n, d, h, v in ((13, 8, 0, 0), (5, 4, 0, 0), (5, 8, 0, 0), (15, 8, 2, 0)))
_PAIRS = _BASE + (
    _Spec("home", 13, 8, 9, 4),
    _Spec("home", 5, 8, -17, 11),
    _Spec("home", 5, 4, 4, -16, horizontal=2),
    _Spec("home", 3, 4, -23, -7, vertical=1),
)
# A fixed permutation gives stable, opaque case identifiers across runs.
_ORDER = tuple((11*i+7) % 32 for i in range(32))
_CASES = {f"held-{i:02d}": (_PAIRS[j % 16], j >= 16) for i, j in enumerate(_ORDER)}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _arena(scene):
    """Draw the wider arena, including new floor, seating tiers and court projections."""
    y, x = np.mgrid[-_P:_H+_P, -_P:_W+_P]
    away = scene == "away"
    rgb = np.empty((*x.shape, 3), dtype=np.uint8)
    stone = (x//26 + y//21) % 2
    joint = (x % 26 == 0) | (y % 21 == 0)
    rgb[:] = (139, 104, 88) + (stone*19 - joint*26 + (x+2*y) % 5)[..., None]
    wall = y < 38
    rgb[wall] = (54, 76, 82) if away else (84, 65, 103)
    # Staggered banks of seats below a ribbed fascia.
    u = x + (15 if away else 2)
    rgb[wall & (u % 33 < 4)] = (32, 43, 51)
    rgb[wall & (y % 13 == 9)] = (164, 181, 162)
    for tier, height in enumerate((2, 15, 28)):
        seat = (u+6*tier) % (18 if away else 16)
        row = (y >= height) & (y < height+8)
        rgb[row & (seat >= 2) & (seat < 14)] = (180, 124, 61) if away else (74, 153, 170)
        rgb[row & (seat >= 4) & (seat < 12) & (y == height+6)] = (38, 45, 58)
    for col in ((16, 284) if away else (4, 293)):
        rgb[(x >= col) & (x < col+20) & (y >= 58) & (y < 101)] = (33, 54, 75)
        rgb[(x >= col+4) & (x < col+16) & (y >= 65) & (y < 91)] = (188, 164, 96)
    top, length = (52, 106) if away else (46, 117)
    t = y-top
    center = 185-(37*t)//length if away else 143+(28*t)//length
    radius = (52 if away else 58) + (64*t)//length
    side = np.abs(x-center)
    inside = (t >= 0) & (t <= length) & (side <= radius)
    rgb[inside] = (38, 100, 132) if away else (31, 119, 137)
    lines = (side >= radius-1) | (t < 2) | (t >= length-1)
    lines |= (side <= 1) & ((t < 18) | (t > 72))
    if scene == "paint":
        lines |= (abs(side-3*radius//5) <= 1) | (abs(t-12) <= 1) | (abs(t-93) <= 1)
    else:
        lines |= (abs(side-4*radius//5) <= 1) | (abs(t-21) <= 1) | (abs(t-78) <= 1)
    rgb[inside & lines] = _WHITE
    net = (t >= 32) & (t <= 51) & (side < 89)
    rgb[net & ((x % 6 == 0) | (y % 4 == 0))] = (30, 48, 68)
    rgb[(t >= 31) & (t <= 32) & (side < 90)] = (215, 205, 178)
    rgb[(t >= 30) & (t <= 55) & (abs(side-89) <= 1)] = (26, 34, 48)
    rgb.setflags(write=False)
    return rgb


def _center(world):
    return world[_P:_P+_H, _P:_P+_W]


@lru_cache(maxsize=1)
def _worlds():
    sources = {key: _arena(key) for key in ("home", "paint", "away")}
    base, paint, away = (_center(sources[k]) for k in ("home", "paint", "away"))
    rows, cols = np.nonzero(np.any(base != paint, axis=2))
    depth = rows-46
    _require(len(rows) > 500 and np.all((depth >= 0) & (depth <= 117)
             & (abs(cols-143-28*depth//117) <= 58+64*depth//117)), "changed paint outside court")
    _require(tuple(base[67, 126]) == tuple(paint[58, 126]) == _WHITE
             and tuple(base[58, 126]) != _WHITE and tuple(paint[67, 126]) != _WHITE, "paint rows")
    _require(tuple(base[46, 132]) == tuple(away[52, 184]) == _WHITE
             and tuple(away[46, 132]) != _WHITE and tuple(base[52, 184]) != _WHITE
             and tuple(base[163, 289]) == tuple(away[158, 35]) == _WHITE
             and tuple(away[163, 289]) != _WHITE and tuple(base[158, 35]) != _WHITE
             and np.any(base[:38] != away[:38], axis=2).mean() > 0.5, "alternate view")
    return sources


def _render(spec):
    world = _worlds()[spec.scene]
    top, left = _P-spec.dy, _P-spec.dx
    clean = world[top:top+_H, left:left+_W]
    lit = (clean.astype(np.uint16)*spec.numerator + spec.denominator//2)//spec.denominator
    frame = np.minimum(lit, 255).astype(np.uint8)
    for axis, r in enumerate((spec.vertical, spec.horizontal)):
        if r:
            widths = [(0, 0)]*3
            widths[axis] = (r, r)
            extended = np.pad(frame, widths, mode="edge")
            windows = np.lib.stride_tricks.sliding_window_view(extended, 2*r+1, axis=axis)
            frame = ((windows.sum(axis=-1, dtype=np.uint16)+r)//(2*r+1)).astype(np.uint8)
    return frame


def _verify(key, before, after, expected):
    _require(type(key) is str and key in _CASES, "control identifier")
    spec, reverse = _CASES[key]
    for rgb in (before, after):
        _require(type(rgb) is np.ndarray and rgb.shape == (_H, _W, 3) and rgb.dtype == np.uint8
                 and rgb.flags.c_contiguous, "packed RGB24")
    a, b = (after, before) if reverse else (before, after)
    worlds = _worlds()
    source = _center(worlds["home"])
    _require(np.array_equal(a, source), "input image")
    # Reconstruct all coordinates independently of the rectangular renderer.
    y = np.arange(_H)-spec.dy
    x = np.arange(_W)-spec.dx
    _require(x.min() >= -_P and x.max() < _W+_P and y.min() >= -_P and y.max() < _H+_P,
             "camera exceeds overscan")
    clean = worlds[spec.scene][y[:, None]+_P, x+_P]
    if spec.dx or spec.dy:
        rows, cols = y[(y >= 0) & (y < _H)], x[(x >= 0) & (x < _W)]
        overlap = clean[rows[:, None]+spec.dy, cols+spec.dx]
        _require(np.array_equal(overlap, a[rows[:, None], cols])
                 and not np.array_equal(clean, a), "camera displacement")
        truth = "motion"
    elif np.array_equal(a, clean):
        truth = "appearance"
    elif np.array_equal(a[:40], clean[:40]):
        _require(np.array_equal(clean, _center(worlds["paint"])), "interior lines")
        truth = "lines"
    else:
        _require(np.array_equal(clean, _center(worlds["away"])), "different view")
        truth = "cut"
    _require(type(expected) is str and expected == truth, "incorrect class")
    gain = spec.numerator/spec.denominator
    lut = np.array([min(255, int(k*gain+0.5)) for k in range(256)], dtype=np.uint8)
    reference = lut[clean]
    _require(not np.array_equal(reference, clean) and ((gain > 1) == bool((reference == 255).any())),
             "illumination and clipping")
    for axis, radius in enumerate((spec.vertical, spec.horizontal)):
        if radius:
            pos = np.arange(reference.shape[axis])
            accum = np.zeros(reference.shape, dtype=np.int32)
            for k in range(-radius, radius+1):
                accum += np.take(reference, (pos+k).clip(0, len(pos)-1), axis=axis)
            reference = ((accum+radius)//(2*radius+1)).astype(np.uint8)
    _require(np.array_equal(b, reference), "transformed image")


def verify(key, before, after, expected):
    """Raise ValueError on a modified or mislabeled control."""
    _verify(key, before, after, expected)


def cases():
    """Yield independently checked, privately owned packed arrays in fixed order."""
    for key, (spec, reverse) in _CASES.items():
        a = _center(_worlds()["home"]).copy()
        b = _render(spec)
        label = {"home": "appearance", "paint": "lines", "away": "cut"}[spec.scene]
        if spec.dx or spec.dy:
            label = "motion"
        before, after = (b, a) if reverse else (a, b)
        _verify(key, before, after, label)
        yield key, before, after, label
