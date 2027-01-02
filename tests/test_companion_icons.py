"""Knowing the things in the inventory again by their icons, in drawn pictures."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from companion import icons
from companion.icons import Icons, Known
from PIL import Image, ImageDraw, ImageFont
from tests.faustus import HEIGHT, icon

CHAOS, DIVINE = Known("Chaos Orb"), Known("Divine Orb")
# A cell in a window of 1000, 1353 and 1440 pixels.
SIZES = 48.9, 66.2, 70.4
SIDE, FINER = 160, 6


def shown(
    item: str, size: float, at: float = SIDE / 2, number: str = "", tier: str = ""
) -> np.ndarray:
    """The icon that is cut out of a picture, in which an item lies at a place between the pixels. A map has its tier
    below, and at the top is how many there are."""
    image = Image.new("RGB", (SIDE * FINER,) * 2, (8, 10, 30))
    art = icon(item, size * FINER / HEIGHT)
    corner = round(at * FINER - art.width / 2)
    image.paste(art, (corner, corner), art)
    pen, middle, high = ImageDraw.Draw(image), at * FINER, size * FINER
    for text, across, down, large in (
        (number, -0.32, -0.3, 0.3),
        (tier, 0, 0.2, 0.32),
    ):
        spot = middle + across * high, middle + down * high
        font = ImageFont.load_default(large * high)
        pen.text(spot, text, "white", font, "mm", stroke_width=6, stroke_fill="black")
    image = image.resize((SIDE, SIDE), Image.Resampling.BOX)
    place = at / SIDE, at / SIDE
    return icons.cut(np.asarray(image), place, (size / SIDE, size / SIDE))


@pytest.mark.parametrize("item", ["Chaos Orb", "Orb of Alchemy", "Scarab"])
def test_the_number_the_place_and_the_window_do_not_matter(item: str) -> None:
    known = Icons()
    known.learn(shown(item, 70.4, 80.0, "20"), CHAOS)
    for size, part, number in itertools.product(SIZES, (0.0, 0.3, 0.5), ("7", "13")):
        assert known.find(shown(item, size, 79 + part, number)) == CHAOS


def test_things_that_look_almost_the_same_are_told_apart() -> None:
    known, tiers = Icons(), ("XI", "XV", "XIII", "XIV", "XVI")
    for tier in tiers:
        assert known.find(shown("Map", 70.4, tier=tier)) is None, tier
        known.learn(shown("Map", 70.4, tier=tier), Known(tier, stacks=False))
    for tier, size in itertools.product(tiers, SIZES):
        found = known.find(shown("Map", size, 80.4, tier=tier))
        # In a much smaller window the letters are too blurred. Then it is read once more, and taken for nothing else.
        assert found == Known(tier, stacks=False) or found is None and size == SIZES[0]
    assert known.find(shown("Other", 70.4)) is None


def test_the_icons_are_there_on_the_next_day(tmp_path: Path) -> None:
    known, ring = Icons(), Known("", stacks=False)
    assert known.find(shown("Chaos Orb", 66.2)) is None
    known.learn(shown("Chaos Orb", 66.2), CHAOS)
    # A large thing looks different in each of its cells.
    known.learn(shown("Resonator", 66.2), Known("Resonator: Powerful/Chaotic"))
    known.learn(shown("Resonator 2", 66.2), Known("Resonator: Powerful/Chaotic"))
    known.learn(shown("Ring", 66.2), ring)
    known.learn(shown("Ring", 48.9), ring)
    folder = tmp_path / "icons"
    assert sorted(path.name for path in folder.iterdir()) == [
        "Chaos Orb.png",
        "Resonator PowerfulChaotic 2.png",
        "Resonator PowerfulChaotic.png",
        "unnamed.png",
    ]
    # What is no icon does not matter.
    (folder / "broken.png").write_bytes(b"no picture")
    Image.new("RGB", (30, 30)).save(folder / "other.png")
    Image.new("RGB", (54, 54)).save(folder / "nameless.png")
    known = Icons()
    assert known.find(shown("Chaos Orb", 70.4)) == CHAOS
    assert known.find(shown("Ring", 70.4)) == ring
    assert known.find(shown("Resonator 2", 70.4)).name == "Resonator: Powerful/Chaotic"
    (folder / "Chaos Orb.png").unlink()
    assert Icons().find(shown("Chaos Orb", 70.4)) is None


def test_a_wrong_name_is_replaced(tmp_path: Path) -> None:
    known = Icons()
    known.learn(shown("Chaos Orb", 66.2), DIVINE)
    known.learn(shown("Divine Orb", 66.2), DIVINE)
    known.learn(shown("Chaos Orb", 70.4), CHAOS)
    for icons_known in (known, Icons()):
        assert icons_known.find(shown("Chaos Orb", 48.9)) == CHAOS
        assert icons_known.find(shown("Divine Orb", 48.9)) == DIVINE
    names = {path.stem for path in (tmp_path / "icons").iterdir()}
    assert names == {"Chaos Orb", "Divine Orb 2"}


@pytest.fixture(autouse=True)
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(icons, "FOLDER", tmp_path / "icons")
