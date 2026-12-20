"""Frame-only, uncalibrated camera-change proposals for the offline experiment.

No frame index, timing, source metadata, sequence state or access to reference
labels. A 'none' result means no proposal for this pair. It never grants a
stable interval. A single pan/fade observation needs temporal corroboration.
"""

import numpy as np


CONFIG = {
    "version": "rgb-similarity-1",
    "max_side": 352, "grid": 7, "patch_radius": 6, "search_fraction": .125,
    "corner_energy": 18, "min_ncc": .72, "consensus_px": 1.65,
    "min_support": 6, "min_spread": .32, "min_gain": .24,
    "min_roll_rad": .013, "min_zoom": .014, "min_shift": .65,
    "exposure_support": .40, "exposure_tol": 8,
    "ridge_contrast": 34, "min_bright": 130, "line_fraction": .39,
    "occluded_area": .13, "hard_error": 21, "soft_error": 5.5,
    "hard_fraction": .12, "soft_fraction": .02, "soft_spread": .25,
}


def _reduce(rgb):
    """Average square bins, keeping the same scale on both axes."""
    h, w = rgb.shape[:2]
    step = (max(h, w) + CONFIG["max_side"] - 1) // CONFIG["max_side"]
    if step == 1:
        return rgb.astype(np.float32)
    ny, nx = h // step, w // step
    bins = rgb[:ny*step, :nx*step].reshape(ny, step, nx, step, 3)
    return bins.mean(axis=(1, 3), dtype=np.float32)


def _box(a, radius):
    # Integral image of a replicated border, summed over centered windows.
    m = radius * 2 + 1
    padded = np.pad(a, ((radius + 1, radius), (radius + 1, radius)), "edge")
    ii = padded.cumsum(axis=0, dtype=np.float64).cumsum(axis=1)
    return ((ii[m:, m:] - ii[:-m, m:] - ii[m:, :-m] + ii[:-m, :-m])
            / (m * m)).astype(np.float32)


def _corners(y):
    dy, dx = np.gradient(y)
    xx, yy, xy = (_box(z, 3) for z in (dx * dx, dy * dy, dx * dy))
    # Minimum eigenvalue of the local structure tensor rejects straight edges
    # where the displacement along the edge cannot be measured.
    return (xx + yy - np.hypot(xx - yy, 2 * xy)) * .5


def _tracks(a, b, strength):
    """One high-texture anchor per tile, zero-mean normalized patch search."""
    n, r = CONFIG["grid"], CONFIG["patch_radius"]
    h, w = a.shape
    ny, nx = (h - 2*r) // n, (w - 2*r) // n
    blocks = strength[r:r+ny*n, r:r+nx*n].reshape(n, ny, n, nx)
    blocks = blocks.transpose(0, 2, 1, 3).reshape(n*n, ny*nx)
    peak = blocks.argmax(axis=1)
    row, col = np.divmod(np.arange(n*n), n)
    y, x = r + row * ny + peak // nx, r + col * nx + peak % nx
    radius = max(6, round(min(h, w) * CONFIG["search_fraction"]))
    side = 2 * r + 1
    windows = np.lib.stride_tricks.sliding_window_view
    # Sample the patch every other pixel. Search centers still move one pixel
    # at a time. Normalize once per pixel, not once per candidate match.
    desc = windows(b, (side, side))[:, :, ::2, ::2].reshape(h-2*r, w-2*r, -1).copy()
    desc -= desc.mean(axis=2, keepdims=True)
    desc /= np.maximum(1, np.linalg.norm(desc, axis=2, keepdims=True))
    center = (w - 1 + (h - 1) * 1j) / 2
    source, target = [], []
    for i, j in zip(y, x):
        if strength[i, j] < CONFIG["corner_energy"]:
            continue
        patch = a[i-r:i+r+1:2, j-r:j+r+1:2].ravel()
        patch = patch - patch.mean()
        patch /= max(1, np.linalg.norm(patch))
        top, left = max(0, i-r-radius), max(0, j-r-radius)
        region = desc[top:i-r+radius+1, left:j-r+radius+1]
        corr = np.einsum("ijk,k->ij", region, patch)
        u, v = np.unravel_index(corr.argmax(), corr.shape)
        # Prefer the unmoved patch when repeated texture ties the best match.
        if corr[i-r-top, j-r-left] >= corr[u, v] - .015:
            u, v = i-r-top, j-r-left
        if corr[u, v] >= CONFIG["min_ncc"]:
            source.append(j + i * 1j - center)
            target.append(left + v + r + (top + u + r) * 1j - center)
    return np.asarray(source, complex), np.asarray(target, complex)


def _fit(p, q, shape):
    """Exhaustive two-anchor similarity consensus, then least squares."""
    i, j = np.triu_indices(len(p), 1)
    far = np.abs(p[i] - p[j]) >= min(shape) * .17
    i, j = i[far], j[far]
    if not len(i):
        return 1, 0, 0, 0.
    a = (q[j] - q[i]) / (p[j] - p[i])
    b = q[i] - a * p[i]
    error = np.abs(a[:, None] * p + b[:, None] - q)
    inliers = error < CONFIG["consensus_px"]
    group = inliers[inliers.sum(axis=1).argmax()]
    x, y = p[group], q[group]
    centered = x - x.mean()
    scale = np.vdot(centered, y - y.mean()) / np.vdot(centered, centered)
    spread = min(np.ptp(x.real) / shape[1], np.ptp(x.imag) / shape[0])
    return scale, y.mean() - scale * x.mean(), len(x), spread


def _registration_gain(a, b, scale, shift):
    """Require lower image error on the shared field, beyond matched anchors."""
    h, w = a.shape
    y, x = np.indices((h, w))
    origin = (w - 1 + (h - 1) * 1j) / 2
    z = (x + y * 1j - origin) * scale + shift + origin
    u, v = np.rint(z.imag).astype(int), np.rint(z.real).astype(int)
    ok = (u >= 0) & (v >= 0) & (u < h) & (v < w)
    if ok.mean() < .6:
        return 0.
    original = np.abs(a[ok] - b[ok])
    aligned = np.abs(a[ok] - b[u[ok], v[ok]])
    # Subtract a noise allowance equally from both errors. Flat backgrounds
    # otherwise drown out the sparse structures that could verify a motion.
    before = np.clip(original - 5, 0, 40).sum()
    after = np.clip(aligned - 5, 0, 40).sum()
    return 1 - after / before if before > 0 else 0.


def _exposure(a, b):
    """Robust gain and bias from all channels, downweight moving foreground."""
    x, y = a[::3, ::3].ravel(), b[::3, ::3].ravel()
    weights = np.ones_like(x)
    for _ in range(4):
        total = weights.sum()
        mx, my = weights @ x / total, weights @ y / total
        dx = x - mx
        slope = np.clip(((weights * dx) @ (y - my)) / max(1, (weights * dx) @ dx),
                        .45, 2.)
        bias = my - slope * mx
        weights = np.minimum(1, 5 / np.maximum(1, np.abs(slope * x + bias - y)))
    # A different view can fit a spurious small slope by regression to the
    # mean. Never suppress its contrast without broad RGB agreement.
    residual = np.clip(x * slope + bias, 0, 255) - y
    agrees = np.abs(residual.reshape(-1, 3)).max(axis=1) <= CONFIG["exposure_tol"]
    if agrees.mean() < CONFIG["exposure_support"]:
        return 1., 0.
    return slope, bias


def _ridge(rgb, y):
    # A bright, approximately neutral ridge must be brighter on both flanks.
    # Test both axes so oblique lines and rotated images use the same rule.
    bright = rgb.min(axis=2) >= CONFIG["min_bright"]
    mask = np.zeros_like(bright)
    for d in (3, 6):
        for axis in (0, 1):
            flank = np.maximum(np.roll(y, d, axis), np.roll(y, -d, axis))
            mask |= (y - flank) >= CONFIG["ridge_contrast"]
    mask[:6] = mask[-6:] = False
    mask[:, :6] = mask[:, -6:] = False
    return bright & mask


def _line_length(mask):
    """Hough votes followed by occupied length along the proposed line."""
    y, x = np.nonzero(mask)
    threshold = min(mask.shape) * CONFIG["line_fraction"]
    if len(x) < threshold:
        return 0
    best = 0
    for theta in np.linspace(0, np.pi, 90, endpoint=False):
        c, s = np.cos(theta), np.sin(theta)
        normal = np.rint(x * c + y * s).astype(int)
        hist = np.bincount(normal + sum(mask.shape))
        votes = np.convolve(hist, np.ones(5), "same")
        if votes.max() < max(best, threshold):
            continue
        group = np.abs(normal - (votes.argmax() - sum(mask.shape))) <= 2
        along = -x[group] * s + y[group] * c
        occupied = np.bincount(np.rint(along).astype(int) + sum(mask.shape))
        best = max(best, np.count_nonzero(occupied))
    return int(best)


def _per_mille(number):
    return int(round(1000 * number))


def _luma(rgb):
    return .299 * rgb[..., 0] + .587 * rgb[..., 1] + .114 * rgb[..., 2]


def _appearance(a, b, x, y):
    delta = np.abs(a - b).max(axis=2)
    hard = delta > CONFIG["hard_error"]
    # Count spatially distributed changes, suppressing small uncorrelated noise.
    residual = np.abs(_box(x - y, 1))
    soft = residual > CONFIG["soft_error"]
    # A few strong foreground shapes should not contribute to the amount
    # of low-amplitude change required for a dissolve.
    weak = soft & ~hard
    h, w = x.shape
    rows, cols = h // 8, w // 8
    cells = soft[:rows*8, :cols*8].reshape(8, rows, 8, cols)
    coverage = (cells.mean(axis=(1, 3)) >= .015).mean()
    # Compare structure independently of average color. Absolute gradients are
    # clipped so one very bright edge cannot dominate the full-frame score.
    gx = np.minimum(48, np.hypot(*np.gradient(x)))
    gy = np.minimum(48, np.hypot(*np.gradient(y)))
    edges = np.maximum(gx, gy) > 8
    loss = np.abs(gx - gy)[edges].sum() / max(1, np.maximum(gx, gy)[edges].sum())
    # Texture lost/gained *only on one side* is evidence of an obstruction.
    full = _box(hard, 5) > .65
    flat_x, flat_y = _box(gx, 4) < 1.8, _box(gy, 4) < 1.8
    lost, gained = (full & flat_y).mean(), (full & flat_x).mean()
    return {
        "hard": _per_mille(hard.mean()), "soft": _per_mille(soft.mean()),
        "weak": _per_mille(weak.mean()),
        "spread": _per_mille(coverage), "edge_loss": _per_mille(loss),
        "covered": _per_mille(lost - gained), "fill": _per_mille(max(lost, gained)),
        "line_px": 0,
    }


def compare(left, right):
    """Propose a change from two equally sized uint8 RGB frames."""
    for frame in (left, right):
        if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8:
            raise TypeError("expected uint8 ndarray")
        if frame.ndim != 3 or frame.shape[2] != 3 or min(frame.shape[:2]) < 128:
            raise ValueError("expected RGB image at least 128 by 128")
    if left.shape != right.shape:
        raise ValueError("image dimensions disagree")
    features = {"matches": 0, "inliers": 0, "gain": 0, "scale": 1000,
                "angle_mrad": 0, "dx_mpx": 0, "dy_mpx": 0, "support": 0}

    def propose(kind, score, reason):
        return {"kind": kind, "confidence": int(max(0, min(score, 1000))),
                "features": features, "reason": reason, "refine": kind != "none"}

    a, b = _reduce(left), _reduce(right)
    if min(a.shape[:2]) < CONFIG["patch_radius"] * 2 + CONFIG["grid"]:
        return propose("unknown", 0, "insufficient_grid")
    raw_x, y = _luma(a), _luma(b)
    corner = _corners(raw_x)
    detail = [int(np.count_nonzero(m >= CONFIG["corner_energy"]))
              for m in (corner, _corners(y))]
    slope, offset = _exposure(a, b)
    adjusted = np.clip(a * slope + offset, 0, 255)
    x = _luma(adjusted)
    features.update(_appearance(adjusted, b, x, y))
    features.update(left_detail=detail[0], right_detail=detail[1],
                    exposure_gain=_per_mille(slope), exposure_bias=int(round(offset)))
    hard, soft = features["hard"], features["soft"]
    spread, loss = features["spread"], features["edge_loss"]
    covered = abs(features["covered"])
    if max(detail) < 24:
        return propose("unknown", 0, "no_anchor_texture")
    if min(detail) < 24:
        return propose("occlusion", 750, "structure_lost")
    if soft < 3 and hard < 3:
        return propose("none", 0, "low_residual")
    p, q = _tracks(raw_x, y, corner)
    scale, shift, count, support = _fit(p, q, x.shape)
    roll, zoom = np.angle(scale), abs(scale) - 1
    features.update(matches=len(p), inliers=count, scale=_per_mille(abs(scale)),
                    angle_mrad=_per_mille(roll), support=_per_mille(support),
                    dx_mpx=_per_mille(shift.real), dy_mpx=_per_mille(shift.imag))
    supported = (count >= max(CONFIG["min_support"], len(p) * .36)
                 and support >= CONFIG["min_spread"])
    if supported:
        gain = _registration_gain(x, y, scale, shift)
        features["gain"] = _per_mille(gain)
        if gain >= CONFIG["min_gain"]:
            score = 500 * (gain + count / len(p))
            if abs(roll) >= CONFIG["min_roll_rad"] and abs(roll) > abs(zoom):
                return propose("roll", score, "registered_rotation")
            if abs(zoom) >= CONFIG["min_zoom"]:
                return propose("zoom", score, "registered_scale")
            if abs(shift) >= CONFIG["min_shift"]:
                return propose("pan", score, "registered_translation")
    stationary = supported and abs(shift) < 1 and abs(scale - 1) < .012
    if (features["fill"] >= _per_mille(CONFIG["occluded_area"])
            and covered >= 20 and (stationary or min(detail) < .35 * max(detail))):
        return propose("occlusion", 400 + covered, "asymmetric_texture_loss")
    dense_change = hard >= _per_mille(CONFIG["hard_fraction"]) and loss >= 400
    sparse_change = hard >= 40 and loss >= 700 and not stationary
    if spread >= 450 and (dense_change or sparse_change):
        return propose("cut", 500 + loss // 2, "distributed_replacement")
    if hard >= 3:
        different = np.abs(x - y) >= CONFIG["ridge_contrast"]
        ridges = (_ridge(adjusted, x) ^ _ridge(b, y)) & different
        length = _line_length(ridges)
        features["line_px"] = length
        if length >= min(x.shape) * CONFIG["line_fraction"] and supported:
            return propose("lines", _per_mille(length / min(x.shape)), "changed_bright_ridge")
    if (features["weak"] >= _per_mille(CONFIG["soft_fraction"]) and hard <= .65 * soft
            and spread >= _per_mille(CONFIG["soft_spread"])):
        return propose("fade", min(700, 300 + soft), "distributed_residual")
    if hard >= 90 or loss >= 650:
        return propose("unknown", 0, "unresolved_change")
    return propose("none", 0, "weak_or_local")
