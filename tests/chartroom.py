"""A hideout where maps are made ready and opened: orbs and maps in the stash, a map device, the Atlas and portals.

It answers as the real game does, with everything in the places where the real windows have it. The words of its
pictures come from the stand-in itself, but everything that is known by its form or its colour is really looked for.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import NamedTuple

import pytest
from companion import (
    atlas,
    cards,
    control,
    exchange,
    maps,
    ocr,
    panels,
    scene,
    stow,
    trade,
)
from companion.atlas import OTHER, RED, WHITE, YELLOW
from companion.cards import MAGIC, NORMAL, RARE, UNIQUE
from companion.maps import ALCHEMY, PORTAL, SCOURING, VAAL, WISDOM
from companion.ocr import Word
from companion.tabs import Tab
from PIL import Image, ImageDraw
from test_companion_atlas import draw_node
from test_companion_stash import (
    MAPS_FRAME,
    SPECIAL,
    STASH_CELLS,
    TIERS,
    draw_item,
)
from tests.hideout import (
    BAG_CELL,
    BAG_FRAME,
    BAG_PITCH,
    BAR,
    CENTRE,
    COLUMNS,
    GOLD,
    HEIGHT,
    LEFT_SHIFT,
    PANEL,
    ROWS,
    WIDTH,
    Hideout,
    Item,
    font,
    plugged_in,
    small_map,
)

# The game's picture is so high below the title bar.
HIGH = HEIGHT - BAR
# The names of the pages that the tab for currency has.
SHEETS = {"GENERAL": (0.148, 0.142), "ATLAS": (0.307, 0.142), "LEAGUE": (0.466, 0.142)}
# What else lies there, right beside what is needed. It is worth much more.
# Where things lie on the page for currency, measured in a picture of the game. These are not taken from the program, so
# that a wrong place there is noticed.
LIES = {
    ALCHEMY: (0.4042, 0.2556),
    SCOURING: (0.4285, 0.3729),
    WISDOM: (0.186, 0.193),
    PORTAL: (0.132, 0.193),
    VAAL: (0.4791, 0.4264),
}
OTHERS = {"Mirror of Mirrors": (0.4576, 0.2556), "Divine Orb": (0.3508, 0.2556)}
# Where the parts of the small window of a place are, from the left top corner of the game's picture in heights of it.
NAME, SLOT, BUTTON = (0.583, 0.2), (0.583, 0.309), (0.583, 0.463)
# The search box of the Atlas, from the middle of the window: its words, the field and the cross.
LABEL, FIELD, CROSS = (-0.095, 0.098), (0.055, 0.098), (0.18, 0.098)
# The places on the Atlas, with the colours of their tiers and the tiers.
PLACES = {
    "Strand": (300, 640, YELLOW, 6),
    "Dunes": (420, 640, RED, 16),
    "Burial Chambers": (540, 640, YELLOW, 7),
    "Atoll": (660, 640, WHITE, 3),
    "Beach": (780, 640, WHITE, 1),
    "Canyon": (900, 640, RED, 12),
    "Glacier": (1020, 640, OTHER, 14),
    "Haven": (300, 740, RED, 11),
    "Iceberg": (420, 740, WHITE, 2),
    "Jungle": (540, 740, YELLOW, 8),
    "Estuary": (660, 740, WHITE, 5),
    "Fields": (780, 740, RED, 13),
    # The inventory hides it.
    "Shore": (1400, 640, YELLOW, 6),
}
# The colours in which the game writes the names of maps.
INKS = {
    NORMAL: (200, 200, 200),
    MAGIC: (136, 136, 255),
    RARE: (255, 255, 119),
    UNIQUE: (175, 96, 37),
}
# What the properties of maps are called in the game.
LIFE = "38% MORE MONSTER LIFE"
NO_REGENERATION = "PLAYERS CANNOT REGENERATE LIFE, MANA OR ENERGY SHIELD"
CHAINS = "PLAYERS ARE CURSED WITH TEMPORAL CHAINS"
TWO_BOSSES = "AREA CONTAINS TWO UNIQUE BOSSES"
REFLECT = "MONSTERS REFLECT 18% OF ELEMENTAL DAMAGE"


class Chart(NamedTuple):
    """A map."""

    tier: int = 6
    rarity: str = NORMAL
    mods: tuple[str, ...] = ()
    unread: bool = False
    corrupted: bool = False

    @property
    def name(self) -> str:
        """All maps of a tier have the same icon."""
        return f"Map (Tier {self.tier})"

    @property
    def told(self) -> list[str]:
        base = f"MAP (TIER {self.tier})"
        lines = [base]
        if self.rarity == UNIQUE:
            lines = ["THE COWARD'S TRIAL", base]
        elif self.rarity == RARE and not self.unread:
            lines = ["HOLLOW OMEN", base]
        lines.append(f"MONSTER LEVEL: {self.tier + 67}")
        if self.unread:
            lines.append("UNIDENTIFIED")
        elif self.mods:
            lines += ["ITEM QUANTITY: +43% (AUGMENTED)", *self.mods]
        if self.corrupted:
            lines.append("CORRUPTED")
        return [
            *lines,
            "TRAVEL TO A MAP OF THIS TIER OR LOWER BY USING THIS IN",
            "A PERSONAL MAP DEVICE. MAPS CAN ONLY BE USED ONCE.",
        ]


class Chartroom(Hideout):
    """The character stands beside the stash and the map device."""

    def __init__(self) -> None:
        super().__init__()
        self.page = "Map"
        # The orbs in the stash, and what lies beside them.
        self.purse = {
            ALCHEMY: 57,
            SCOURING: 9,
            WISDOM: 30,
            PORTAL: 37,
            VAAL: 23,
            **dict.fromkeys(OTHERS, 1),
        }
        # Which page is the one that the game has for currency, and which of its own pages is open.
        self.currency, self.sheet = "Currency", "GENERAL"
        # The maps in the stash by their tiers and the pages for each of them, and what is chosen. That is what the game
        # shows when the stash is opened.
        self.vault: dict[tuple[int, int], list[Chart]] = {}
        self.chosen, self.leaf = "unique", 0
        # What the orbs will bring, one after the other.
        self.brings = [(LIFE,)] * 60
        # What hangs on the pointer: something that was picked up, or an orb that is used on the next thing.
        self.hand: Item | Chart | None = None
        self.orb = ""
        # So many clicks with the right button do nothing, and what happens once an orb was taken.
        self.numb = 0
        self.taken: Callable[[], None] = lambda: None
        # Whether the Atlas is open, the place whose small window is, and the map that lies in it.
        self.atlas_open, self.node = False, ""
        self.last_node = "Strand"
        # What the search box of the Atlas does to the places: it lights up those that fit, or darkens the others, or
        # nothing. No caret gets into it if it is "shut", and with "lit" it only looks as if.
        self.marks, self.shut = "light", ""
        # Whether the Atlas comes without a place and the inventory, and whether the key for that does nothing there.
        self.shy = self.stiff = False
        # The letters that were pressed while nobody could type.
        self.strays = ""
        self.inside: Chart | None = None
        # What was used up, and the portals: what is written over each of them, and where in the world. How long it
        # takes until new ones are there.
        self.used: list[tuple[str, Chart]] = []
        self.portals: list[tuple[str, tuple[float, float]]] = []
        self.brews, self.area = 0.1, "Hideout"
        # Whether the button works, and whether the names of the portals can be read.
        self.broken = self.blurred = False
        self.latest: list[Word] = []

    def capture(self, process: int, cursor: bool = True):
        seen = super().capture(process, cursor)
        self.latest = self.words[seen.jpeg]
        return seen

    def in_map(self) -> bool:
        """Whether the log of the game says that the character is in a map."""
        self.advance()
        return self.area.startswith("Map")

    # ---- Where everything is, in pixels of the window

    def spots(self) -> dict[str, tuple[float, float]]:
        """The places of the orbs in the stash."""
        return {orb: _pixel(at) for orb, at in (LIES | OTHERS).items()}

    def leaves(self) -> list[tuple[float, float]]:
        """The tabs of the pages that each tier has."""
        return [
            (MAPS_FRAME[0] + (x - 30) * 0.9, MAPS_FRAME[1] + (y - 442) * 0.9)
            for x, y in panels.PAGES
        ]

    def grid(self) -> dict[int, tuple[float, float]]:
        """The maps on the open page, and their places."""
        there = self.vault.get((self.chosen, self.leaf), [])
        return dict(zip(range(len(there)), STASH_CELLS.values()))

    def gate(self, number: int) -> tuple[float, float]:
        x, y = self.portals[number][1]
        return CENTRE[0] + x - self.place[0], CENTRE[1] + y - self.place[1]

    def on(self, at: tuple[float, float], half: float) -> bool:
        return all(abs(a - b) < half for a, b in zip(self.pointer, at, strict=True))

    # ---- Input

    def CGEventPost(self, tap: str, event: dict) -> None:
        super().CGEventPost(tap, event)
        if event["kind"] == "RightMouseUp":
            self.advance()
            if self.numb:
                self.numb -= 1
            else:
                self.takes_orb()

    def press(self, key: str) -> None:
        if self.focus == "search" and self.atlas_open:
            self.draft += " " if key == "space" else key
            return
        self.strays += key if len(key) == 1 else ""
        if key == "i" and self.atlas_open and self.stiff:
            return
        if key == "space" and not self.focus:
            self.atlas_open, self.node, self.orb = False, "", ""
        super().press(key)

    def takes_orb(self) -> None:
        """The right button takes an orb to be used on the next thing, or lets go of it."""
        if self.orb or self.hand:
            self.orb = ""
            return
        name = self.target()
        if name.startswith("cell ") and int(name.split()[1]) in self.bag:
            name = self.bag[int(name.split()[1])].name
        if self.purse.get(name) or name in maps.SPOTS:
            self.orb = name
            self.done.append(f"use {name}")
            self.taken()

    def target(self) -> str:
        x, y = self.pointer
        beside = not (self.bag_open and x > WIDTH - PANEL)
        if self.atlas_open and beside:
            for name, at in (("field", FIELD), ("cross", CROSS)):
                if self.on(_across(at), 40 if name == "field" else 12):
                    return name
            for name, at in (("slot", SLOT), ("activate", BUTTON)):
                if self.node and self.on(_pixel(at), 20):
                    return name
            for name, (a, b, *_) in PLACES.items():
                if self.on((a, b), 14):
                    return name
            return "atlas"
        if self.stash_open and x < PANEL and self.page == "Map":
            for tier, at in {**TIERS, **SPECIAL}.items():
                if self.on(at, 26):
                    return f"kind {tier}"
            for number, at in enumerate(self.leaves()):
                if self.on(at, 20):
                    return f"leaf {number}"
            for number, at in self.grid().items():
                if self.on(at, 21):
                    return f"map {number}"
        if self.stash_open and x < PANEL and self.page == self.currency:
            for name, at in SHEETS.items():
                if self.on(_pixel(at), 20):
                    return f"sheet {name}"
            for name, at in self.spots().items():
                if self.sheet == "GENERAL" and self.on(at, 22):
                    return name
        if not self.stash_open and beside:
            for number, (text, _) in enumerate(self.portals):
                if self.on(self.gate(number), 13):
                    return f"portal {number}"
        return super().target()

    def click(self, ctrl: bool) -> None:
        name = self.pressed
        kind, _, number = name.partition(" ")
        if self.deaf or not (
            name in ("slot", "activate", "atlas", "field", "cross")
            or name in PLACES
            or name in self.spots()
            or kind in ("kind", "leaf", "map", "sheet", "portal", "cell")
        ):
            if name == "ground" and self.hand:
                self.done.append("dropped")
                self.hand = None
            return super().click(ctrl)
        self.done.append(f"ctrl {name}" if ctrl else name)
        if self.focus == "search":
            self.searched, self.focus = self.draft, ""
        if name == "field" and not self.shut:
            self.focus, self.draft = "search", self.searched
        elif name == "cross":
            self.searched = self.draft = ""
        elif kind == "cell":
            self.click_cell(int(number), ctrl)
        elif kind == "kind":
            chosen = int(number) if number.isdigit() else number
            self.soon(lambda: self.__dict__.update(chosen=chosen, leaf=0))
        elif kind == "leaf":
            self.soon(lambda: setattr(self, "leaf", int(number)))
        elif kind == "sheet":
            self.soon(lambda: setattr(self, "sheet", number))
        elif kind == "map":
            there = self.vault[self.chosen, self.leaf]
            if ctrl and (free := self.free()) is not None:
                self.bag[free] = there.pop(int(number))
        elif kind == "portal":
            text, at = self.portals[int(number)]
            if "COMPLETED" not in text:
                enter = lambda: setattr(self, "area", f"MapWorlds{text.title()}")
                self.walk(at, 0, enter)
        elif name in PLACES:
            self.bag_open = True
            self.soon(lambda: setattr(self, "node", name))
        elif name in self.spots():
            if ctrl and self.purse.get(name):
                # A whole stack comes out of the currency page, into the stack that is there or a free cell.
                stack = 40 if name in (PORTAL, WISDOM) else 20
                take = min(self.purse[name], stack)
                for cell, thing in list(self.bag.items()):
                    if isinstance(thing, Item) and thing.name == name:
                        put = min(take, stack - thing.count)
                        self.bag[cell] = thing._replace(count=thing.count + put)
                        take -= put
                if take and (free := self.free()) is not None:
                    self.bag[free] = Item(name, take)
                    take = 0
                self.purse[name] -= min(self.purse[name], stack) - take
        elif name == "slot" and ctrl and self.inside:
            self.bag[self.free()], self.inside = self.inside, None
        elif name == "activate" and self.inside and not self.broken:
            self.used.append((self.node, self.inside))
            self.inside, self.last_node = None, self.node
            self.soon(self.brew)

    def click_cell(self, cell: int, ctrl: bool) -> None:
        """The inventory. A map goes to where it can go, an orb is used, and anything else is picked up."""
        thing = self.bag.get(cell)
        if ctrl:
            if not isinstance(thing, Chart):
                # Pages for one kind of things refuse anything else.
                if thing and self.stash_open and self.page not in ("Map", self.currency):
                    self.pages[self.page].append(self.bag.pop(cell))
                return
            if self.stash_open:
                self.vault.setdefault((thing.tier, 0), []).append(self.bag.pop(cell))
            elif self.node and not self.inside and thing.tier >= PLACES[self.node][3]:
                self.inside = self.bag.pop(cell)
        elif self.orb:
            changed = isinstance(thing, Chart) and self.changed(thing)
            if changed:
                self.spend()
                self.soon(lambda: self.bag.__setitem__(cell, changed))
        else:
            self.hand, before = thing, self.hand
            self.bag.pop(cell, None)
            if before:
                self.bag[cell] = before

    def changed(self, chart: Chart) -> Chart | None:
        """What the orb on the pointer makes of a map. None if it cannot be used on it."""
        if self.orb == WISDOM:
            return chart._replace(unread=False) if chart.unread else None
        if chart.corrupted or chart.unread or chart.rarity == UNIQUE:
            return None
        if self.orb == SCOURING and chart.rarity != NORMAL:
            return chart._replace(rarity=NORMAL, mods=())
        if self.orb == ALCHEMY and chart.rarity == NORMAL:
            return chart._replace(rarity=RARE, mods=self.brings.pop(0))
        return None

    def spend(self) -> None:
        """One orb less, in the inventory or in the stash. With Shift held, the next one is on the pointer at once."""
        orb, self.orb = self.orb, ""
        for cell, thing in self.bag.items():
            if thing.name == orb:
                if thing.count > 1:
                    self.bag[cell] = thing._replace(count=thing.count - 1)
                    self.orb = orb if LEFT_SHIFT in self.held else ""
                else:
                    del self.bag[cell]
                return
        self.purse[orb] -= 1
        self.orb = orb if self.purse[orb] and LEFT_SHIFT in self.held else ""

    def free(self) -> int | None:
        return min(set(range(COLUMNS * ROWS)) - set(self.bag), default=None)

    def open(self, name: str) -> None:
        if name != "MAP DEVICE":
            return super().open(name)
        self.atlas_open, self.bag_open = True, not self.shy
        if not self.shy:
            self.soon(lambda: setattr(self, "node", self.last_node))

    def brew(self) -> None:
        """The windows close, the old portals fade, and then there are new ones."""
        self.atlas_open = self.bag_open = False
        self.node = ""
        self.soon(self.portals.clear, self.brews / 2)
        x, y = self.things["MAP DEVICE"]
        text = self.used[-1][0].upper()
        gates = [
            (text, (x + 130 * math.cos(turn), y + 60 + 110 * math.sin(turn)))
            for turn in (math.pi * n / 3 for n in range(6))
        ]
        self.soon(lambda: self.portals.extend(gates), self.brews)

    # ---- The picture

    def draw_page(self, image: Image.Image, write) -> None:
        pen = ImageDraw.Draw(image)
        if self.page == "Map":
            _draw_grid(pen, MAPS_FRAME, (150, 200, 20), STASH_CELLS.values())
            for tier, (x, y) in {**TIERS, **SPECIAL}.items():
                ground = (230, 170, 60) if tier == self.chosen else (20, 20, 20)
                pen.rectangle((x - 25, y - 25, x + 25, y + 25), ground)
                draw_item(image, x, y, tier, 38)
            for number, (x, y) in enumerate(self.leaves()):
                green = (110, 190, 40) if number == self.leaf else (50, 90, 20)
                pen.rectangle((x - 20, y - 14, x + 20, y + 14), green)
            for number, at in self.grid().items():
                draw_item(image, *at, self.chosen, 38)
        elif self.page == self.currency:
            for name, at in SHEETS.items():
                write(*_pixel(at), name, 13, GOLD)
            for name, (x, y) in self.spots().items():
                if self.sheet == "GENERAL" and self.purse[name]:
                    super().draw_item(pen, x, y, name)
                    write(x - 12, y - 14, str(self.purse[name]), 9)
        else:
            super().draw_page(image, write)

    def draw_item(self, pen, x: float, y: float, name: str = "") -> None:
        if tier := scene.MAP_TIER.search(name):
            draw_item(pen._image, x, y, int(tier[1]), 42)
        else:
            super().draw_item(pen, x, y, name)

    def draw_more(self, image: Image.Image, words: list[Word], write) -> None:
        pen = ImageDraw.Draw(image)
        if not self.stash_open:
            for number, (text, _) in enumerate(self.portals):
                x, y = self.gate(number)
                half = font(14).getlength(text) / 2 + 5
                pen.rectangle((x - half, y - 11, x + half, y + 11), "black")
                write(x, y, "?" if self.blurred else text, 14)
        if not self.atlas_open:
            return
        whole = 0, BAR, BAG_FRAME[0] - 12 if self.bag_open else WIDTH, HEIGHT
        pen.rectangle(whole, (52, 50, 48))
        _cover(words, whole)
        write(WIDTH / 2, _pixel((0, 0.062))[1], "ATLAS", 22, GOLD)
        text = self.draft if self.focus == "search" else self.searched
        write(*_across(LABEL), "Highlight Maps", 13)
        if self.focus == "search" or self.shut == "lit" and self.target() == "field":
            x, y = _across(FIELD)
            pen.line((x + 70, y - 8, x + 70, y + 8), "white", 2)
        write(*_across(FIELD), text or "Type keywords here...", 13)
        for name, (x, y, colour, _) in PLACES.items():
            if self.bag_open and x > WIDTH - PANEL:
                continue
            draw_node(image, (x, y), colour)
            fits = text and text.strip().lower() in name.lower()
            if fits and self.marks == "light":
                pen.ellipse((x - 21, y - 21, x + 21, y + 21), None, "white", 3)
            elif text and not fits and self.marks == "dark":
                box = tuple(round(side) for side in (x - 20, y - 20, x + 20, y + 20))
                image.paste(image.crop(box).point(lambda value: value // 2), box)
        if self.node:
            (x, top), (_, low) = _pixel(NAME), _pixel(BUTTON)
            pen.rectangle((x - 160, top - 30, x + 160, low + 30), (25, 22, 20), "tan")
            write(x, top, self.node, 18)
            x, y = _pixel(SLOT)
            pen.rectangle((x - 25, y - 25, x + 25, y + 25), (15, 15, 50), "tan")
            if self.inside:
                draw_item(image, x, y, self.inside.tier, 42)
            x, y = _pixel(BUTTON)
            ground = (92, 14, 10) if self.inside else (48, 48, 48)
            pen.rectangle((x - 45, y - 14, x + 45, y + 14), ground, "tan")
            write(x, y, "ACTIVATE", 13, "orange" if self.inside else "#707070")

    def explain(self, image: Image.Image, words: list[Word], write) -> None:
        pen, name = ImageDraw.Draw(image), self.target()
        (x, y), kind, number = (
            self.pointer,
            *name.split(" ")[:2],
            *[""][len(name.split(" ")) - 1 :],
        )
        if self.hand:
            self.draw_item(pen, x, y, self.hand.name)
            return
        if self.orb:
            super().draw_item(pen, x + 30, y + 30, self.orb)
        thing = None
        if kind == "cell":
            thing = self.bag.get(int(number))
        elif kind == "map":
            thing = self.vault[self.chosen, self.leaf][int(number)]
        elif name == "slot":
            thing = self.inside
        elif name in self.spots():
            thing = Item(name, lines=(f"STACK SIZE: {self.purse[name]:,}/20",))
        elif name in PLACES:
            told = [
                name.upper(),
                f"TIER: {PLACES[name][3]}",
                "CLICK TO OPEN THIS ATLAS LOCATION",
            ]
            self.tell(pen, words, write, told, "white")
        if thing:
            ink = INKS[thing.rarity] if isinstance(thing, Chart) else "white"
            self.tell(pen, words, write, thing.told, ink)

    def tell(self, pen, words: list[Word], write, told: Sequence[str], ink) -> None:
        """A box above the pointer. The name of a map has the colour of how rare it is."""
        half, step = 206, 18
        x = min(max(self.pointer[0], half), WIDTH - half)
        low = self.pointer[1] - 40
        box = x - half, low - step * len(told), x + half, low + 6
        pen.rectangle(box, "black", GOLD)
        _cover(words, box)
        titles = next((n for n, line in enumerate(told) if ":" in line), 1)
        for line, text in enumerate(told):
            y = low - step * (len(told) - line - 0.6)
            size = 14 if line < titles else 12
            write(x, y, text, size, ink if line < titles else "#8888ff")


def _pixel(at: tuple[float, float]) -> tuple[float, float]:
    """A place that is given in heights of the game's picture, from its left top corner."""
    return at[0] * HIGH, BAR + at[1] * HIGH


def _across(at: tuple[float, float]) -> tuple[float, float]:
    """The same from the middle of the window."""
    return WIDTH / 2 + at[0] * HIGH, BAR + at[1] * HIGH


def _cover(words: list[Word], box: Sequence[float]) -> None:
    """Nobody can read what is below a window."""
    left, top, right, bottom = box
    words[:] = [
        word
        for word in words
        if not (left < word.centre[0] < right and top < word.centre[1] < bottom)
    ]


def _draw_grid(pen: ImageDraw.ImageDraw, frame, ink, cells) -> None:
    pen.rectangle(frame, outline=ink, width=2)
    inner = frame[0] + 8, frame[1] + 8, frame[2] - 8, frame[3] - 8
    pen.rectangle(inner, outline=(120, 115, 110), width=2)
    for x, y in cells:
        pen.rectangle((x - 22, y - 22, x + 22, y + 22), None, (90, 78, 60), 2)


def cell(number: int) -> tuple[float, float]:
    """The middle of a cell of the inventory, in shares of the window."""
    x = BAG_CELL[0] + BAG_PITCH[0] * (number // ROWS)
    y = BAG_CELL[1] + BAG_PITCH[1] * (number % ROWS)
    return x / WIDTH, y / HEIGHT


def at_home(
    game: Chartroom, monkeypatch: pytest.MonkeyPatch, tmp_path, reader: bool = False
) -> Chartroom:
    """Puts the stand-in where the companion looks for the game. Unless there is a `reader`, the words of its pictures
    come from itself."""
    plugged_in(game, monkeypatch, tmp_path)

    def scan(image: Image.Image, box, height: float) -> list[Word]:
        left, top, right, bottom = box
        return [
            word
            for word in game.latest
            if left < word.centre[0] < right and top < word.centre[1] < bottom
        ]

    def column_of(image: Image.Image, words: Sequence[Word]) -> list[Tab]:
        return game.column() if game.stash_open else []

    if not reader:
        for module in (atlas, cards, exchange, maps, stow):
            monkeypatch.setattr(module, "scan", scan)
        monkeypatch.setattr(ocr, "ready", lambda: True)
        monkeypatch.setattr(scene, "words_of", lambda image: game.latest)
        monkeypatch.setattr(scene, "column_of", column_of)
        small_map(game, monkeypatch)
    monkeypatch.setattr(trade, "FOLDER", tmp_path / "exchange")
    # Nobody has to wait as long as for the game.
    for module, waits in (
        (control, {"SETTLE_SECONDS": 0.02}),
        (trade, {"SOON": 0.4, "WALK": 2.0, "NAMES_SHOWN": 0.1, "PAUSE": 0.01}),
        (
            maps,
            {
                "LOADS": 0.3,
                "APPEARS": 0.2,
                "FOLLOWS": 0.3,
                "FADES": 0.08,
                "OPENS_IN": 1.0,
                "ENTERS_IN": 1.0,
            },
        ),
    ):
        for name, seconds in waits.items():
            monkeypatch.setattr(module, name, seconds)
    return game
