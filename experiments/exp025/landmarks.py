"""Checks on fixed synthetic inputs. These labels must never reach the detector."""
from functools import lru_cache

import numpy as np

from reference import digest, require
from clocks import N
import views


# Whole sequences before encoding. See test_views for a second construction.
ORIGINAL = {
    "cross": "f1bb9098a95bd585f6ae7342e86494878489f4278d7dc337c7573701d717bcb6",
    "return": "fde161f9233dfce986136a675d59632f0c484845e3f7318880a25111787bbbd1",
    "hidden": "3f8ca6ddb92aa64f7143896f81696924379f1adf8700dba24debc19b007479b3",
    "restore": "9896967e879454f24e54ab2113c5c9c728f5249427f8c0af9cf4d0b57b515a29",
    "combo": "e274c1a6653adf503f9dba797481ea6142db8eb8c8f696c10dae86a5eb0e0ae6",
    "flash": "d5f5d4f98035cf44b788401aa9b4bb8e92bb03e7971557839c8c1d65c06506d7",
}
NAMES = tuple(ORIGINAL)


def schedule():
    result = {}
    for k in NAMES:
        cover = k in ("hidden", "restore")
        result[k] = dict(
            views=[views.describe(k, i) for i in range(N)],
            cuts=[7, 8] if k == "flash" else [],
            # movement indexes right endpoints of changed pairs. Only pan
            # measures moving time. The first settled frame starts the hold.
            movement=[[7, 13], [20, 23]] if k == "return" else [],
            pan=[[7, 12], [20, 22]] if k == "return" else [],
            hold=[[12, 20]] if k == "return" else [],
            effects=[[10, 27]] if k == "combo" else [],
            latent={"hidden": [16], "restore": [16, 17]}.get(k, []),
            unknown=[[13, 20]] if cover else [], visible_edges=[12, 20] if cover else [])
    return result


def originals(name, frames):
    require(type(name) is str and name in ORIGINAL and type(frames) is tuple and len(frames) == N
            and all(type(raw) is bytes and len(raw) == 172800 for raw in frames)
            and digest(b"".join(frames)) == ORIGINAL[name], "unverified source sequence")
    return [digest(frame) for frame in frames]


def image(frame):
    require(type(frame) is bytes and len(frame) == 172800, "RGB24 image")
    return np.frombuffer(frame, np.uint8).reshape(180, 320, 3).astype(np.int16)


def luma(rgb):
    return ((rgb.astype(np.int32) @ [77, 150, 29]+128)//256).astype(np.int16)


@lru_cache(maxsize=1)
def wall():
    # No player enters this strip. Use the same set of columns at every offset.
    base = image(views.render("cross", 0))[:35]
    bright = np.minimum((3*base+1)//2, 255)
    blurred = [((sum(np.roll(a, k, axis=1) for k in range(-4, 5))+4)//9) for a in (base, bright)]
    options = np.stack([luma(a) for a in (base, bright, *blurred)])
    return np.stack([options[:, :, 36-d:316-d] for d in range(33)])


def visible(plan, rgb, y, original):
    costs = np.abs(wall()-y[:35, 36:316]).sum(axis=(2, 3))
    dx, effect = map(int, np.unravel_index(int(costs.argmin()), costs.shape))
    require((costs == costs.min()).sum() == 1 and dx == plan["dx"]
            and effect == (3 if plan["blur"] == 9 else 0), "lost translation or lighting")
    # A bright horizontal line at y=47 for court A and y=52 for court B.
    difference = int(y[47, 125+dx:136+dx].sum())-int(y[52, 125+dx:136+dx].sum())
    require(difference*(1 if plan["layout"] == "A" else -1) > 11*50, "court layout")
    for actor in plan["players"]:
        x, top = actor["x"]+dx, actor["y"]-19
        region = np.s_[top-2:top+3, x-2:x+3]
        # Compare the observed patch even when filtered or partially covered
        # by the second player. It need not have a constant shirt color.
        error = np.abs(rgb[region]-original[region]).mean(axis=(0, 1))
        require(float(error.max()) <= 35, "player patch")
    return dx


class Check:
    def __init__(self, name, frames):
        self.hashes = originals(name, frames)
        self.frames, self.name = frames, name
        self.lumas = np.stack([luma(image(f)) for f in frames])

    def picture(self, i, frame):
        plan = views.describe(self.name, i)
        rgb = image(frame)
        y = luma(rgb)
        costs = np.abs(self.lumas-y).sum(axis=(1, 2))
        matches = np.flatnonzero(costs == costs.min()).tolist()
        covered = plan["occlusion"] is not None
        require(matches == (list(range(13, 20)) if covered else [i]), "wrong source frame")
        # All sliding windows, not just 4-pixel-aligned tiles.
        error = np.abs(self.lumas[i]-y)
        area = np.pad(error, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        peak = int((area[4:, 4:]-area[:-4, 4:]-area[4:, :-4]+area[:-4, :-4]).max())
        require(int(costs[i]) <= 4*57600 and peak <= 20*16, "luma loss")
        if covered:
            require(np.abs(rgb-plan["occlusion"]).max() <= 4, "mask leak")
            dx = None
        else:
            dx = visible(plan, rgb, y, image(self.frames[i]))
        return dict(mae_milli=int(costs[i])*1000//57600, peak_tile=peak, matches=matches, dx=dx)
