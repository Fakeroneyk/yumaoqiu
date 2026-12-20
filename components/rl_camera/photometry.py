"""Geometry vs photometry in a proposed cut. No timing, names or truth."""
from types import MappingProxyType

import numpy as np

from . import similarity as base


CONFIG = MappingProxyType(dict(version="rgb-photometric-3", first_pass=base.CONFIG,
              fine=2, coarse=6, lag=3, min_fine=470, min_coarse=670,
              min_inliers=10, min_share=400, min_support=480, min_tiles=5,
              max_motion=1550, max_residual=15000, min_texture=5, exposure_clip=32,
              max_linear=12, max_reverse=1600, min_distance=2000, min_improvement=200,
              min_bright_gain=1150, min_agreement=800, min_clipped=20))


def geometry(x, y):
    """Distributed stationary matches AND a near-identity fit over the field."""
    p, q = base._tracks(x, y, base._corners(x))
    a, b, count, spread = base._fit(p, q, x.shape)
    # Evaluate an upper bound on predicted displacement at the farthest corner
    # in the reduced image. This also covers rotation around the image centre.
    h, w = x.shape
    excursion = abs(b) + abs(a-1) * np.hypot(w-1, h-1) / 2
    tol = base.CONFIG["consensus_px"]
    static = p[(np.abs(p-q) < tol) & (np.abs(a*p+b-q) < tol)]
    row = np.floor((static.imag + h/2) * 3 / h).astype(int)
    col = np.floor((static.real + w/2) * 3 / w).astype(int)
    return dict(inliers=len(static), fitted=count, matches=len(p),
                share=base._per_mille(len(static)/max(1, len(p))),
                support=base._per_mille(spread), tiles=len(set(zip(row, col))),
                motion=base._per_mille(excursion), linear=base._per_mille(abs(a-1)),
                dx=base._per_mille(b.real), dy=base._per_mille(b.imag))


def structure(x, y):
    """Correlation of signed horizontal and vertical differences at fixed lag."""
    d = CONFIG["lag"]

    def edges(a):
        return np.concatenate(((a[:, d:]-a[:, :-d]).ravel(), (a[d:]-a[:-d]).ravel()))

    u, v = edges(x), edges(y)
    scale = np.sqrt((u*u).sum(dtype=float) * (v*v).sum(dtype=float))
    return base._per_mille((u*v).sum(dtype=float) / max(1, scale))


def exposure(x, y):
    """Fit coarse brightness in one direction. Limit the effect of occluders."""
    dx = x - x.mean(dtype=float)
    gain = np.clip((dx * (y - y.mean(dtype=float))).sum() / max(1, (dx*dx).sum()), .4, 2.5)
    bias = y.mean(dtype=float) - gain * x.mean(dtype=float)
    err = np.abs(np.clip(x*gain+bias, 0, 255) - y)
    return dict(slope=base._per_mille(gain), offset=base._per_mille(bias),
                texture=base._per_mille(x.std(dtype=float)),
                residual=base._per_mille(np.minimum(err, CONFIG["exposure_clip"]).mean()))


def evidence(left, right):
    a, b = [base._luma(base._reduce(im)) for im in (left, right)]
    x, y = [base._box(luma, CONFIG["coarse"]) for luma in (a, b)]
    result = dict(fine_corr=structure(base._box(a, CONFIG["fine"]), base._box(b, CONFIG["fine"])),
                  coarse_corr=structure(x, y))
    for name, stats in (("forward", geometry(a, b) | exposure(x, y)),
                        ("backward", geometry(b, a) | exposure(y, x))):
        result.update({name+"_"+k: v for k, v in stats.items()})
    u = complex(result["forward_dx"], result["forward_dy"])
    v = complex(result["backward_dx"], result["backward_dy"])
    shift = (u-v)/2000
    result.update(reverse_error=int(round(abs(u+v))), distance=base._per_mille(abs(shift)),
                  aligned_fine=0, aligned_coarse=0)
    # A wildly implausible fit must not create an empty intersection.
    if 0 < abs(shift) < min(a.shape)/3:
        xa, ya = displaced(a, b, round(shift.real), round(shift.imag))
        for scale in ("fine", "coarse"):
            r = CONFIG[scale]
            result["aligned_"+scale] = structure(base._box(xa, r), base._box(ya, r))
    return result


def conflict(f):
    for direction in ("forward_", "backward_"):
        for field in ("inliers", "share", "support", "tiles"):
            if f[direction+field] < CONFIG["min_"+field]:
                return False
        if (f[direction+"motion"] > CONFIG["max_motion"]
                or f[direction+"residual"] > CONFIG["max_residual"]
                or f[direction+"texture"] < CONFIG["min_texture"]*1000):
            return False
    return f["fine_corr"] >= CONFIG["min_fine"] and f["coarse_corr"] >= CONFIG["min_coarse"]


def displaced(x, y, dx, dy):
    h, w = x.shape

    def overlap(start, end):
        return slice(max(0, -start), min(end, end-start))

    return (x[overlap(dy, h), overlap(dx, w)], y[overlap(-dy, h), overlap(-dx, w)])


def translation(f):
    for side in ("forward_", "backward_"):
        if (f[side+"fitted"] < CONFIG["min_inliers"] or f[side+"support"] < CONFIG["min_support"]
                or f[side+"linear"] > CONFIG["max_linear"]
                or f[side+"fitted"]*1000 < CONFIG["min_share"] * f[side+"matches"]):
            return False
    return (f["reverse_error"] <= CONFIG["max_reverse"] and f["distance"] >= CONFIG["min_distance"]
            and f["aligned_coarse"] >= CONFIG["min_coarse"] and f["aligned_fine"] >= CONFIG["min_fine"]
            and f["aligned_fine"]-f["fine_corr"] >= CONFIG["min_improvement"])


def ridge_residual(left, right):
    """Model clipping only in the direction dark to bright. Never invert saturation."""
    a, b = base._reduce(left), base._reduce(right)
    x, y = (a, b) if a.mean() < b.mean() else (b, a)
    valid = (x > 16) & (y < 245)
    gain = float(np.median(y[valid]/x[valid])) if valid.mean() > .25 else 1.
    corrected = np.minimum(x*gain, 255)
    lum, target = base._luma(corrected), base._luma(y)
    changed = (base._ridge(corrected, lum) ^ base._ridge(y, target))
    changed &= np.abs(lum-target) >= base.CONFIG["ridge_contrast"]
    return dict(bright_gain=base._per_mille(gain),
                agreement=base._per_mille((np.abs(corrected-y).max(2) < 10).mean()),
                clipped=base._per_mille((y.max(2) == 255).mean()),
                residual_line=base._line_length(changed))


def decide(first, f):
    if first["kind"] not in ("cut", "lines"):
        return first
    revised = first | {"features": f}
    if translation(f):
        return revised | dict(kind="pan", reason="bidirectional_translation",
                              confidence=min(900, f["aligned_fine"]), refine=True)
    if not conflict(f):
        return revised
    if first["kind"] == "lines":
        if (f["bright_gain"] < CONFIG["min_bright_gain"] or f["agreement"] < CONFIG["min_agreement"]
                or f["clipped"] < CONFIG["min_clipped"] or f["residual_line"] > 0):
            return revised
    return revised | dict(kind="unknown", reason="photometric_conflict", confidence=0, refine=True)


def compare(left, right):
    result = base.compare(left, right)
    if result["kind"] not in ("cut", "lines"):
        return result
    f = result["features"] | evidence(left, right)
    if result["kind"] == "lines":
        f.update(ridge_residual(left, right))
    return decide(result, f)
