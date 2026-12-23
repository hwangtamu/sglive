"""What the model gets to see of one picture of the game."""

from __future__ import annotations

import io
from typing import NamedTuple

from PIL import Image

# The whole window is for the overview; item text is only legible in the part around the pointer, which keeps its pixels.
WHOLE_SIDE = 1280
NEAR_SIDE = 1568
NEAR_WIDTH, NEAR_HEIGHT = 0.45, 0.6
QUALITY = 85


class Shot(NamedTuple):
    whole: bytes
    near: bytes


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
