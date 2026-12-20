"""EXP-026. Synthetic RGB controls and independent transform checks. No detector."""
import numpy as np


_H, _W, _PAD = 180, 320, 24
_EFFECTS = ("exposure", "horizontal", "vertical", "saturation", "local", "combo")
_STEMS = (*_EFFECTS, "move", *("move_"+effect for effect in _EFFECTS),
          "view", "view_light", "lines", "occlusion", "textureless")
_PAINT = (233, 238, 214)
_SHIRT = (210, 68, 41)


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _hall(other=False, lines=False, local=False):
    """Two trapezoidal projections on separately furnished courts with overscan."""
    y, x = np.mgrid[-_PAD:_H+_PAD, -_PAD:_W+_PAD]
    rgb = np.empty((*x.shape, 3), dtype=np.uint8)
    # Offset wood seams and wall panels continue beyond all four image edges.
    row = (y-36)//11
    board = (x + 29*row + 8*other)//67
    shade = ((11*board + 7*row) % 25 + (3*x+y) % 6
             - 31*((x+29*row+8*other) % 67 == 0) - 19*((y-36) % 11 == 0))
    rgb[:] = shade[:, :, None] + (171, 122, 68)
    rgb[y < 36] = (73, 89, 110) if not other else (95, 78, 69)
    window = (x + (33 if other else 6)) % (63 if other else 54)
    rgb[(y < 36) & (window < 3)] = (37, 51, 59)
    rgb[(y >= 3) & (y < 31) & (window >= 9) & (window <= 44)] = (40, 52, 66)
    glass = (y >= 6) & (y < 28) & (abs(y-15) > 1) & (abs(window-26) > 1)
    rgb[glass & (window >= 12) & (window <= 41)] = (195, 216, 221)
    seats = (x < 32) | (x >= 282)
    rgb[seats & ((y+13*other) % 39 < 11) & (y > 44)] = (51, 69, 93)
    top, bottom = (49, 155) if other else (42, 159)
    depth = y-top
    center = 139 + (38*depth)//106 if other else 160
    radius = 58 + (54*depth)//106 if other else 52 + depth//2
    lateral = abs(x-center)
    court = (y >= top) & (y <= bottom) & (lateral <= radius)
    rgb[court] = (32, 132, 102)
    paint = (lateral >= radius-1) | (depth < 2) | (y >= bottom-1)
    paint |= (lateral <= 1) & ((depth <= 25) | (depth >= 60))
    paint |= abs(lateral - (radius * (2 if lines else 3))//4) <= 1
    for height in ((17, 82) if lines else (24, 94)):
        paint |= (depth == height) | (depth == height+1)
    rgb[court & paint] = _PAINT
    net = (depth >= 30) & (depth < 48) & (lateral < 81)
    rgb[net & ((x % 5 == 0) | (depth % 5 == 0))] = (33, 61, 68)
    rgb[(depth >= 29) & (depth < 31) & (lateral <= 81)] = _PAINT
    rgb[(depth >= 28) & (depth <= 49) & (abs(lateral-81) <= 1)] = (27, 44, 57)
    px, py = (141, 124) if local else (115, 127)
    if other:
        px, py = 174, 131
    rgb[((x-px)**2 + (y-py+30)**2) <= 20] = (218, 158, 123)
    rgb[(abs(x-px) <= 7) & (y >= py-25) & (y < py-11)] = _SHIRT
    rgb[(abs(abs(x-px)-4) <= 2) & (y >= py-11) & (y < py)] = (36, 48, 53)
    return rgb


def _crop(world):
    return world[_PAD:_PAD+_H, _PAD:_PAD+_W]


def _worlds():
    worlds = dict(base=_hall(), local=_hall(local=True), view=_hall(other=True), lines=_hall(lines=True))
    a, local, view, lines = map(_crop, worlds.values())
    # Confirm the localized edits and distinct view on the actual source pixels.
    changed = np.any(local != a, axis=2)
    _check(changed.any() and changed[90:127, 108:149].sum() == changed.sum()
           and tuple(a[108, 115]) == tuple(local[105, 141]) == _SHIRT
           and tuple(a[105, 141]) != _SHIRT and tuple(local[108, 115]) != _SHIRT, "local action")
    rows, cols = np.nonzero(np.any(lines != a, axis=2))
    _check(len(rows) > 500 and np.all((42 <= rows) & (rows <= 159)
                                      & (abs(cols-160) <= 52+(rows-42)//2))
           and tuple(lines[59, 143]) == tuple(a[66, 143]) == _PAINT
           and tuple(lines[66, 143]) != _PAINT and tuple(a[59, 143]) != _PAINT, "court paint")
    _check(tuple(a[42, 130]) == tuple(view[49, 130]) == _PAINT
           and tuple(view[42, 130]) != _PAINT and tuple(a[49, 130]) != _PAINT
           and tuple(a[159, 264]) == tuple(view[155, 282]) == _PAINT
           and tuple(a[155, 282]) != _PAINT and tuple(view[159, 264]) != _PAINT
           and np.any(a[:35] != view[:35], axis=2).mean() > 0.5, "alternate court")
    return worlds


def _blur(rgb, axis, width):
    """Edge-replicated box, rounded to nearest integer."""
    radius = width//2
    dims = [(0, 0)]*3
    dims[axis] = (radius+1, radius)
    extended = np.pad(rgb, dims, mode="edge")
    sums = np.cumsum(extended, axis=axis, dtype=np.int32).swapaxes(0, axis)
    return ((sums[width:]-sums[:-width]+radius)//width).swapaxes(0, axis).astype(np.uint8)


def _native(worlds, stem):
    if stem == "textureless":
        return (np.full((_H, _W, 3), 72, dtype=np.uint8),
                np.full((_H, _W, 3), 144, dtype=np.uint8), "textureless")
    original = _crop(worlds["base"])
    moving = stem == "move" or stem.startswith("move_")
    effect = stem.removeprefix("move_")
    source = "view" if effect in ("view", "view_light") else effect
    world = worlds.get(source, worlds["base"])
    if moving:
        # The crop stays inside the overscan. No wrapped pixel is visible.
        world = np.roll(world, (-7, 19), axis=(0, 1))
    target = _crop(world)
    if effect in ("combo", "view_light", "exposure", "saturation"):
        n, d = {"exposure": (3, 4), "saturation": (7, 4)}.get(effect, (3, 2))
        target = np.minimum(255, (target.astype(np.uint16)*n + d//2)//d).astype(np.uint8)
    if effect in ("horizontal", "vertical", "combo"):
        axis, width = {"horizontal": (1, 11), "vertical": (0, 7), "combo": (1, 9)}[effect]
        target = _blur(target, axis, width)
    if effect == "occlusion":
        target = target.copy()
        target[28:132, 42:218] = (48, 54, 60)
    truth = "motion" if moving else "appearance"
    if effect in ("lines", "occlusion"):
        truth = effect
    elif source == "view":
        truth = "cut"
    return original, target, truth


def _reference(worlds, stem):
    """Reconstruct from source coordinates, direct windows and a separate light LUT."""
    if stem == "textureless":
        return np.full((_H, _W, 3), 144, dtype=np.uint8), "textureless"
    offset = stem.startswith("move")
    source = "base"
    if stem in ("local", "move_local", "lines"):
        source = "lines" if stem == "lines" else "local"
    elif stem.startswith("view"):
        source = "view"
    top, left = (_PAD+7, _PAD-19) if offset else (_PAD, _PAD)
    frame = worlds[source][top:top+_H, left:left+_W]
    if offset:
        _check(np.array_equal(frame[:-7, 19:], _crop(worlds[source])[7:, :-19]), "translation")
    if stem == "occlusion":
        frame = frame.copy()
        frame[28:132, 42:218] = [48, 54, 60]
    effect = stem.split("move_")[-1]
    gain = {"exposure": 0.75, "saturation": 1.75, "combo": 1.5, "view_light": 1.5}.get(effect)
    if gain:
        lut = np.floor(np.arange(256)*gain + 0.5).clip(0, 255).astype(np.uint8)
        frame = lut[frame]
    if effect in ("horizontal", "vertical", "combo"):
        r = {"horizontal": 5, "vertical": 3, "combo": 4}[effect]
        axis = 0 if effect == "vertical" else 1
        pixels = np.pad(frame, ((r, r), (0, 0), (0, 0)) if axis == 0 else
                        ((0, 0), (r, r), (0, 0)), mode="edge")
        windows = np.lib.stride_tricks.sliding_window_view(pixels, 2*r+1, axis=axis)
        frame = ((windows.sum(axis=-1, dtype=np.uint16)+r)//(2*r+1)).astype(np.uint8)
    truth = {"view": "cut", "view_light": "cut", "lines": "lines", "occlusion": "occlusion"}
    return frame, truth.get(stem, "motion" if offset else "appearance")


def _verify(worlds, key, before, after, expected):
    _check(type(key) is str and len(key.split("-")) == 3, "case key")
    stem, direction, order = key.split("-")
    _check(stem in _STEMS and direction in ("native", "rot90") and order in ("forward", "reverse"),
           "case identity")
    shape = (_H, _W, 3) if direction == "native" else (_W, _H, 3)
    for frame in (before, after):
        _check(type(frame) is np.ndarray and frame.dtype == np.uint8 and frame.shape == shape
               and frame.flags.c_contiguous, "packed RGB24")
    a, b = (before, after) if order == "forward" else (after, before)
    if direction == "rot90":
        a, b = np.rot90(a), np.rot90(b)
    target, label = _reference(worlds, stem)
    _check(type(expected) is str and expected == label, "truth label")
    _check(np.all(a == 72) if stem == "textureless" else np.array_equal(a, _crop(worlds["base"])),
           "source pixels")
    _check(np.array_equal(b, target) and not np.array_equal(a, b), "transformed pixels")


def verify(key, before, after, expected):
    """Recheck a single externally supplied control. Raise ValueError on disagreement."""
    _verify(_worlds(), key, before, after, expected)


def cases():
    """Fresh packed arrays for each order and orientation, validated before handoff."""
    worlds = _worlds()
    for stem in _STEMS:
        a, b, expected = _native(worlds, stem)
        for direction in ("native", "rot90"):
            x, y = (a, b) if direction == "native" else (a[::-1].transpose(1, 0, 2),
                                                         b[::-1].transpose(1, 0, 2))
            for order, first, second in (("forward", x, y), ("reverse", y, x)):
                key = f"{stem}-{direction}-{order}"
                before, after = first.copy(), second.copy()
                _verify(worlds, key, before, after, expected)
                yield key, before, after, expected
