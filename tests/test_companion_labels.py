"""Finding the names of what lies on the ground by their colours."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

pytest.importorskip("cv2")

from companion import labels
from companion.labels import Label, find, reachable
from tests.ground import (
    BEST,
    BLACK,
    BROWN,
    DIM,
    LETTERS,
    MONEY,
    ORANGE,
    SCRAP,
    UNIQUE,
    WHITE,
    plate,
)
from tests.hideout import font

# A ground that is nearly black is written as black.
LOOKS = [BEST, UNIQUE, MONEY, (WHITE, ORANGE), SCRAP, (DIM[0], BLACK)]
SIZES = [(1280, 720), (1920, 1080), (2560, 1440), (3440, 1440), (3840, 2160)]


def ground(size: tuple[int, int]) -> Image.Image:
    noise = np.random.default_rng(3).integers(15, 120, (*size[::-1], 3), np.uint8)
    return Image.fromarray(noise)


def put(image: Image.Image, text: str, look, x: float, y: float, high: float) -> tuple:
    """Writes a name whose plate begins at a place, all in heights of the picture. Gives its box."""
    tall = image.height
    wide = font(LETTERS / 0.0345 * high * tall).getlength(text) + 0.012 * tall
    box = x * tall, y * tall, x * tall + wide, (y + high) * tall
    box = tuple(map(round, box))
    plate(ImageDraw.Draw(image), text, look, box)
    return box


def seen(image: Image.Image) -> list[Label]:
    return sorted(find(np.asarray(image), LOOKS), key=lambda label: label.box[1])


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("high", [0.026, 0.0345, 0.04])
def test_plates_are_found_at_any_size(size: tuple[int, int], high: float) -> None:
    image = ground(size)
    boxes = [
        put(image, text, look, 0.3 + 0.05 * row, 0.15 + 0.1 * row, high)
        for row, (text, look) in enumerate(
            zip(
                (
                    "LEATHER BELT",
                    "ONYX AMULET",
                    "CHAOS ORB",
                    "4X ORB OF ALCHEMY",
                    "7X ARMOURER'S SCRAP",
                    "SCROLL OF WISDOM",
                ),
                LOOKS,
            )
        )
    ]
    found = seen(image)
    assert [label.look for label in found] == LOOKS
    for label, box in zip(found, boxes, strict=True):
        across, down = size
        pixels = [at * by for at, by in zip(label.box, (across, down) * 2)]
        # The border can be counted in.
        assert np.abs(np.subtract(pixels, box)).max() <= 0.006 * down, (label, box)


def test_plates_on_top_of_each_other_are_told_apart() -> None:
    image = ground((2560, 1440))
    for row in range(6):
        put(image, "CHAOS ORB", MONEY, 0.8, 0.2 + 0.0375 * row, 0.0345)
    found = seen(image)
    assert len(found) == 6
    assert all(0.03 < label.box[3] - label.box[1] < 0.04 for label in found)


def test_nothing_else_is_a_plate() -> None:
    image = ground((2560, 1440))
    pen = ImageDraw.Draw(image)
    # Without letters, too high, too narrow, round, and in colours that no rule has.
    pen.rectangle((300, 300, 600, 350), ORANGE)
    pen.rectangle((700, 300, 1000, 400), ORANGE)
    pen.rectangle((1100, 300, 1140, 350), ORANGE)
    pen.ellipse((300, 500, 600, 550), ORANGE)
    put(image, "GREEN THING", (BLACK, (20, 200, 40)), 0.8, 0.4, 0.0345)
    put(image, "CHAOS ORB", ((0, 0, 255), ORANGE), 0.8, 0.5, 0.0345)
    # Ground that has the colour, but no straight edges.
    rough = np.asarray(image).copy()
    spots = np.random.default_rng(5).random((50, 300)) < 0.75
    rough[900:950, 900:1200][spots] = ORANGE
    assert find(rough, LOOKS) == []
    assert find(np.zeros((1440, 2560, 3), np.uint8), LOOKS) == []
    assert find(rough, []) == []


@pytest.mark.parametrize("down", [-6, 18, 44])
def test_a_part_of_a_name_can_be_covered(down: int) -> None:
    image = ground((2560, 1440))
    left, top, right, _ = put(image, "4X CHAOS ORB", MONEY, 0.6, 0.4, 0.0345)
    # The bar with the life of a monster lies over an end of it.
    box = right - 60, top + down, right + 40, top + down + 10
    ImageDraw.Draw(image).rectangle(box, "red")
    [label] = seen(image)
    assert abs(label.box[0] * 2560 - left) < 5


def test_dark_plates_in_the_dark() -> None:
    """Much of a cave has the colour of such a plate."""
    noise = np.random.default_rng(8).integers(4, 44, (1440, 2560, 1), np.uint8)
    image = Image.fromarray(noise * np.array((1, 1, 0), np.uint8) + np.uint8(6))
    for row in range(10):
        # At even and odd places.
        x, y = 0.5 + 0.0007 * row, 0.12 + 0.0607 * row
        put(image, "SCROLL OF WISDOM", (DIM[0], BLACK), x, y, 0.0345)
    assert len(seen(image)) == 10


def test_the_edge_of_the_picture() -> None:
    image = ground((2560, 1440))
    put(image, "LEATHER BELT", BEST, -0.05, 0.5, 0.0345)
    [label] = seen(image)
    assert label.box[0] == 0


def test_letters_tell_two_rules_with_one_ground_apart() -> None:
    image = ground((1920, 1080))
    put(image, "PROPHET CROWN", BEST, 0.5, 0.3, 0.0345)
    put(image, "MIRROR SHARD", ((255, 0, 0), WHITE), 0.5, 0.5, 0.0345)
    looks = [BEST, ((255, 0, 0), WHITE)]
    found = sorted(find(np.asarray(image), looks), key=lambda label: label.box[1])
    assert [label.look for label in found] == looks


def test_the_game_shows_another_colour_than_the_filter_says() -> None:
    image = ground((2560, 1440))
    put(image, "SHRIEKING ESSENCE", (BLACK, (247, 151, 15)), 0.5, 0.3, 0.0345)
    noise = np.random.default_rng(5).integers(-6, 7, (1440, 2560, 3))
    pixels = (np.asarray(image) + noise).clip(0, 255).astype(np.uint8)
    look = BLACK, (249, 150, 25)
    assert [label.look for label in find(pixels, [look])] == [look]


@pytest.mark.parametrize("turn", [1, -1])
def test_grounds_that_are_much_alike(turn: int) -> None:
    image = ground((2560, 1440))
    looks = [(BLACK, (235, 220, 245)), (BLACK, (235, 235, 235))][::turn]
    for row, look in enumerate(looks):
        put(image, "SOME MAP", look, 0.5, 0.3 + 0.1 * row, 0.0345)
    found = sorted(find(np.asarray(image), looks), key=lambda label: label.box[1])
    assert [label.look for label in found] == looks


@pytest.mark.parametrize("look", [MONEY, SCRAP, (DIM[0], BLACK), BEST, (WHITE, BLACK)])
def test_the_plate_under_the_pointer_is_brighter(look) -> None:
    image = ground((2560, 1440))
    left, top, right, bottom = box = put(image, "CHAOS ORB", look, 0.6, 0.4, 0.0345)
    plate(ImageDraw.Draw(image), "CHAOS ORB", look, box, True)
    pointer = (left + right) / 2 / 2560, (top + bottom) / 2 / 1440
    [label] = find(np.asarray(image), [*LOOKS, (WHITE, BLACK)], pointer)
    assert label.look == look and label.covers(pointer)


def test_a_click_goes_to_the_world_only() -> None:
    wide = 16 / 9
    assert reachable((0.5, 0.5), wide) and reachable((0.95, 0.4), wide)
    assert reachable((0.05, 0.75), wide) and reachable((0.8, 0.2), wide)
    # The buttons below, the names of monsters above, and the small map.
    assert not any(
        reachable(at, wide)
        for at in [(0.5, 0.9), (0.5, 0.05), (0.92, 0.2), (0.99, 0.12)]
    )


def test_brown_letters_are_not_those_of_people() -> None:
    plain = np.full((40, 200, 3), 20, np.uint8)
    plain[10:30, 20:60] = DIM[0]
    assert labels.ink(plain, [BROWN]) is None
    assert labels.ink(plain, [BROWN, DIM[0]]) == DIM[0]
