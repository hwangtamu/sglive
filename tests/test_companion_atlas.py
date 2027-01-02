"""Finding the nodes of the Atlas, on drawn ones with the measures and colours of the game."""

from __future__ import annotations

import io
import sys

import pytest
from companion import atlas
from companion.atlas import OTHER, RED, WHITE, YELLOW, Node
from PIL import Image, ImageDraw
from test_companion_landmarks import ground, jpeg

pytest.importorskip("cv2")

SIGNS = {WHITE: (165, 165, 165), YELLOW: (165, 135, 40), RED: (165, 55, 50)}
# The outer radius of a ring in a window that is 1000 high.
RADIUS = 14.3


def draw_node(
    image: Image.Image, at: tuple[float, float], colour: str, radius: float = RADIUS
) -> None:
    """A golden ring with a small sign on dark metal in it, or a bright moon."""
    # Drawn large and made smaller, as the game does it.
    size, zoom = round(radius * 2.2), 8
    large = Image.new("RGBA", (size * zoom, size * zoom))
    draw = ImageDraw.Draw(large)

    def disc(share: float, fill) -> None:
        reach = share * radius * zoom
        middle = size * zoom / 2
        draw.ellipse(
            (middle - reach, middle - reach, middle + reach, middle + reach), fill
        )

    disc(1, (165, 125, 55))
    disc(0.66, (45, 45, 48))
    if colour in SIGNS:
        disc(0.22, SIGNS[colour])
    else:
        disc(0.5, (255, 250, 235))
        disc(0.2, (60, 50, 40))
    small = large.resize((size, size), Image.Resampling.LANCZOS)
    x, y = round(at[0] - size / 2), round(at[1] - size / 2)
    image.paste(small, (x, y), small)


# Rows of nodes in turn of their colours, far enough from the edges to be made larger.
COLOURS = (WHITE, YELLOW, RED, OTHER)
PLACES = {
    (340 + 130 * column, 260 + 120 * row): COLOURS[(column + row) % 4]
    for column in range(9)
    for row in range(5)
}


def chart(size: tuple[int, int], places: dict, zoom: float = 1) -> bytes:
    """Nodes on gray paper. The places are for a window that is 1000 high, and the zoom is around its middle."""
    image = ground(5, size).convert("L").point(lambda level: 40 + level // 8)
    image, scale = image.convert("RGB"), size[1] / 1000
    middle = size[0] / 2, size[1] / 2
    for at, colour in places.items():
        x, y = (m + zoom * (a * scale - m) for a, m in zip(at, middle, strict=True))
        draw_node(image, (x, y), colour, RADIUS * zoom * scale)
    return jpeg(image)


@pytest.mark.parametrize(
    ("size", "zoom"),
    [((1728, 1000), 1), ((1280, 741), 1), ((2560, 1481), 1)]
    + [((1728, 1000), zoom) for zoom in (0.8, 1.2, 1.3)],
)
def test_the_nodes_are_found_with_their_colours(
    size: tuple[int, int], zoom: float
) -> None:
    found = atlas.read(chart(size, PLACES, zoom))
    assert len(found) == len(PLACES)
    scale = size[1] / 1000
    for (x, y), colour in PLACES.items():
        at = [
            middle + zoom * (place * scale - middle)
            for place, middle in zip((x, y), (size[0] / 2, size[1] / 2), strict=True)
        ]
        node = min(
            found,
            key=lambda n: abs(n.at[0] * size[0] - at[0])
            + abs(n.at[1] * size[1] - at[1]),
        )
        assert abs(node.at[0] * size[0] - at[0]) < 3 * scale
        assert abs(node.at[1] * size[1] - at[1]) < 3 * scale
        assert node.colour == colour


def test_a_few_rings_are_no_atlas() -> None:
    few = dict(list(PLACES.items())[:5])
    assert atlas.read(chart((1728, 1000), few)) == []
    # A golden plate as large as a ring is none.
    image = Image.open(io.BytesIO(chart((1728, 1000), {})))
    draw = ImageDraw.Draw(image)
    for x, y in PLACES:
        draw.ellipse((x - 14, y - 14, x + 14, y + 14), (165, 125, 55))
    assert atlas.read(jpeg(image)) == []


def test_without_opencv_nobody_can_tell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "cv2", None)
    assert atlas.read(chart((1728, 1000), PLACES)) is None
    assert atlas.summary(None) == atlas.summary([]) == ""


def test_the_log_counts_the_nodes() -> None:
    nodes = [Node((0, 0), colour) for colour in (WHITE, RED, RED, OTHER)]
    assert atlas.summary(nodes) == "，星图上 4 个节点（白 1、黄 0、红 2）"


@pytest.mark.parametrize(
    ("tier", "colour"),
    # The last tier of a colour is the first one that can be used on all of its nodes.
    [
        (0, WHITE),
        (3, WHITE),
        (5, WHITE),
        (9, WHITE),
        (10, YELLOW),
        (15, YELLOW),
        (16, RED),
    ],
)
def test_a_node_is_not_above_the_map(tier: int, colour: str) -> None:
    # The higher the closer to the middle, where it would be taken.
    nodes = [
        Node((0.5 + away, 0.5), kind)
        for kind, away in ((OTHER, 0.0), (RED, 0.1), (YELLOW, 0.2), (WHITE, 0.3))
        for away in (away, -away)
    ]
    assert atlas.choose(nodes, tier).colour == colour


def test_a_node_that_is_surely_above_the_map_is_known() -> None:
    nodes = [Node((0.2, 0.2), RED), Node((0.4, 0.4), YELLOW), Node((0.6, 0.6), OTHER)]
    assert atlas.above(nodes, (0.2, 0.205), 10)
    assert not atlas.above(nodes, (0.2, 0.2), 11)
    assert atlas.above(nodes, (0.4, 0.4), 5) and not atlas.above(nodes, (0.4, 0.4), 6)
    # Nobody knows the tier of the map, or of the node, or there is none.
    assert not atlas.above(nodes, (0.2, 0.2), 0)
    assert not atlas.above(nodes, (0.6, 0.6), 1)
    assert not atlas.above(nodes, (0.3, 0.2), 1)


def test_a_node_is_chosen_from_what_there_is() -> None:
    assert atlas.choose([], 16) is None
    high = [Node((0.2, 0.2), RED), Node((0.4, 0.4), OTHER), Node((0.6, 0.6), RED)]
    # With a map that is too low for all of them the lowest is the best guess.
    assert atlas.choose(high, 3).colour == RED
    assert atlas.choose([high[1]], 16) == high[1]
