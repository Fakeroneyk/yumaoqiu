"""Independent checks on synthetic pixels, outside any detector process."""
from functools import lru_cache

import numpy as np

from reference import H, W, COUNT, SIZE, REMUX, CONTROLS, plan, display, colors, require


def _array(frame):
    require(type(frame) is bytes and len(frame) == SIZE, "RGB24 frame")
    return np.frombuffer(frame, dtype=np.uint8).reshape((H, W, 3))


def _luma(frame):
    r, g, b = np.moveaxis(_array(frame).astype(np.int32), -1, 0)
    return ((77*r + 150*g + 29*b + 128) // 256).astype(np.int16)


def shown(name, frame, auto):
    width, height, data = display(frame, plan(name)["rotation"])
    if name in REMUX:
        require(type(auto) is bytes and data == auto and (width, height) == (H, W), "rotation control")
    else:
        require(auto is None and (width, height) == (W, H), "unexpected rotation")
    if name in CONTROLS:
        expected = "GBWR" if name in REMUX else "RGBW"
        require(colors(data, width, height) == expected, "corner control")
        # Interior marker at (239,56) is yellow, independent of the four corners.
        x, y = (56, 80) if name in REMUX else (239, 56)
        pixel = np.frombuffer(data, dtype=np.uint8).reshape((height, width, 3))[y, x]
        require(tuple(pixel > 128) == (True, True, False), "interior marker")
    return data


@lru_cache(maxsize=3)
def _mapping(kind):
    # Reconstruct the inverse map in floating-point homogeneous coordinates.
    matrix = {"zoom": ((4, 0, 0), (0, 4, 0), (0, 0, 5)),
              "roll": ((60, 11, 0), (-11, 60, 0), (0, 0, 61)),
              "second": ((960, 320, 34560), (-120, 900, -9600), (1, 0, 960))}[kind]
    y, x = np.indices((H, W))
    grid = np.stack((x-160, y-90, np.ones_like(x))).reshape(3, -1)
    a, b, w = (np.array(matrix) @ grid).reshape(3, H, W)
    u = 160 + np.floor(a/w + 0.5).astype(int)
    v = 90 + np.floor(b/w + 0.5).astype(int)
    valid = (0 <= u) & (u < W) & (0 <= v) & (v < H)
    require(valid.sum() > W*H//2, "insufficient reference area")
    return valid, v[valid], u[valid]


def _local_geometry(source, i, a, b):
    if source == "occlusion":
        expected = a.copy()
        expected[54:107, 84:236] = (100, 113, 125)
        expected[107:156, 84:113] = (51, 59, 67)
        expected[107:156, 207:236] = (51, 59, 67)
        require(np.array_equal(b, expected), "barrier or gap")
    elif source == "side":
        x, y = 294 + (3*i) % 14, 115 + i
        shirt = np.all(b == (161, 54, 71), axis=2)
        rows, cols = np.where(shirt)
        require(165 <= len(rows) <= 195 and (rows.min(), rows.max()) == (y-26, y-12)
                and (cols.min(), cols.max()) == (x-6, x+6)
                and np.all(shirt[y-26:y-11, x-5:x+6]), "side player position")
        changed = np.any(b != a, axis=2)
        changed[y-36:y+2, x-12:x+13] = False
        require(not changed.any(), "side motion outside player")
    else:
        # Old and new markings at three depths, away from players and posts.
        white = (238, 240, 211)
        for old, new, left, right in ((47, 52, 135, 152), (106, 97, 81, 88), (150, 140, 128, 153)):
            require(np.all(a[old, left:right] == white) and np.all(b[new, left:right] == white)
                    and not np.any(np.all(a[new, left:right] == white, axis=1))
                    and not np.any(np.all(b[old, left:right] == white, axis=1)), "interior lines")


def _truth(source, i, raw, base):
    a, b = _array(base), _array(raw)
    if source == "pan":
        dx = min(22, max(0, 2*i - 10))
        require(np.array_equal(b[:, dx:], a[:, :W-dx]), "pan reference")
        return
    if ((source in ("cut", "zoom", "roll") and i >= 12)
            or (source == "flash" and i == 7) or (source == "fade" and i >= 6)):
        kind = source if source in ("zoom", "roll") else "second"
        valid, v, u = _mapping(kind)
        other = a[v, u]
        if source == "fade":
            k = min(i - 5, 11)
            other = ((a[valid].astype(int)*(11-k) + other.astype(int)*k + 5) // 11)
        require(np.array_equal(b[valid], other), "shot reference")
        return
    if source == "light" and i >= 12:
        require(np.array_equal(b, np.minimum(255, (3*a.astype(int)+1)//2)), "exposure")
        return
    regions = {"lines": (12, 24, 44, 277, 43, 161), "side": (0, 24, 282, 320, 64, 156),
               "occlusion": (8, 16, 84, 236, 54, 156)}
    if source in regions:
        start, stop, x0, x1, y0, y1 = regions[source]
        if start <= i < stop:
            changed = np.any(a != b, axis=2)
            require(changed.sum() > 100, "missing local change")
            changed[y0:y1, x0:x1] = False
            require(not changed.any(), "outside local change")
            _local_geometry(source, i, a, b)
            return
    require(raw == base, "unexplained raw change")


def _pan(frame, base):
    # The upper wall spans the image above all moving foreground.
    costs = [int(np.abs(frame[:35, 24:] - base[:35, 24-d:W-d]).sum()) for d in range(25)]
    winner = min(costs)
    require(costs.count(winner) == 1, "ambiguous wall displacement")
    return costs.index(winner)


def verify(name, raw, decoded, play):
    """Check every cue after compression, even if the wrong clip was rehashed."""
    p = plan(name)
    source = p["source"]
    require(all(len(seq) == COUNT for seq in (raw, decoded, play)), "sequence length")
    originals = np.stack([_luma(f) for f in raw])
    repeated = source in ("repeat", "marks")
    unique = 1 if repeated else COUNT
    require(len(set(raw)) == len(set(decoded)) == unique, "repeated frame")
    results = []
    for i, frame in enumerate(decoded):
        original, actual = originals[i], _luma(frame)
        # Match against ALL raw ordinals, not just the frame reported by the reader.
        costs = np.abs(originals - actual).sum(axis=(1, 2))
        nearest = int(costs.argmin())
        require(repeated or (nearest == i and (costs == costs[i]).sum() == 1), "wrong raw ordinal")
        error = int(costs[i]) * 1000 // (W * H)
        require(error < (18000 if name == "noise" else 4000), "compression error")
        # A good global average can hide a missing court line or a support.
        # Retain the largest 8 by 4 luma tile error, including the last row.
        peak = int(np.abs(original - actual).reshape(H//4, 4, W//8, 8).sum(axis=(1, 3)).max())
        if name != "noise":
            require(peak < 12 * 32, "local compression loss")
        result = dict(mae_milli=error, nearest=nearest, peak_tile_sum=peak)
        if source != "marks":
            base = play[0 if source == "repeat" else i]
            _truth(source, i, raw[i], base)
            known = _luma(base)
            if raw[i] != base:
                # The changed pixels must still favor the intended view over the
                # corresponding unmodified scene at this exact player position.
                region = np.abs(original - known) >= 8
                require(region.sum() >= 50, "insufficient contrast")
                own = np.abs(actual[region] - original[region]).sum()
                alternative = np.abs(actual[region] - known[region]).sum()
                require(own < alternative, "lost change")
                result.update(changed=int(region.sum()), advantage=int(alternative - own))
            if source == "pan":
                result["dx"] = _pan(actual, known)
                require(result["dx"] == p["dx"][i], "compressed pan")
        results.append(result)
    return results
