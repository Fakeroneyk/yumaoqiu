"""One complete, ordered scan of a registered source. No adoption or stable claims."""
from hashlib import sha256
import json

import numpy as np

from rl_camera_history import changes
from rl_timeline.index import Timeline
from rl_timeline.reader import Picture

from . import photometry
from .intervals import Evidence, Level, Risk, Span, between


_LIMIT = 1 << 20
_ENGINE = "rgb-pairs-1"
_RISKS = {
    "zoom": "motion", "roll": "motion", "pan": "motion", "occlusion": "occlusion",
    "fade": "fade", "unknown": "uncertain", "lines": "lines",
}


def _encoded(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("ascii")


def _parameters():
    config = dict(photometry.CONFIG)
    config["first_pass"] = dict(config["first_pass"])
    return sha256(_encoded(dict(engine=_ENGINE, model=config, numpy=np.__version__,
                                risks=_RISKS, scope="both-frames", point="cut"))).hexdigest()


_PARAMETERS = _parameters()


class Detector:
    """Keep just the previous frame for comparison, even across decoder blocks.

    Returned pair details are detached from the internal candidate. A caller
    may stream their digest without retaining any images or feature history.
    """

    def __init__(self, video, rotation):
        if type(video) is not Timeline or type(rotation) is not int or rotation not in (0, 90, 180, 270):
            raise ValueError("scan identity")
        self._video = video
        self._turns = rotation // 90
        self._count = 0
        self._previous = None
        self._closed = False
        self._opinions = []
        self._risks = []

    def close(self):
        self._closed = True
        self._previous = None
        self._opinions.clear()
        self._risks.clear()

    def _frame(self, picture):
        if type(picture) is not Picture or self._video.ordinal(picture.key) != self._count:
            raise ValueError("frame order")
        width, height = picture.width, picture.height
        if (type(width) is not int or type(height) is not int
                or not 128 <= width <= 8192 or not 128 <= height <= 8192
                or width * height > 8192 * 4320 or type(picture.rgb24) is not bytes
                or len(picture.rgb24) != 3 * width * height):
            raise ValueError("RGB frame")
        rgb = np.frombuffer(picture.rgb24, np.uint8).reshape(height, width, 3)
        return np.rot90(rgb, self._turns)

    def _record(self, kind, key):
        if kind == "none":
            return
        # Even the shortest serialized risk is more than 32 bytes. Reject
        # unbounded streams early, then check the exact size at completion.
        if len(self._risks) + len(self._opinions) >= _LIMIT // 32:
            raise ValueError("scan too large")
        video, i = self._video, self._count
        if kind == "cut":
            # Same event across repeated scans and engine updates. The journal
            # binds the source and time base, the event identifies the exact edge.
            event = f"camera-cut-{key.stream}-{key.pts}"
            self._opinions.append(between(video, video.key_at(i-1), key, event, Level.NORMAL))
        elif kind in _RISKS:
            # Each pair retains its own risk. A single pair is not evidence of
            # continuous movement, nor of stability at either endpoint.
            self._risks.append(Risk(Span.frames(video, i-1, i+1), _RISKS[kind]))
        else:
            raise ValueError("unknown detector output")

    def push(self, picture):
        if self._closed:
            raise ValueError("closed scan")
        try:
            current = self._frame(picture)
            pair = None
            if self._previous is not None:
                pair = photometry.compare(self._previous, current)
                self._record(pair["kind"], picture.key)
            self._count += 1
            self._previous = current
            return pair
        except BaseException:
            self.close()
            raise

    def finish(self):
        try:
            if self._closed or self._count != len(self._video):
                raise ValueError("incomplete scan")
            whole = Span.frames(self._video, 0, self._count)
            evidence = Evidence(scans=(whole,), risks=tuple(self._risks), opinions=tuple(self._opinions))
            action = changes.Scan(_ENGINE, _PARAMETERS, Level.NORMAL, evidence)
            if len(_encoded(changes.dump(self._video, action))) > _LIMIT:
                raise ValueError("scan too large")
            return action
        finally:
            self.close()
