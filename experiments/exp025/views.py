"""EXP-025A. Synthetic source views, before timing and compression."""
import numpy as np
from PIL import ImageDraw

import scene


_LAYOUTS = {
    "cross": "A", "return": "B", "hidden": "A",
    "restore": "B", "combo": "B", "flash": "A",
}


def _offset(name, i):
    if name == "return":
        if i <= 6 or i >= 22:
            return 0
        if i <= 12:
            return 4 * (i-6)
        if i <= 19:
            return 24
        return 8 * (22-i)
    if ((name == "hidden" and i >= 16) or (name == "restore" and i == 16)
            or (name == "flash" and i == 7)):
        return 32
    return 0


def describe(name: str, i: int) -> dict:
    """Players are in drawing order. Foot centers precede the rightward shift."""
    if type(name) is not str or name not in _LAYOUTS or type(i) is not int or not 0 <= i <= 40:
        raise ValueError("unknown source view or frame")
    stride = (-1, 0, 1, 2, 1, 0)[i % 6]
    side = 17 + min(i % 20, 20 - i % 20)
    covered = name in ("hidden", "restore") and 13 <= i < 20
    filtered = name == "combo" and 10 <= i < 27
    return {
        "layout": _LAYOUTS[name],
        "dx": _offset(name, i),
        "players": [
            dict(x=80+4*i, y=127, shirt=[245, 169, 43], stride=stride),
            dict(x=220-3*i, y=139, shirt=[245, 169, 43], stride=-stride),
            dict(x=side, y=115, shirt=[161, 54, 71], stride=stride),
        ],
        "occlusion": [48, 54, 60] if covered else None,
        "exposure": [3, 2] if filtered else [1, 1],
        "blur": 9 if filtered else 1,
    }


def _filter(view, exposure, width):
    # Round half up, clip, then average horizontally with repeated edge pixels.
    n, d = exposure
    bright = np.minimum((view.astype(np.uint16)*n + d//2)//d, 255)
    radius = width // 2
    padded = np.pad(bright, ((0, 0), (radius, radius), (0, 0)), mode="edge")
    total = np.zeros_like(bright)
    for k in range(width):
        total += padded[:, k:k+scene._W]
    return ((total + radius)//width).astype(np.uint8)


def render(name: str, i: int) -> bytes:
    """One 320 by 180 RGB24 frame. Hidden movement is absent from the pixels."""
    plan = describe(name, i)
    if plan["occlusion"] is not None:
        return bytes(plan["occlusion"]) * (scene._W * scene._H)
    hall = scene._hall().copy()
    draw = ImageDraw.Draw(hall)
    scene._court(draw, plan["layout"] == "B")
    for p in plan["players"]:
        scene._player(draw, p["x"], p["y"], tuple(p["shirt"]), p["stride"])
    top = scene._PAD
    left = scene._PAD - plan["dx"]
    view = np.asarray(hall)[top:top+scene._H, left:left+scene._W]
    if plan["blur"] > 1:
        view = _filter(view, plan["exposure"], plan["blur"])
    return view.tobytes()
