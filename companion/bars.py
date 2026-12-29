"""Reads the bars over everybody's heads: where monsters and allies are, and how the character itself does.

The game draws them all in the same colours and in one width. They lie over everything else in the world, so that they
can be seen where the fight hides the rest. That takes a few hundredths of a second, and no words have to be read.
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np
from companion.panels import Point
from PIL import Image

# All of these are in heights of the window. So wide are the bars of others and that of the character, and so high is
# the part of them that has a colour.
WIDE, OWN_WIDE, HIGH = 0.064, 0.0958, 0.0076
# The part of the window where the bar of the character is: left and right of the middle, and from the top. It goes up
# and down a little with what the character does.
OWN_ASIDE, OWN_TOP, OWN_BOTTOM = 0.075, 0.26, 0.36
# Below this there are the buttons, and nobody can be hit there.
LOWEST = 0.8
# So much of its width has to be in the right colours, nothing goes on in them for so many pixels, and so many of its
# rows have to be like that.
FILLED, BEYOND, ROWS = 0.93, 8, 0.4
# So much of a bar has its colour at least. Nobody has to hit what is as good as dead.
ALIVE = 0.02
# The line around a bar is so far from its middle, and no redder than this.
FRAME, DARK = (0.0028, 0.0056), 46
# Every so many rows are looked at, for each thousand that the window is high.
EVERY = 1.4
# The pointer has to be so far below a bar to be on somebody.
BODY = 0.075


class Bar(NamedTuple):
    # The middle of the bar in the window, from 0 to 1, and how much of it is left.
    at: Point
    left: float

    @property
    def body(self) -> Point:
        """Where the one is who has this bar."""
        return self.at[0], self.at[1] + BODY


class Own(NamedTuple):
    life: float
    shield: float


class Seen(NamedTuple):
    monsters: list[Bar]
    allies: list[Bar]
    # None if something hides the bar of the character, or if no part of the world is shown there.
    own: Own | None


def read(image: Image.Image) -> Seen:
    pixels = np.asarray(image if image.mode == "RGB" else image.convert("RGB"))
    height = pixels.shape[0]
    step = max(1, round(height / 1000 * EVERY))
    red, green, empty = _colours(pixels[: round(LOWEST * height) : step])
    width = WIDE * height
    rows = max(2, int(ROWS * HIGH * height / step))
    monsters = _bars(red, empty, width, rows, step, pixels)
    allies = _bars(green, empty, width, rows, step, pixels)
    return Seen(monsters, allies, own(pixels))


def own(pixels: np.ndarray) -> Own | None:
    """How much life and energy shield the character has left, as shares."""
    height, wide = pixels.shape[:2]
    left = round(wide / 2 - OWN_ASIDE * height)
    right = round(wide / 2 + OWN_ASIDE * height)
    part = pixels[round(OWN_TOP * height) : round(OWN_BOTTOM * height), left:right]
    _, green, empty = _colours(part)
    width = OWN_WIDE * height
    found = _rows(green, empty, width)
    if len(found) < max(2, int(ROWS * HIGH * height)):
        return None
    start = int(np.median([one[1] for one in found]))
    life = float(np.median([one[2] for one in found]))
    # The energy shield lies over the upper and the lower edge of the life, and is nearly white there.
    top, end = max(0, found[0][0] - 3), start + round(width)
    r, g, b = np.moveaxis(part[top : found[0][0] + 3, start:end].astype(np.int16), 2, 0)
    light = ((r > 115) & (g > 170) & (b > 130) & (g > r + 15)).any(axis=0)
    return Own(min(1.0, life), min(1.0, float(light.sum() / width)))


def _colours(pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where the colours of monsters and of allies are, and that of the part of a bar that is lost."""
    r, g, b = np.moveaxis(pixels.astype(np.int16), 2, 0)
    red = (r > 85) & (g < 60) & (b < 55) & (5 * r > 13 * g)
    red |= (r > 170) & (g < 135) & (b < 130) & (5 * r > 8 * g)
    green = (g > 95) & (5 * g > 8 * r) & (5 * g > 7 * b)
    empty = (r > 22) & (r < 88) & (g < 42) & (b < 38) & (r > g + 6) & (r > b + 8)
    return red, green, empty


def _rows(colour, empty, width: float) -> list[tuple[int, int, float]]:
    """Rows of pixels that can belong to a bar: the row, where the bar begins, and how much of it has the colour."""
    high, wide = colour.shape
    size = round(width)
    either, own = (_sums(one) for one in (colour | empty, colour))
    begins = colour.copy()
    begins[:, 1:] &= ~colour[:, :-1]
    begins[:, :-1] &= colour[:, 1:]
    begins[:, max(0, wide - size) :] = False
    ys, xs = np.nonzero(begins)
    fits = either[ys, xs + size] - either[ys, xs] >= FILLED * size
    # What goes on in the same colour is no bar.
    beyond = np.minimum(xs + size + BEYOND, wide)
    ends = own[ys, beyond] - own[ys, xs + size] < BEYOND - 2
    ys, xs = ys[fits & ends], xs[fits & ends]
    shares = (own[ys, xs + size] - own[ys, xs]) / size
    return list(zip(ys.tolist(), xs.tolist(), shares.tolist()))


def _sums(mask):
    many = np.zeros((mask.shape[0], mask.shape[1] + 1), np.int32)
    np.cumsum(mask, axis=1, out=many[:, 1:])
    return many


def _bars(colour, empty, width: float, rows: int, step: int, pixels) -> list[Bar]:
    height, wide = pixels.shape[:2]
    # What is known of each bar so far: its rows, where it begins, and the shares that are left.
    begun: list[tuple[list[int], int, list[float]]] = []
    for y, start, share in _rows(colour, empty, width):
        for ys, x, shares in begun:
            if abs(x - start) < 5 and y - ys[-1] <= 2:
                if y > ys[-1]:
                    ys.append(y)
                    shares.append(share)
                break
        else:
            begun.append(([y], start, [share]))
    found = []
    for ys, start, shares in begun:
        left = float(np.median(shares))
        if not rows <= len(ys) <= 1.6 * HIGH * height / step + 2 or left < ALIVE:
            continue
        middle = (ys[0] + ys[-1]) / 2 * step
        if _framed(pixels, start, round(start + width), middle):
            found.append(Bar(((start + width / 2) / wide, middle / height), left))
    return found


def _framed(pixels, start: int, end: int, middle: float) -> bool:
    """Whether there is a dark line above and below, as every bar has one."""
    height = pixels.shape[0]
    near, far = round(FRAME[0] * height), round(FRAME[1] * height)
    y = round(middle)
    for low, high in ((y - far, y - near + 1), (y + near, y + far + 1)):
        reds = pixels[max(0, low) : max(0, high), start:end, 0]
        if not reds.size or reds.mean(axis=1).min() > DARK:
            return False
    return True
