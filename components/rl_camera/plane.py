"""Check an image-to-court homography in normalized display coordinates."""
from dataclasses import dataclass
from fractions import Fraction


Point = tuple[Fraction, Fraction]
_ZERO, _HALF, _ONE = Fraction(0), Fraction(1, 2), Fraction(1)
_CORNERS = ((_ZERO, _ZERO), (_ONE, _ZERO), (_ONE, _ONE), (_ZERO, _ONE))
_NET = ((_ZERO, _HALF), (_ONE, _HALF))


@dataclass(frozen=True, slots=True)
class Plane:
    """One proposed calibration. Its owner checks the time span and frame identity."""
    corners: tuple[Point, Point, Point, Point]
    matrix: tuple[tuple[Fraction, Fraction, Fraction], ...]
    net: tuple[Point, Point]
    holdout: tuple[tuple[Point, Point], ...]
    tolerance: Fraction


def _tuple(value, length):
    return type(value) is tuple and len(value) == length


def _point(value):
    return _tuple(value, 2) and all(type(v) is Fraction and 0 <= v <= 1 for v in value)


def _invertible(matrix):
    if not _tuple(matrix, 3) or not all(
        _tuple(row, 3) and all(type(n) is Fraction for n in row) for row in matrix
    ):
        return False
    (a, b, c), (d, e, f), (g, h, i) = matrix
    return a*(e*i - f*h) - b*(d*i - f*g) + c*(d*h - e*g) != 0


def _turn(a, b, p):
    return (b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0])


def _linear(row, point):
    return row[0]*point[0] + row[1]*point[1] + row[2]


def _geometry(plane):
    corners = plane.corners
    if (not _tuple(corners, 4) or not all(map(_point, corners))
            or not _invertible(plane.matrix)):
        return False
    # Strict convexity in the supplied order, with either winding. A linear
    # denominator of one strict sign on the vertices cannot vanish inside.
    turns = [_turn(corners[i-2], corners[i-1], corners[i]) for i in range(4)]
    divisors = [_linear(plane.matrix[2], point) for point in corners]
    return all(min(values) > 0 or max(values) < 0 for values in (turns, divisors))


def _project(plane, point):
    # Never extrapolate beyond the visible quadrilateral, even if an
    # approximate fit happens to put the result inside the unit square.
    corners = plane.corners
    sides = [_turn(corners[i-1], corners[i], point) for i in range(4)]
    if min(sides) < 0 < max(sides):
        return None
    x, y, w = (_linear(row, point) for row in plane.matrix)
    projected = x/w, y/w
    return projected if _point(projected) else None


def _matches(plane, image, target):
    actual = _project(plane, image)
    return (actual is not None and
            (actual[0]-target[0])**2 + (actual[1]-target[1])**2 <= plane.tolerance**2)


def valid_plane(plane: Plane) -> bool:
    """Validate every correspondence. The caller supplies the Euclidean error limit."""
    # Nearest fixed targets (a corner and a post) are 1/2 unit apart.
    # Their tolerance disks must be disjoint, even at their boundaries.
    if (type(plane) is not Plane or type(plane.tolerance) is not Fraction
            or not 0 <= 2*plane.tolerance < _HALF or not _geometry(plane)
            or not _tuple(plane.net, 2) or not all(map(_point, plane.net))
            or type(plane.holdout) is not tuple or not plane.holdout):
        return False
    anchors = plane.corners + plane.net
    targets = _CORNERS + _NET
    for image, target in zip(anchors, targets):
        if not _matches(plane, image, target):
            return False
    seen_images, seen_targets = set(anchors), set(targets)
    for pair in plane.holdout:
        if not _tuple(pair, 2) or not all(map(_point, pair)):
            return False
        image, target = pair
        if image in seen_images or target in seen_targets or not _matches(plane, image, target):
            return False
        seen_images.add(image)
        seen_targets.add(target)
    return True


def project_point(plane: Plane, point: Point) -> Point | None:
    """Return a visible ground point only. No time, identity or pose authorization."""
    if not _point(point) or not valid_plane(plane):
        return None
    return _project(plane, point)
