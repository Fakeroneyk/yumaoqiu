"""EXP-023A. Deterministic synthetic hall, returned as display-order RGB24 bytes."""
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw


_CASES = ("play", "occlusion", "light", "cut", "flash", "pan", "lines",
          "zoom", "roll", "fade", "repeat", "side")
_W, _H, _PAD = 320, 180, 48
_WHITE = (238, 240, 211)
_DARK = (28, 45, 58)


def _xy(*coords):
    """World coordinates include scenery beyond the edges of the first view."""
    return tuple(v + _PAD for v in coords)


@lru_cache(maxsize=1)
def _hall():
    y, x = np.mgrid[-_PAD:_H+_PAD, -_PAD:_W+_PAD]
    # Staggered floorboards below a ribbed wall. No coordinate codes, labels,
    # random seeds or sample-specific patches are added to the image.
    row = (y-35)//12
    tile = (x + 31*(row % 3))//79
    grain = (2*x + 3*y) % 7 + (7*tile + 13*row) % 24
    grain[(y-35) % 12 == 0] -= 22
    grain[(x + 31*(row % 3)) % 79 == 0] -= 26
    rgb = np.stack((grain+152, grain+103, grain+51), axis=2).astype(np.uint8)
    image = Image.fromarray(rgb)
    draw = ImageDraw.Draw(image)
    draw.rectangle(_xy(-48, -48, 367, 34), fill=(71, 87, 101))
    for i in range(-47, 368, 13):
        draw.line(_xy(i, -48, i, 34), fill=(91, 115, 128), width=3)
    for center, width, top in ((-29, 14, 2), (19, 17, 7), (77, 20, 4), (157, 26, 8),
                               (221, 17, 5), (293, 22, 3), (350, 15, 8)):
        draw.rectangle(_xy(center-width, top, center+width, 29), fill=_DARK)
        draw.rectangle(_xy(center-width+3, top+3, center+width-3, 26), fill=(198, 219, 215))
        draw.line(_xy(center, top, center, 28), fill=(46, 69, 77), width=3)
        draw.line(_xy(center-width, 17, center+width, 17), fill=(46, 69, 77), width=2)
    draw.rectangle(_xy(-48, 31, 367, 34), fill=_DARK)
    for x0, y0 in ((3, 51), (9, 89), (4, 148), (278, 45), (300, 122), (266, 176)):
        draw.rectangle(_xy(x0, y0, x0+24, y0+7), fill=(35, 65, 95), outline=_DARK)
        draw.line(_xy(x0+2, y0+3, x0+21, y0+3), fill=(189, 200, 191), width=2)
        for leg in (x0+3, x0+20):
            draw.line(_xy(leg, y0+8, leg, y0+13), fill=_DARK, width=2)
    draw.line(_xy(282, 42, 330, 160), fill=_WHITE, width=2)
    draw.line(_xy(297, 79, 367, 79), fill=_WHITE, width=2)
    draw.polygon(_xy(94, 38, 226, 38, 300, 173, 20, 173), fill=(40, 121, 97))
    draw.polygon(_xy(105, 43, 215, 43, 276, 160, 44, 160),
                 fill=(35, 140, 109), outline=_WHITE, width=2)
    return image


def _court(draw, changed):
    # Only the interior painted lines change. Posts, net and floor stay put.
    lines = ((127, 44, 90, 159), (193, 44, 230, 159), (160, 52, 160, 70),
             (160, 97, 160, 140), (101, 52, 219, 52), (91, 70, 229, 70),
             (77, 97, 243, 97), (55, 140, 265, 140)) if changed else (
             (113, 44, 61, 159), (207, 44, 259, 159), (160, 47, 160, 65),
             (160, 106, 160, 150), (103, 47, 217, 47), (94, 65, 226, 65),
             (72, 106, 248, 106), (49, 150, 271, 150))
    for line in lines:
        draw.line(_xy(*line), fill=_WHITE, width=2)
    for x in range(85, 236, 5):
        draw.line(_xy(x, 59, x, 78), fill=(35, 75, 77))
    for y in range(63, 80, 5):
        draw.line(_xy(85, y, 235, y), fill=(35, 75, 77))
    draw.line(_xy(85, 59, 235, 59), fill=_WHITE, width=2)
    for x in (85, 235):
        draw.line(_xy(x, 57, x, 81), fill=_DARK, width=3)


def _player(draw, x, y, shirt, stride):
    """Small articulated foreground shape. x,y is the point between the feet."""
    draw.ellipse(_xy(x-9, y-2, x+9, y+1), fill=(36, 78, 71))
    for side in (-1, 1):
        foot = x + side*(5+stride)
        draw.line(_xy(x+side*2, y-14, foot, y-1), fill=_DARK, width=4)
        draw.line(_xy(foot-2, y-1, foot+2, y-1), fill=_WHITE, width=2)
        draw.line(_xy(x+side*4, y-24, x+side*9, y-17+side*stride), fill=(222, 164, 123), width=3)
    draw.polygon(_xy(x-6, y-26, x+6, y-26, x+5, y-12, x-5, y-12), fill=shirt)
    draw.ellipse(_xy(x-4, y-35, x+4, y-27), fill=(222, 164, 123))
    draw.pieslice(_xy(x-4, y-36, x+4, y-28), 180, 360, fill=_DARK)


def _world(case, frame):
    image = _hall().copy()
    draw = ImageDraw.Draw(image)
    _court(draw, case == "lines" and frame >= 12)
    stride = (-1, 0, 1, 2, 1, 0)[frame % 6]
    _player(draw, 102 + 5*frame, 125, (245, 169, 43), stride)
    _player(draw, 218 - 5*frame, 135, (56, 94, 192), -stride)
    if case == "side":
        _player(draw, 294 + (3*frame) % 14, 115 + frame, (161, 54, 71), stride)
    if case == "occlusion" and 8 <= frame < 16:
        # A foreground barrier on two supports. Keep the moving feet visible.
        draw.rectangle(_xy(84, 54, 112, 155), fill=(51, 59, 67))
        draw.rectangle(_xy(207, 54, 235, 155), fill=(51, 59, 67))
        draw.rectangle(_xy(84, 54, 235, 106), fill=(100, 113, 125))
    return np.asarray(image)


def _warp(world, case):
    # Inverse mapping on integer pixel centers. Round ties toward +infinity.
    y, x = np.mgrid[-90:90, -160:160]
    if case == "zoom":
        u, v, d = 4*x, 4*y, 5
    elif case == "roll":
        u, v, d = 60*x + 11*y, 60*y - 11*x, 61
    else:
        # A second, oblique viewpoint with perspective, shear and translation.
        u, v, d = 960*x + 320*y + 34560, 900*y - 120*x - 9600, 960 + x
    col = _PAD + 160 + (2*u + d)//(2*d)
    row = _PAD + 90 + (2*v + d)//(2*d)
    return world[row, col]


def render(case: str, frame: int) -> bytes:
    """Produce exactly one 320 by 180 RGB24 test image without external input."""
    if type(case) is not str or case not in _CASES or type(frame) is not int or not 0 <= frame < 24:
        raise ValueError("unknown scene or frame")
    source = _world(case, 0 if case == "repeat" else frame)
    k = min(11, max(0, frame-5))
    left = _PAD - (2*k if case == "pan" else 0)
    view = source[_PAD:_PAD+_H, left:left+_W]
    if (case in ("cut", "zoom", "roll") and frame >= 12) or (case == "flash" and frame == 7):
        view = _warp(source, case)
    elif case == "fade" and k:
        other = _warp(source, case)
        view = (((11-k)*view.astype(np.uint16) + k*other.astype(np.uint16) + 5)//11).astype(np.uint8)
    elif case == "light" and frame >= 12:
        view = np.minimum((3*view.astype(np.uint16) + 1)//2, 255).astype(np.uint8)
    return view.tobytes()
