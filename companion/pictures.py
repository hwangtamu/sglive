"""What the model gets to see of one picture of the game."""

from __future__ import annotations

import io
from collections.abc import Sequence
from typing import NamedTuple

from PIL import Image, ImageChops, ImageDraw

# The whole window is for the overview; item text is only legible in the part around the pointer, which keeps its pixels.
WHOLE_SIDE = 1280
NEAR_SIDE = 1568
NEAR_WIDTH, NEAR_HEIGHT = 0.45, 0.6
QUALITY = 85

# An open panel is this wide for its height, on either side of the window. Below it are the flasks and the skills, which
# never stand still, and neither does the world between two panels.
PANEL_WIDTH, PANEL_HEIGHT = 0.61, 0.8
# The part of the picture that the pointer itself covers, from its tip.
POINTER_LEFT, POINTER_TOP, POINTER_WIDTH, POINTER_HEIGHT = 0.004, 0.006, 0.035, 0.06
# A map taken out of its cell changes about 400 of a picture's pixels, and a click without effect none.
CHANGED_LEVELS, CHANGED_PIXELS = 24, 60


class Shot(NamedTuple):
    whole: bytes
    near: bytes


def size_of(jpeg: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(jpeg)).size


def pointer_box(
    at: tuple[float, float], size: tuple[int, int]
) -> tuple[float, float, float, float]:
    """The part of a picture that the pointer covers when its tip is at a point, given from 0 to 1."""
    width, height = size
    left, top = (at[0] - POINTER_LEFT) * width, (at[1] - POINTER_TOP) * height
    return left, top, left + POINTER_WIDTH * width, top + POINTER_HEIGHT * height


def panel_unchanged(
    before: bytes,
    after: bytes,
    at: tuple[float, float],
    pointers: Sequence[tuple[float, float]],
) -> bool:
    """Whether the panel around a clicked point looks as before. False where there can be no panel.

    All points are given from 0 to 1. What the pointer covers in either picture does not count.
    """
    first, second = (
        Image.open(io.BytesIO(jpeg)).convert("L") for jpeg in (before, after)
    )
    width, height = first.size
    panel = min(0.5, PANEL_WIDTH * height / width)
    if first.size != second.size or panel < at[0] < 1 - panel or at[1] > PANEL_HEIGHT:
        return False
    left = 0 if at[0] <= panel else round((1 - panel) * width)
    box = (left, 0, left + round(panel * width), round(PANEL_HEIGHT * height))
    changed = ImageChops.difference(first, second).point(
        lambda level: 255 if level >= CHANGED_LEVELS else 0
    )
    draw = ImageDraw.Draw(changed)
    for pointer in pointers:
        draw.rectangle(pointer_box(pointer, first.size), fill=0)
    return changed.crop(box).histogram()[255] < CHANGED_PIXELS


def encode(image: Image.Image, longest_side: int) -> bytes:
    image.thumbnail((longest_side, longest_side), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, "JPEG", quality=QUALITY)
    return output.getvalue()


def prepare(picture: bytes, pointer: tuple[float, float]) -> Shot:
    """The window made smaller, and the part of it around the pointer, given from 0 to 1, moved to lie inside."""
    image = Image.open(io.BytesIO(picture)).convert("RGB")
    edges = []
    for size, share, at in zip(
        image.size, (NEAR_WIDTH, NEAR_HEIGHT), pointer, strict=True
    ):
        length = max(1, round(size * share))
        start = min(max(0, round(at * size - length / 2)), size - length)
        edges.append((start, start + length))
    (left, right), (top, bottom) = edges
    near = image.crop((left, top, right, bottom))
    return Shot(encode(image, WHOLE_SIDE), encode(near, NEAR_SIDE))
