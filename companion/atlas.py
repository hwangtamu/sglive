"""The nodes of the Atlas, and the small window of a node with the button that opens a map.

There are about a hundred nodes, all alike, and a tier only shows when the pointer is on one. Those that the player has
run before have a golden ring. The sign inside of it is white, yellow or red, for the tiers 1 to 5, 6 to 10 and 11 to
16.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from typing import NamedTuple

from companion.exchange import ALIKE, alike, scan
from companion.ocr import Word
from companion.panels import HEIGHT, Point
from PIL import Image

# The outer radius of a ring, when the game's picture is 1080 high. The other ones are for an Atlas that was zoomed.
RADIUS = 15.4
RADII = [RADIUS * zoom for zoom in (1, 0.75, 0.87, 1.15, 1.32)]
# How clearly a ring shows, from 0 to 1. The nodes in a real picture of the Atlas reach 0.69 at least, and the next best
# thing 0.62.
LEAST_RING = 0.66
# Fewer than this many rings are something else.
FEWEST_NODES = 8
WHITE, YELLOW, RED, OTHER = "白", "黄", "红", ""
# The tiers of each colour. What the nodes without one ask for is not known.
LOWEST = {WHITE: 1, YELLOW: 6, RED: 11, OTHER: 0}
HIGHEST = {WHITE: 5, YELLOW: 10, RED: 16, OTHER: 99}

# The small window beside a node has a square for the map, which is so wide when the game's picture is 1080 high. The
# button is below it, by so many of these widths. Measured in a picture of an Atlas that may have been zoomed, so other
# sizes are tried as well.
SLOTS = (25, 23, 27, 30, 33, 36, 21)
BUTTON_BELOW = 3.45
# How far that square can be from the node, across and down. It is about 90 and 50.
AROUND = 220, 260
# How much the map there looks like the one that was in the inventory. In real pictures it is 0.85, and 0.58 where there
# is none.
LEAST_ALIKE, SURELY_ALIKE = 0.72, 0.8
# How strong its light and shade are, compared to the one that was in the inventory. A spot on the paper has little.
LEAST_CONTRAST = 0.3
# The part of a map's width that is compared: the corners belong to the cell.
MAP_SHARE = 0.88

# The small window is also found by the word on its button. So far above that stand the name of the place and the square
# for the map, and so far around them everything is that has to be read again to see what has become of it. In heights
# of the window, as all that follows.
ACTIVATE, NAME_ABOVE, SLOT_ABOVE = "ACTIVATE", 0.263, 0.154
NAME_REACH, WINDOW = (0.1, 0.025), (-0.2, -0.31, 0.2, 0.05)
# The Atlas is looked through from here to there.
ATLAS_TOP, ATLAS_BOTTOM = 0.1, 0.85
# Its title stands in the middle of the window, so far to both sides of that, and from here to there.
TITLE, TITLE_REACH, TITLE_TOP, TITLE_BOTTOM = "ATLAS", 0.1, 0.03, 0.12
# The button is dark red while it can be pressed, and grey otherwise. So many of its pixels are red then: 0.33 in the
# real game, and 0.61 with the pointer on it.
BUTTON_SIZE, LEAST_RED, RED_SHARE = (0.041, 0.015), 60, 0.1


class Node(NamedTuple):
    # From 0 to 1 across the window and down it.
    at: Point
    # Of the sign in the ring. Empty for a node with something else in it.
    colour: str


class Window(NamedTuple):
    """The small window of a place on the Atlas."""

    # What the place is called, where the map goes, the button, and whether that can be pressed.
    name: str
    slot: Point
    button: Point
    lit: bool


def read(jpeg: bytes) -> list[Node] | None:
    """The nodes with a golden ring, which the player has run before. Empty if the Atlas is not open, None if nobody
    can tell."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    pixels = _pixels(jpeg)
    hue, saturation, value = cv2.split(cv2.cvtColor(pixels, cv2.COLOR_RGB2HSV))
    gold = (hue >= 12) & (hue <= 27) & (saturation >= 80) & (value >= 80)
    gold = gold.astype(np.float32)
    found: list[tuple[int, int]] = []
    for radius in RADII:
        clear = cv2.filter2D(gold, -1, _ring(radius))
        reach = np.ones((2 * int(radius) + 1,) * 2, np.uint8)
        peaks = (clear > LEAST_RING) & (clear == cv2.dilate(clear, reach))
        # Several pixels in a row can be equally good.
        count, _, _, centres = cv2.connectedComponentsWithStats(peaks.astype(np.uint8))
        if count - 1 > len(found):
            found, best = [tuple(centre) for centre in centres[1:]], radius
        if len(found) >= FEWEST_NODES and radius == RADIUS:
            break
    if len(found) < FEWEST_NODES:
        return []
    width = pixels.shape[1]
    return [
        Node((x / width, y / HEIGHT), _colour(pixels, x, y, best * 0.42))
        for x, y in found
    ]


def is_open(image: Image.Image) -> bool:
    """Whether the Atlas is open, by its title."""
    return title(image) is not None


def title(image: Image.Image) -> Word | None:
    """The title of the open Atlas and where it stands."""
    middle, high = image.width / 2, image.height
    box = (
        middle - TITLE_REACH * high,
        TITLE_TOP * high,
        middle + TITLE_REACH * high,
        TITLE_BOTTOM * high,
    )
    words = scan(image, box, high)
    return next((word for word in words if alike(word.text, TITLE) >= ALIKE), None)


def window(image: Image.Image, near: Window | None = None) -> Window | None:
    """The small window of a place. None if it is not open. `near` is how it was a moment ago, and it is only looked for
    there then."""
    wide, high = image.size
    box = 0, ATLAS_TOP * high, wide, ATLAS_BOTTOM * high
    if near:
        x, y = near.button[0] * wide, near.button[1] * high
        left, top, right, bottom = (side * high for side in WINDOW)
        box = x + left, y + top, x + right, y + bottom
    words = scan(image, box, high)
    found = max(words, key=lambda word: alike(word.text, ACTIVATE), default=None)
    if found is None or alike(found.text, ACTIVATE) < ALIKE:
        return None
    x, y = found.centre
    across, down = (reach * high for reach in NAME_REACH)
    names = [
        word
        for word in words
        if abs(word.centre[0] - x) < across
        and abs(word.centre[1] - (y - NAME_ABOVE * high)) < down
    ]
    names.sort(key=lambda word: word.left)
    return Window(
        " ".join(word.text.strip() for word in names),
        (x / wide, y / high - SLOT_ABOVE),
        (x / wide, y / high),
        _lit(image, x, y),
    )


def _lit(image: Image.Image, x: float, y: float) -> bool:
    """Whether the button in the middle of this place can be pressed."""
    import numpy as np

    across, down = (half * image.height for half in BUTTON_SIZE)
    box = [round(side) for side in (x - across, y - down, x + across, y + down)]
    red, _, blue = np.moveaxis(np.asarray(image.crop(box), dtype=np.float32), 2, 0)
    return float(((red > LEAST_RED) & (red > 2 * blue)).mean()) > RED_SHARE


def _pixels(jpeg: bytes):
    """The colours of a picture that is made 1080 high."""
    import numpy as np

    image = Image.open(io.BytesIO(jpeg))
    size = round(image.width * HEIGHT / image.height), HEIGHT
    # The decoder is faster when it may leave out what is not needed.
    image.draft("RGB", size)
    return np.asarray(image.convert("RGB").resize(size, Image.Resampling.BOX))


def _ring(radius: float):
    """What a ring of gold looks like, with none of it inside and around."""
    import numpy as np

    reach = int(np.ceil(radius * 1.45))
    y, x = np.mgrid[-reach : reach + 1, -reach : reach + 1]
    away = np.hypot(x, y) / radius
    parts = (away > 0.68) & (away < 0.98), away < 0.5, (away > 1.12) & (away < 1.4)
    ring, inside, around = (part / part.sum() for part in parts)
    return (ring - inside / 2 - around / 2).astype(np.float32)


def _colour(pixels, x: float, y: float, radius: float) -> str:
    """The colour of the sign in a ring, by the most colourful pixels there."""
    import numpy as np

    left, top = max(0, round(x - radius)), max(0, round(y - radius))
    part = pixels[top : round(y + radius) + 1, left : round(x + radius) + 1]
    rows, columns = np.mgrid[: part.shape[0], : part.shape[1]]
    inside = np.hypot(columns + left - x, rows + top - y) < radius
    sign = part[inside].astype(float)
    if np.quantile(sign.max(axis=1), 0.9) > 225:
        return OTHER
    chroma = sign.max(axis=1) - sign.min(axis=1)
    red, green, blue = sign[chroma >= np.quantile(chroma, 0.7)].mean(axis=0)
    if green - blue > 20:
        return YELLOW
    return RED if red - green > 17 else WHITE


def summary(nodes: Sequence[Node] | None) -> str:
    """What was recognized, for the log."""
    if not nodes:
        return ""
    colours = [node.colour for node in nodes]
    counts = "、".join(
        f"{colour} {colours.count(colour)}" for colour in (WHITE, YELLOW, RED)
    )
    return f"，星图上 {len(nodes)} 个节点（{counts}）"


def choose(nodes: Sequence[Node], tier: int = 0) -> Node | None:
    """A node that is not above the tier of a map, as near as can be to the middle of those that are seen.

    With a tier that is not known, or lower than that of any colour, one of the lowest colour is the best guess.
    """
    if not nodes:
        return None
    lowest = min(HIGHEST[node.colour] for node in nodes)
    able = [node for node in nodes if HIGHEST[node.colour] <= max(tier, lowest)]
    middle = [sum(node.at[i] for node in nodes) / len(nodes) for i in (0, 1)]
    return min(able, key=lambda node: max(abs(node.at[i] - middle[i]) for i in (0, 1)))


def above(nodes: Sequence[Node], at: Point, tier: int) -> bool:
    """Whether the node at a point is surely above the tier of a map. 0 is a tier that is not known."""
    there = [
        node
        for node in nodes
        if max(abs(node.at[0] - at[0]), abs(node.at[1] - at[1])) < RADIUS / HEIGHT
    ]
    return bool(there and tier) and LOWEST[there[0].colour] > tier


def button(
    jpeg: bytes, item: Image.Image, near: Point | None = None, edge: float = 1
) -> Point | None:
    """Where the Activate button is, if an item lies in the small window of a node.

    `item` is the picture of its cell in the inventory, `near` the place of the node if it is known, and `edge` where
    the inventory begins, from 0 to 1 across the window.
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    pixels = _pixels(jpeg)
    width = pixels.shape[1]
    left, top, right, bottom = 0, 0, round(width * edge), HEIGHT
    if near is not None:
        x, y = round(near[0] * width), round(near[1] * HEIGHT)
        left, right = max(left, x - AROUND[0]), min(right, x + AROUND[0])
        top, bottom = max(top, y - AROUND[1]), min(bottom, y + AROUND[1])

    def looks(slot: int):
        """The item made so wide, and which of its pixels count."""
        part = np.asarray(item.resize((slot, slot), Image.Resampling.BOX))
        y, x = np.mgrid[:slot, :slot] - (slot - 1) / 2
        return part, np.hypot(x, y) < slot * MAP_SHARE / 2

    def find(slot: int, box: tuple[int, int, int, int]) -> tuple[float, int, int, int]:
        """How well the item fits when it is so wide, and the left top corner of that place."""
        x0, y0, x1, y1 = box
        if min(x1 - x0, y1 - y0) < slot:
            return -1, slot, 0, 0
        part, inside = looks(slot)
        alike = cv2.matchTemplate(
            pixels[y0:y1, x0:x1],
            part,
            cv2.TM_CCOEFF_NORMED,
            mask=np.dstack([inside] * 3).astype(np.float32),
        )
        # An even ground gives no number.
        alike = np.nan_to_num(alike, nan=-1, posinf=-1)
        _, level, _, (x, y) = cv2.minMaxLoc(alike)
        return level, slot, x0 + x, y0 + y

    best = (-1, 0, 0, 0)
    for slot in SLOTS:
        best = max(best, find(slot, (left, top, right, bottom)))
        if best[0] > SURELY_ALIKE:
            break
    if best[0] < LEAST_ALIKE:
        return None
    # The width has to be right for the way down to the button.
    _, slot, x, y = best
    box = max(0, x - 4), max(0, y - 4), x + slot + 4, y + slot + 4
    _, slot, x, y = max(find(size, box) for size in range(slot - 2, slot + 3))
    part, inside = looks(slot)
    there = pixels[y : y + slot, x : x + slot]
    if there[inside].std() < LEAST_CONTRAST * part[inside].std():
        return None
    return (x + slot / 2) / width, (y + slot / 2 + BUTTON_BELOW * slot) / HEIGHT
