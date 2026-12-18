"""Exact-time predicates for EXP-008. All time arguments are rational seconds."""

from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction as F


class Invalid(ValueError):
    pass


class ExcessiveSkew(Invalid):
    pass


def require(test, message):
    if not test:
        raise Invalid(message)


def pick_video(streams):
    videos = [s for s in streams if s["codec_type"] == "video"
              and s["disposition"]["attached_pic"] == 0]
    require(len(videos) == 1, "no unambiguous main stream")
    return videos[0]


def increasing(values):
    require(len(values) > 0 and all(x < y for x, y in zip(values, values[1:])),
            "empty, duplicate or nonmonotone PTS")


def check_index(source, pairs, decoded):
    """Encoder input links each preview PTS to one input PTS. Verify against file."""
    increasing(source)
    increasing(decoded)
    require(len(source) == len(decoded) == len(pairs), "missing or extra frames")
    require(all(a == x and b == y == x-source[0]
                for (a, b), x, y in zip(pairs, source, decoded)), "retimed or wrong frame")
    return {b: a for a, b in pairs}


@dataclass(frozen=True)
class Clip:
    pts: tuple[F, ...]
    end: F
    pivot: F

    def __post_init__(self):
        increasing(self.pts)
        require(self.end > self.pts[-1] and self.pivot in self.pts, "invalid anchor or end")


def intersect(a, b, offset=F(0)):
    """Positive offset advances B. Reject numerically overlapping but empty frames."""
    lo = max(a.pts[0]-a.pivot, b.pts[0]-b.pivot-offset)
    hi = min(a.end-a.pivot, b.end-b.pivot-offset)
    require(lo < hi, "no common interval")
    for clip, origin in ((a, a.pivot), (b, b.pivot+offset)):
        require(bisect_left(clip.pts, lo+origin) < bisect_left(clip.pts, hi+origin),
                "no common frame")
    return lo, hi


def choose(pts, target):
    i = bisect_left(pts, target)
    require(len(pts) > 0, "no frames")
    frame = min(pts[max(i-1, 0):i+1], key=lambda x: (abs(x-target), x))
    if abs(frame-target) > F(1, 50):
        raise ExcessiveSkew(abs(frame-target))
    return frame


def align(a, b, relative, offset=F(0)):
    lo, hi = intersect(a, b, offset)
    require(lo <= relative < hi, "outside common interval")
    master = a.pivot + relative
    require(master in a.pts, "master clock must step on a displayed PTS")
    origin = b.pivot + offset
    visible = b.pts[bisect_left(b.pts, lo+origin):bisect_left(b.pts, hi+origin)]
    return master, choose(visible, origin+relative)
