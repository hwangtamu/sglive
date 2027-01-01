"""A piece of the wild where things lie on the ground.

Their names stand on plates in the colours of the player's filter, and move when the character walks, as in the game.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from types import SimpleNamespace
from typing import NamedTuple

import numpy as np
import pytest
from companion import loot, ocr
from companion.filters import Look
from companion.ocr import Word
from PIL import Image, ImageDraw
from tests.hideout import (
    BAR,
    CENTRE,
    FRAME,
    HEIGHT,
    PANEL,
    WIDTH,
    Hideout,
    font,
    plugged_in,
)

# The game's settings and a filter, with the things that are easily misunderstood: remarks, a sign for a remark in a
# name, a rule that goes on to the next one, one that hides something, and one that says what it is not for.
SETTINGS = "\ufeff[UI]\nitem_filter={name}\nitem_filter_loaded_successfully=Another\n[DISPLAY]\nwidth=2560\n"
FILTER = """\
#name:made for the tests
Show # the best of them
	Rarity Unique
	BaseType == "Leather Belt" "Prophet Crown"
	SetFontSize 45
	SetTextColor 175 96 37 255
	SetBackgroundColor 255 255 255 255
	PlayAlertSound 6 300

Hide
	Rarity Unique
	BaseType "Iron Ring"
	SetTextColor 175 96 37
	SetBackgroundColor 20 20 0 255

Show
	Rarity Unique
	SetTextColor 255 255 255
	SetBackgroundColor 175 96 37

Show
	Rarity <= Rare
	Class "Body Armours"
	SetBorderColor 0 240 190
	Continue

Show
	Class "Stackable Currency"
	BaseType == "Chaos Orb" "Orb of Alchemy" "Orb # of Tests"
	SetTextColor 0 0 0 255
	SetBackgroundColor 240 90 35 255

Show
	Class == "Stackable Currency"
	BaseType "Armourer's Scrap" "Scroll of Wisdom"
	SetTextColor 0 0 0 255
	SetBackgroundColor 210 178 135 255

Show
	BaseType "Orb of Alchemy"
	SetTextColor 255 255 255 255
	SetBackgroundColor 240 90 35 255
	MinimapIcon 0 Red Star

Show
	Class "Corpses"
	SetTextColor 0 0 0 255
	SetBackgroundColor 210 178 135 255

Show
	Class "Stackable Currency"
	SetTextColor 170 158 130 255
	SetBackgroundColor 20 20 0 255

Show
	Class "Maps"
	MapTier >= 6
	SetTextColor 0 0 0 255
	SetBackgroundColor 235 235 235 255

Show
	Class "Maps"
	SetTextColor 255 255 255 255
	SetBackgroundColor 20 20 0 255

Show
	Class "Map Fragments" "Misc Map Items"
	BaseType "Legion Thread" "Sacred Blossom"
	SetTextColor 255 255 255 255
	SetBackgroundColor 180 0 255 255

Show
	Class "Body Armours"
	SetTextColor 255 255 255 255
	SetBackgroundColor 180 0 255 255

Show
	Class "Rings" "Amulets"
	Rarity Rare
	SetTextColor 255 255 119 255
	SetBackgroundColor 20 20 0 255

Show # gold shares the colours of the maps, as in some filters
	BaseType == "Gold"
	SetTextColor 255 255 255 255
	SetBackgroundColor 20 20 0 255

Show
	Class "Delve Stackable Socketable Currency"
	SetTextColor 0 0 0 255
	SetBackgroundColor 249 150 25 120
"""
BROWN, WHITE, BLACK = (175, 96, 37), (255, 255, 255), (0, 0, 0)
ORANGE, SAND, NIGHT, PLAIN = (
    (240, 90, 35),
    (210, 178, 135),
    (20, 20, 0),
    (170, 158, 130),
)
# How a thing looks: the best unique items, the others, currency, less of it, and what is hard to tell from the names of
# people.
BEST, UNIQUE, MONEY = (BROWN, WHITE), (WHITE, BROWN), (BLACK, ORANGE)
SCRAP, DIM = (BLACK, SAND), (PLAIN, NIGHT)
# Maps, and what goes into the map device with them. A good body armour looks like the latter.
GOOD_MAP, LOW_MAP, THREAD = (
    (BLACK, (235, 235, 235)),
    (WHITE, NIGHT),
    (WHITE, (180, 0, 255)),
)

# How large the letters are, and how high a plate is, in heights of the window. The filter asks for 45.
LETTERS, PLATE = 0.021, 0.0345


class Lying(NamedTuple):
    """Something on the ground: what is written there, in which colours, and where in the world."""

    text: str
    look: Look
    at: tuple[float, float]


class Ground(Hideout):
    """The character stands in the middle, and walks to what is clicked."""

    def __init__(self, *lying: Lying) -> None:
        super().__init__()
        self.things = {}
        self.lying, self.taken = list(lying), []
        # How many more things fit into the inventory, which ones are too large for it, and what hangs on the pointer.
        self.room, self.large, self.carried = 60, set[str](), []
        # Whether the player holds a button, and whether Windows still knows of a click of the companion.
        self.hand: Callable[[], bool] = lambda: False
        self.clicked = False
        self.views = 0
        # What happens before a look, by its number.
        self.then: dict[int, Callable[[], None]] = {}
        self.scenery = scenery()

    def view(self, process: int) -> SimpleNamespace:
        self.views += 1
        self.then.pop(self.views, lambda: None)()
        self.advance()
        pointer = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        return SimpleNamespace(image=self.painted(), pointer=pointer, frame=FRAME)

    def pressing(self) -> bool:
        clicked, self.clicked = self.clicked, False
        return clicked or self.hand()

    def plates(self) -> list[tuple[Lying, tuple[float, float, float, float]]]:
        """The names that can be seen, and where they stand."""
        found = []
        for thing in self.lying:
            x, y = (
                middle + there - here
                for middle, there, here in zip(CENTRE, thing.at, self.place)
            )
            half = font(LETTERS * HEIGHT).getlength(thing.text) / 2 + 6
            high = PLATE * HEIGHT / 2
            if half < x < WIDTH - half and BAR + high < y < HEIGHT - high:
                box = x - half, y - high, x + half, y + high
                found.append((thing, tuple(map(round, box))))
        return found

    def target(self) -> str:
        x, y = self.pointer
        for thing, (left, top, right, bottom) in self.plates():
            if left <= x <= right and top <= y <= bottom:
                if not (self.bag_open and x > WIDTH - PANEL):
                    self.meant = thing
                    return thing.text
        return super().target()

    def CGEventPost(self, tap: str, event: dict) -> None:
        self.clicked |= event["kind"] == "LeftMouseDown"
        super().CGEventPost(tap, event)

    def click(self, ctrl: bool) -> None:
        if not self.pressed.isupper():
            return super().click(ctrl)
        thing = self.meant
        self.done.append(thing.text)
        if self.deaf:
            self.deaf -= 1
            return

        def take() -> None:
            if thing not in self.lying:
                return
            if self.bag_open:
                self.carried.append(thing.text)
            elif self.room and thing.text not in self.large:
                self.room -= 1
                self.taken.append(thing.text)
            else:
                return
            self.lying.remove(thing)

        self.walk(thing.at, 0, take)

    def painted(self) -> Image.Image:
        x, y = (round(500 + at) % 1000 for at in self.place)
        image = Image.fromarray(self.scenery[y : y + HEIGHT, x : x + WIDTH])
        pen, words = ImageDraw.Draw(image), []

        def write(x, y, text, size=17, ink=WHITE, anchor="mm") -> None:
            words.append(Word(text, *pen.textbbox((x, y), text, font(size), anchor)))
            pen.text((x, y), text, ink, font(size), anchor)

        for thing, box in self.plates():
            left, top, right, bottom = box
            x, y = self.pointer
            lit = left <= x <= right and top <= y <= bottom
            plate(pen, thing.text, thing.look, box, lit)
            words.append(Word(thing.text, *box))
        if self.bag_open:
            self.draw_bag(pen, write)
        return seen(image, words)


def scenery() -> np.ndarray:
    """Rough ground, larger than the window."""
    noise = np.random.default_rng(7)
    rough = noise.integers(20, 110, (HEIGHT + 1000, WIDTH + 1000, 1), np.uint8)
    return np.repeat(rough, 3, 2) // np.array((1, 1, 2), np.uint8)


def plate(pen: ImageDraw.ImageDraw, text: str, look: Look, box, lit=False) -> None:
    """A name as the game writes it, with a thin border. It is brighter while the pointer is on it."""
    ink, ground = look
    if lit:
        ground = tuple(min(255, round(1.04 * level + 37)) for level in ground)
    left, top, right, bottom = box
    pen.rectangle((left - 1, top - 1, right + 1, bottom + 1), BLACK)
    # The game writes a ground that is nearly black as black.
    pen.rectangle((left, top, right, bottom), BLACK if max(ground) <= 20 else ground)
    size = LETTERS / PLATE * (bottom - top)
    middle = (left + right) / 2, (top + bottom) / 2
    pen.text(middle, text, ink, font(size), "mm")


def seen(image: Image.Image, words: Sequence[Word]) -> Image.Image:
    """A picture whose parts know what is written on them."""
    whole = image.crop

    def crop(box) -> Image.Image:
        part = whole(box)
        part.says = " ".join(
            word.text
            for word in words
            if box[0] < word.centre[0] < box[2] and box[1] < word.centre[1] < box[3]
        )
        return part

    image.crop, image.words = crop, words
    return image


def at(across: float, down: float) -> tuple[float, float]:
    """A place in the world, so many heights of the window from where the character begins."""
    return across * HEIGHT, down * HEIGHT


def lies(text: str, look: Look, across: float, down: float) -> Lying:
    return Lying(text, look, at(across, down))


def outside(game: Ground, monkeypatch: pytest.MonkeyPatch, tmp_path) -> Ground:
    """Puts the stand-in where the companion looks for the game, with its settings and a filter."""
    plugged_in(game, monkeypatch, tmp_path)
    (tmp_path / "production_Config.ini").write_text(
        SETTINGS.format(name="mine"), "utf-8"
    )
    (tmp_path / "mine.filter").write_text(FILTER, "utf-8")
    monkeypatch.setattr(ocr, "ready", lambda: True)
    monkeypatch.setattr(ocr, "rows", lambda parts: [part.says for part in parts])
    monkeypatch.setattr(loot.scene, "words_of", lambda image: image.words)
    # Nobody has to wait as long as for the game.
    for name, seconds in {
        "SHORT_REST": 0.05,
        "LONG_REST": 0.5,
        "EVERY": 0.01,
        "LOOKS": 0.03,
        "READS": 0.05,
        "STAYS": 0.25,
        "HIDDEN": 0.4,
        "ARRIVES": 0.3,
        "STARTS": 0.08,
        "PAUSE": 0.05,
    }.items():
        monkeypatch.setattr(loot, name, seconds)
    return game
