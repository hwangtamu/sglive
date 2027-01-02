"""A hideout to walk in, with a stash, an inventory and people to talk to, which answers clicks and keys as the game
does.

Everything has its name written over it, so the picture can be read. Tests that need no reader get the words from this
stand-in itself: `eyes` puts them in the place of the small model.
"""

from __future__ import annotations

import functools
import io
import math
import random
import sys
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import NamedTuple

import pytest
from companion import control, navigation, places, play, scene, wander
from companion.control import KEY_CODES
from companion.journal import readable
from companion.ocr import Word
from companion.tabs import Tab
from PIL import Image, ImageDraw, ImageFont

GAME = (501, "Path of Exile com.GGG.PathOfExile")
# A window on a Mac with a title bar that is 28 high. All places below are pixels of it, or of the world.
FRAME = (40.0, 60.0, 1728.0, 1000.0)
WIDTH, HEIGHT, BAR = 1728, 1000, 28
# The character stands here, and the game shows what is around it.
CENTRE = WIDTH / 2, 480
LEFT_CTRL, LEFT_ALT, LEFT_SHIFT = 59, 58, 56
KEYS = {code: key for key, code in KEY_CODES.items()}
# From a name to the thing below it, and how far from it the character stops.
BODY, NEAR = 70, 60
# The two windows at the sides, the first cell of the inventory, and how far the next one is.
PANEL, BAG_FRAME = 598, (1138, 555, 1721, 800)
BAG_CELL, BAG_PITCH, COLUMNS, ROWS = (1170, 580), (47.8, 48.2), 12, 5
SEARCH = (175, 828, 330, 850)
# The names of all pages stand in a column beside the stash, as in the game: from where to where its rows go, where the
# first one begins, and how high each of them is.
COLUMN = 622, 701, 118.1, 21.25
GROUNDS = "#c8c8c8", "#30057a", "#36470a", "#76090d", "#0c0a08"
CROSSES = {"left": (586, 60), "right": (1695, 60)}
GOLD, WHITE, GREY = "#c8a050", "#f0f0e8", "#8c8c84"
# From the name of somebody who can be hired to the line below it, and how far the body reaches down from there.
RANK, HIRED_BODY = 32, 174
# The entries of the menu that Escape opens, in the middle of the window.
MENU = "CONTINUE", "OPTIONS", "EXIT TO CHARACTER SELECTION", "EXIT PATH OF EXILE"
# The icons on the map that a waypoint opens stand below each other here. This is what the game says about each of them.
ICONS = 573, {
    223: "Click to travel to the Monastery of the Keepers",
    298: "Click to travel to Kingsmarch",
    375: "Click to travel to the Mine Encampment",
    452: "Click to travel to the Aspirants' Plaza",
    490: "Click to travel to your Hideout",
}


class Item(NamedTuple):
    name: str
    count: int = 1
    # What its description says besides.
    lines: tuple[str, ...] = ()

    @property
    def told(self) -> list[str]:
        lines = self.lines or (f"STACK SIZE: {self.count}/20",)
        return [
            self.name.upper(),
            *lines,
            "SHIFT CLICK TO UNSTACK",
            "RIGHT CLICK THIS ITEM THEN LEFT CLICK ANOTHER",
        ]


@functools.cache
def font(size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size)


def world() -> dict[str, tuple[float, float]]:
    """The things in the hideout, by the places of their names. The character begins at 0, 0."""
    return {
        "STASH": (-260.0, -160.0),
        "GUILD STASH": (-480.0, -250.0),
        "MAP DEVICE": (330.0, 120.0),
        "KIRAC, COMMANDER OF THE WATCH": (180.0, -280.0),
        "WAYPOINT": (1500.0, -500.0),
    }


class Hideout:
    """Gets its input as Quartz events, and is the desktop of the companion too."""

    def __init__(self) -> None:
        self.things = world()
        self.drops: dict[str, tuple[float, float]] = {}
        self.place, self.goal = (0.0, 0.0), None
        # What happens when the character arrives, and what else happens later.
        self.arrival: Callable[[], None] | None = None
        self.later: list[tuple[float, Callable[[], None]]] = []
        # Pixels in a second, and how long the game takes to answer.
        self.speed, self.delay = 1500.0, 0.05
        self.now = time.perf_counter()
        # What is open: the stash with one of its pages, the inventory, and what somebody offers to talk about.
        self.stash_open = self.bag_open = self.selling = False
        self.stash = "STASH"
        self.pages: dict[str, list[Item]] = {"Currency": [], "Map": [], "Dump": []}
        self.page = "Currency"
        self.bag: dict[int, Item] = {}
        self.talk: tuple[str, ...] = ()
        # Who can be hired, by the places of their names, and whose window is open. The names can be hidden by others.
        self.hirelings: dict[str, tuple[float, float]] = {}
        self.hired, self.nameless = "", False
        # Whose names the small map shows, by their places in the world.
        self.people: dict[str, tuple[float, float]] = {}
        # Whether the map of the world is open, since when the pointer rests, and what happens when the character has
        # travelled home.
        self.world_open, self.rests = False, 0.0
        # Whether the menu that Escape opens is there. The keyboard belongs to it, and only its CONTINUE shuts it.
        self.menu_open = False
        self.home: Callable[[], None] = lambda: setattr(self, "place", (0.0, 0.0))
        # What can be seen while another area loads: the old one, or nothing. The first takes so many seconds, and then
        # the second does.
        self.loading, self.lingers, self.english = "", 0.15, True
        # What the game refuses here, and says so in the chat.
        self.refusals: dict[str, str] = {}
        # Where typed letters go, and what was typed into the search field and sent to the chat.
        self.focus, self.draft, self.searched = "", "", ""
        self.sent: list[str] = []
        self.chat = ["#Stranger: SELLING ALL, visit my hideout"]
        self.life = "4,691/4,691"
        # Whether the names can be seen without Alt, and whether a click on one counts for what is below it.
        self.names_shown = self.names_clickable = True
        # So many clicks do nothing.
        self.deaf = 0
        self.pointer, self.held = (900.0, 940.0), set()
        # What the left button went down on.
        self.pressed = ""
        self.front = GAME
        # What was clicked, by its name, and every event.
        self.done: list[str] = []
        self.events: list[dict] = []
        self.captures = 0
        # The words of each picture that was taken, and the column beside the stash in it.
        self.words: dict[bytes, list[Word]] = {}
        self.columns: dict[bytes, list[Tab]] = {}

    # ---- companion.macos

    def front_app(self) -> tuple[int, str]:
        return self.front

    def bring_to_front(self, process: int) -> bool:
        if process != GAME[0]:
            return False
        self.front = GAME
        return True

    def capture(self, process: int, cursor: bool = True) -> SimpleNamespace:
        self.captures += 1
        self.advance()
        jpeg, words = self.draw(cursor)
        self.words[jpeg] = words
        self.columns[jpeg] = self.column() if self.stash_open else []
        pointer = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        return SimpleNamespace(jpeg=jpeg, pointer=pointer, frame=FRAME)

    # ---- Time

    def advance(self) -> None:
        """Lets everything happen that is due."""
        now = time.perf_counter()
        gone, self.now = now - self.now, now
        if self.goal:
            far = math.dist(self.place, self.goal)
            share = min(1, gone * self.speed / far) if far else 1
            self.place = tuple(
                a + (b - a) * share for a, b in zip(self.place, self.goal, strict=True)
            )
            if share == 1:
                self.goal, arrival, self.arrival = None, self.arrival, None
                if arrival:
                    self.soon(arrival)
        for due, action in [entry for entry in self.later if entry[0] <= now]:
            self.later.remove((due, action))
            action()

    def soon(self, action: Callable[[], None], seconds: float | None = None) -> None:
        wait = self.delay if seconds is None else seconds
        self.later.append((time.perf_counter() + wait, action))

    def travel(self, area: str, things: dict[str, tuple[float, float]]) -> None:
        """Brings the character into another area. The log of the game names that at once, but at first the old one is
        still to be seen, and then nothing. Only when the character is there the log says so.
        """
        state = self.journal.state
        state.area_id, state.area_name, self.loading = area, "", "old"

        def arrive() -> None:
            self.things, self.place, self.goal = things, (0.0, 0.0), None
            # A game in another language says it in words that nobody here knows.
            state.area_name = readable(area) if self.english else ""
            self.loading = ""

        self.soon(lambda: setattr(self, "loading", "dark"), self.lingers)
        self.soon(arrive, 2 * self.lingers)

    def walk(
        self, to: tuple[float, float], near: float, arrival: Callable[[], None] | None
    ) -> None:
        far = math.dist(self.place, to)
        share = max(0, 1 - near / far) if far else 0
        self.goal = tuple(
            a + (b - a) * share for a, b in zip(self.place, to, strict=True)
        )
        self.arrival = arrival

    # ---- What companion.control uses of Quartz. Every constant is its own name.

    def __getattr__(self, name: str) -> str:
        if name.startswith("kCG"):
            return name.removeprefix("kCGEvent")
        raise AttributeError(name)

    def CGEventCreateKeyboardEvent(self, source, code: int, down: bool) -> dict:
        return {"kind": "KeyDown" if down else "KeyUp", "code": code}

    def CGEventKeyboardSetUnicodeString(self, event: dict, length: int, text) -> None:
        event["text"] = text

    def CGEventCreateMouseEvent(self, source, kind: str, at, button) -> dict:
        return {"kind": kind, "at": at}

    def CGEventCreateScrollWheelEvent(self, source, unit, wheels, amount) -> dict:
        return {"kind": "Scroll", "amount": amount}

    def CGEventSetFlags(self, event: dict, flags: int) -> None:
        event["flags"] = flags

    def CGEventSetIntegerValueField(self, event: dict, field: str, value: int) -> None:
        event[field] = value

    def CGEventPost(self, tap: str, event: dict) -> None:
        self.advance()
        self.events.append(event)
        kind, code = event["kind"], event.get("code")
        if "at" in event:
            self.pointer = event["at"][0] - FRAME[0], event["at"][1] - FRAME[1]
            self.rests = time.perf_counter()
            if kind == "LeftMouseDown":
                self.pressed = self.target()
            elif kind == "LeftMouseUp":
                self.click(LEFT_CTRL in self.held)
        elif "text" in event:
            # Typed letters go to the window in front, which need not be the game.
            if kind == "KeyDown" and self.focus and self.front == GAME:
                self.draft += event["text"]
        elif kind == "KeyDown":
            self.held.add(code)
            self.press(KEYS.get(code, ""))
        elif kind == "KeyUp":
            self.held.discard(code)

    # ---- Input

    def press(self, key: str) -> None:
        if self.loading or self.front != GAME or self.menu_open:
            # The letters that come after it are keys then. A key for another window, or for the menu, opens no chat.
            return
        if key in ("enter", "return"):
            if self.focus == "chat":
                self.sent.append(self.draft)
                if refused := self.refusals.get(self.draft):
                    self.chat.append(refused)
                elif self.draft == "/hideout":
                    self.home()
                self.focus = ""
            else:
                self.focus = "chat"
            self.draft = ""
        elif self.focus:
            return
        elif key == "i":
            self.bag_open = not self.bag_open
        elif key == "space":
            self.stash_open = self.bag_open = self.selling = self.world_open = False
            self.talk, self.hired = (), ""

    def click(self, ctrl: bool) -> None:
        if self.loading or self.front != GAME:
            return
        if self.menu_open:
            self.done.append(self.pressed)
            if self.pressed == "CONTINUE":
                self.menu_open = False
            return
        if self.deaf:
            self.deaf -= 1
            return
        if self.focus == "search":
            self.searched, self.focus = self.draft, ""
        # Only what the button went down on is meant. From the ground the pointer leads the character.
        (x, y), name = self.pointer, self.pressed
        self.done.append(name)
        if name in self.pages:
            self.soon(lambda: setattr(self, "page", name))
        elif name == "search":
            self.focus, self.draft = "search", self.searched
        elif name.startswith("cell "):
            index = int(name.split()[1])
            if ctrl and self.stash_open and index in self.bag:
                self.pages[self.page].append(self.bag.pop(index))
        elif name in self.talk:
            self.talk = ()
            if name == "Sell Items":
                self.soon(self.sell)
        elif name in self.drops:
            item = Item(name.title())

            def take() -> None:
                del self.drops[name]
                free = min(set(range(COLUMNS * ROWS)) - set(self.bag))
                self.bag[free] = item

            self.walk(self.drops[name], 0, take)
        elif name in self.things:
            place = self.things[name]
            self.walk((place[0], place[1] + BODY), NEAR, lambda: self.open(name))
        elif name in self.hirelings:
            self.walk(self.hirelings[name], NEAR, lambda: self.open(name))
        elif name.endswith("your Hideout"):
            self.world_open = False
            self.soon(self.home)
        elif name == "ground":
            to = self.place[0] + x - CENTRE[0], self.place[1] + y - CENTRE[1]
            self.walk(to, 0, None)

    def open(self, name: str) -> None:
        if name.endswith("STASH"):
            self.stash, self.stash_open, self.bag_open = name, True, True
        elif name.startswith("KIRAC"):
            self.talk = ("Kirac, Commander of the Watch", "Sell Items", "Goodbye")
        elif name == "WAYPOINT":
            self.world_open = True
        elif name in self.hirelings:
            self.hired, self.bag_open = name, True

    def sell(self) -> None:
        self.selling = self.bag_open = True

    def target(self) -> str:
        """What the pointer is on, by its name."""
        x, y = self.pointer
        if self.menu_open:
            for line, name in enumerate(MENU):
                if abs(x - CENTRE[0]) < 180 and abs(y - 400 - 50 * line) < 20:
                    return name
            return "menu"
        if self.bag_open and x > WIDTH - PANEL:
            index = self.cell()
            return "inventory" if index is None else f"cell {index}"
        if self.stash_open and x < 710:
            for name, (a, b) in self.tabs().items():
                if abs(x - a) < 45 and abs(y - b) < 13:
                    return name
            for name, tab in zip(self.pages, self.column(), strict=True):
                if tab.left < x < tab.right and tab.top < y < tab.bottom:
                    return name
            left, top, right, bottom = SEARCH
            return "search" if left < x < right and top < y < bottom else "stash"
        if self.selling and x < PANEL:
            return "window"
        if self.world_open:
            across, icons = ICONS
            for down, said in icons.items():
                if abs(x - across) < 15 and abs(y - down) < 15:
                    return said
            return "world"
        if self.hired and 380 < x < 800:
            return "somebody"
        for line, words in enumerate(self.talk):
            if abs(x - CENTRE[0]) < 120 and abs(y - 200 - 30 * line) < 14:
                return words
        for name, (a, b) in self.shown().items():
            half = font(17).getlength(name) / 2 + 6
            if self.names_clickable and abs(x - a) < half and abs(y - b) < 13:
                return name
            if name in self.things and abs(x - a) < 45 and abs(y - b - BODY) < 35:
                return name
            if name in self.hirelings and abs(x - a) < 45:
                if 0 < y - b < RANK + HIRED_BODY:
                    return name
        return "ground"

    def cell(self) -> int | None:
        """The cell of the inventory below the pointer."""
        column, row = (
            round((at - first) / pitch)
            for at, first, pitch in zip(self.pointer, BAG_CELL, BAG_PITCH, strict=True)
        )
        inside = 0 <= column < COLUMNS and 0 <= row < ROWS
        return column * ROWS + row if inside else None

    # ---- The picture

    def tabs(self) -> dict[str, tuple[float, float]]:
        """The tabs on top of the stash. There is only room for some of them."""
        return {
            name: (70 + 95 * number, 128)
            for number, name in enumerate(list(self.pages)[:6])
        }

    def column(self) -> list[Tab]:
        """The names of all pages, in the column beside the stash. Those with a stroke behind them have the name of
        another one."""
        left, right, top, high = COLUMN
        return [
            Tab(
                name.rstrip("'"),
                left,
                top + number * high,
                right,
                top + (number + 1) * high,
                name == self.page,
            )
            for number, name in enumerate(self.pages)
        ]

    def shown(self) -> dict[str, tuple[float, float]]:
        """The names in the world, and where they are on the screen."""
        here = {
            name: (CENTRE[0] + x - self.place[0], CENTRE[1] + y - self.place[1])
            for name, (x, y) in {
                **self.things,
                **self.drops,
                **self.hirelings,
            }.items()
        }
        return {
            name: (x, y)
            for name, (x, y) in here.items()
            if 40 < x < WIDTH - 40 and BAR + 20 < y < 790
        }

    def draw(self, cursor: bool) -> tuple[bytes, list[Word]]:
        image = Image.new("RGB", (WIDTH, HEIGHT), (38, 36, 32))
        pen, words = ImageDraw.Draw(image), []
        if self.loading == "dark":
            output = io.BytesIO()
            image.save(output, "JPEG", quality=92)
            return output.getvalue(), words

        def write(x, y, text, size=17, ink=WHITE, anchor="mm") -> None:
            box = pen.textbbox((x, y), text, font(size), anchor)
            pen.text((x, y), text, ink, font(size), anchor)
            words.append(Word(text, *box))

        for name, (x, y) in self.shown().items():
            pen.ellipse((x - 40, y + 40, x + 40, y + 100), "#4a4238")
        named = self.names_shown or LEFT_ALT in self.held
        for name, (x, y) in self.shown().items() if named else ():
            if name in self.hirelings:
                if not self.nameless:
                    write(x, y, name)
                    write(x, y + RANK, "Combatant")
                continue
            half = font(17).getlength(name) / 2 + 6
            pen.rectangle((x - half, y - 13, x + half, y + 13), "black")
            write(x, y, name)
        for line, text in enumerate(self.talk):
            if not line:
                pen.rectangle((700, 170, 1028, 290), "black", GOLD)
            write(CENTRE[0], 200 + 30 * line, text, 18, GOLD)
        for line, text in enumerate(self.chat):
            write(20, 620 + 20 * line, text, 14, GREY, "lm")
        if self.focus == "chat" and self.draft:
            # What stands in the chat's input line, above the life globe.
            write(20, 760, self.draft, 14, WHITE, "lm")
        write(20, 745, f"Life {self.life}", 14, anchor="lm")
        write(WIDTH - 230, 150, "Alva", 14)
        for name, (x, y) in self.people.items():
            # Everybody has an icon there, and the name stands above it.
            across, down = (
                HEIGHT * middle + (at - here) * places.SCALE
                for middle, at, here in zip(
                    (-places.CHARACTER[0], places.CHARACTER[1]),
                    (x, y),
                    self.place,
                    strict=True,
                )
            )
            x, y = WIDTH + across, down - HEIGHT * places.ABOVE_ICON
            if WIDTH - 260 < x < WIDTH - 10 and 10 < y < 260:
                write(x, y, name, 10)
        if self.stash_open:
            pen.rectangle((0, BAR, PANEL, 870), "#14120f")
            write(305, 90, self.stash, 22, GOLD)
            for name, (x, y) in self.tabs().items():
                pen.rectangle((x - 44, y - 12, x + 44, y + 12), "#584018")
                write(x, y, name, 15, WHITE if name == self.page else GOLD)
            self.draw_column(pen, write)
            self.draw_page(image, write)
            write(110, 839, "Highlight Items", 14)
            pen.rectangle(SEARCH, "#30302c")
            text = self.draft if self.focus == "search" else self.searched
            write(182, 839, text or "Type keywords here...", 14, GREY, "lm")
        if self.selling:
            pen.rectangle((0, BAR, PANEL, 870), "#14120f")
            write(305, 90, "SELL ITEMS", 22, GOLD)
            write(200, 800, "ACCEPT", 18, GOLD)
            write(400, 800, "CANCEL", 18, GOLD)
        if self.world_open:
            pen.rectangle((0, BAR, 616, 870), "#14120f")
            write(308, 63, "WORLD", 22, GOLD)
            across, icons = ICONS
            for down in icons:
                pen.ellipse((across - 12, down - 12, across + 12, down + 12), GOLD)
            if time.perf_counter() - self.rests > self.delay:
                if (said := self.target()) in icons.values():
                    write(self.pointer[0], self.pointer[1] - 30, said, 15)
        if self.hired:
            pen.rectangle((380, BAR, 800, 870), "#14120f")
            for x, y, text in (
                (590, 60, self.hired),
                (480, 90, "Combatant"),
                (590, 90, "Lvl 68"),
                (710, 90, "Str / Dex"),
                (530, 180, "Defence"),
                (650, 180, "Passive Stats"),
                (510, 820, "INVITE"),
                (640, 820, "DISMISS"),
            ):
                write(x, y, text, 15)
        if self.menu_open:
            pen.rectangle((560, 340, 1168, 620), "black", GOLD)
            for line, name in enumerate(MENU):
                write(CENTRE[0], 400 + 50 * line, name, 18, GOLD)
        self.draw_more(image, words, write)
        if self.bag_open:
            self.draw_bag(pen, write)
        self.explain(image, words, write)
        pen.rectangle((0, 0, WIDTH, BAR), "#d8d8d8")
        write(WIDTH / 2, BAR / 2, "Path of Exile", 13, "#202020")
        if cursor:
            x, y = self.pointer
            pen.polygon(((x, y), (x, y + 30), (x + 20, y + 22)), "white")
        output = io.BytesIO()
        image.save(output, "JPEG", quality=92)
        return output.getvalue(), words

    def draw_page(self, image: Image.Image, write) -> None:
        """What lies in the page of the stash that is open."""
        pen = ImageDraw.Draw(image)
        for index in range(len(self.pages[self.page])):
            self.draw_item(pen, 45 + 47 * (index // 12), 190 + 47 * (index % 12))

    def draw_more(self, image: Image.Image, words: list[Word], write) -> None:
        """What else is open. `words` are those that were written so far."""

    def explain(self, image: Image.Image, words: list[Word], write) -> None:
        """What the game says about the item below the pointer."""
        index = self.cell() if self.bag_open else None
        if index not in self.bag:
            return
        told = self.bag[index].told
        x, y = min(self.pointer[0], WIDTH - 230), self.pointer[1] - 50
        ImageDraw.Draw(image).rectangle(
            (x - 225, y - 26 * len(told), x + 225, y + 14), "black", GOLD
        )
        for line, text in enumerate(reversed(told)):
            write(x, y - 26 * line, text, 17)

    def draw_column(self, pen: ImageDraw.ImageDraw, write) -> None:
        """A frame, a dark strip with an arrow beside the page that is open, and a row for each page with an icon."""
        rows = self.column()
        frame = 599, rows[0].top - 3, rows[0].right + 3, rows[-1].bottom + 3
        pen.rectangle(frame, "#040404", "#70503a", 3)
        for number, row in enumerate(rows):
            ground = GROUNDS[number % len(GROUNDS)]
            y = (row.top + row.bottom) / 2
            pen.rectangle((row.left, row.top, row.right, row.bottom), ground)
            x, start = row.left + 7, row.left + 20
            if ground == GROUNDS[-1]:
                # The tabs that cost nothing have neither a colour nor an icon.
                start = row.left + 4
            else:
                pen.polygon(((x - 6, y), (x, y - 6), (x + 6, y), (x, y + 6)), "#9fd0e0")
            ink = "#6a6a6a" if ground == GROUNDS[0] else GOLD
            write(start, y, row.text, 14, ink, "lm")
            if row.chosen:
                pen.polygon(((604, y - 6), (619, y), (604, y + 6)), "#a06850")

    def draw_bag(self, pen: ImageDraw.ImageDraw, write) -> None:
        pen.rectangle((WIDTH - PANEL, BAR, WIDTH, 870), "#14120f")
        write(WIDTH - 305, 90, "INVENTORY", 22, GOLD)
        left, top, right, bottom = BAG_FRAME
        pen.rectangle(BAG_FRAME, outline=(150, 140, 130), width=2)
        inner = left + 8, top + 8, right - 8, bottom - 8
        pen.rectangle(inner, outline=(120, 115, 110), width=2)
        for index in range(COLUMNS * ROWS):
            x = BAG_CELL[0] + BAG_PITCH[0] * (index // ROWS)
            y = BAG_CELL[1] + BAG_PITCH[1] * (index % ROWS)
            pen.rectangle((x - 22, y - 22, x + 22, y + 22), None, (90, 78, 60), 2)
            if index in self.bag:
                self.draw_item(pen, x, y, self.bag[index].name)

    def draw_item(self, pen, x: float, y: float, name: str = "") -> None:
        """An icon. Another item has another colour."""
        dice = random.Random(name)
        ink = tuple(dice.randrange(60, 200) for _ in range(3))
        pen.rectangle((x - 17, y - 17, x + 17, y + 17), ink)
        pen.polygon(((x, y - 17), (x + 17, y), (x - 8, y + 17)), "wheat")


def plugged_in(game, monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Puts a stand-in where the companion looks for the game, and gives it back."""
    monkeypatch.setattr(control, "WINDOWS", False)
    monkeypatch.setitem(sys.modules, "Quartz", game)
    monkeypatch.setattr("companion.landmarks.FOLDER", tmp_path / "landmarks")
    monkeypatch.setattr("companion.looks.FOLDER", tmp_path / "looks")
    monkeypatch.setattr("companion.icons.FOLDER", tmp_path / "icons")
    monkeypatch.setattr("companion.places.FILE", tmp_path / "places.json")
    monkeypatch.setattr(play, "ROUNDS", tmp_path / "rounds.jsonl")
    monkeypatch.setattr(wander, "PICTURE", tmp_path / "chart.png")
    # The stand-in answers at once, so nobody has to wait as long as for the game.
    for name, seconds in {
        "PATIENCE": 0.5,
        "ARRIVED": 0.25,
        "LONGEST_WAIT": 1.5,
        "ALL_AT_ONCE": 0.3,
        "SOON": 0.1,
        "QUICK": 0.2,
        "DESCRIBED": 0.02,
        "LOOK_FOR_IT": 0.02,
    }.items():
        monkeypatch.setattr(play, name, seconds)
    for name, seconds in {
        "LABEL_DELAY": 0.06,
        "STEP_DELAY": 0.12,
        "EXPLAINED": 0.3,
        "PORTAL_WAIT": 0.5,
        "COMMAND_WAIT": 0.8,
        "LEAVE_WAIT": 2.0,
        "LOAD_WAIT": 3.0,
    }.items():
        for module in (navigation, wander):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, seconds)
    monkeypatch.setattr(control, "HOVER_S", 0.01)
    monkeypatch.setattr(control, "HOLD_S", 0.01)
    return game


def small_map(game: Hideout, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reads the names on the small map of the stand-in without a model that reads."""

    def corner(jpeg: bytes) -> list[Word]:
        side = HEIGHT * scene.MAP_WIDTH
        larger = places.READ_SIDE / side
        return [
            Word(
                word.text,
                (word.left - WIDTH + side) * larger,
                word.top * larger,
                (word.right - WIDTH + side) * larger,
                word.bottom * larger,
            )
            for word in game.words[jpeg]
            if word.left > WIDTH - side and word.bottom < side
        ]

    monkeypatch.setattr(places, "corner", corner)


def eyes(game: Hideout, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reads the pictures of the stand-in without a model that reads."""

    def opened(jpeg: bytes) -> Image.Image:
        image = Image.open(io.BytesIO(jpeg)).convert("RGB")
        image.words, image.column = game.words[jpeg], game.columns[jpeg]
        return image

    small_map(game, monkeypatch)
    monkeypatch.setattr(play, "_open", opened)
    monkeypatch.setattr(scene, "words_of", lambda image: getattr(image, "words", ()))
    monkeypatch.setattr(scene, "column_of", lambda image, words: image.column)
