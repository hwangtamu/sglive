"""A map with monsters in it, for a character that helps a mercenary to fight.

The mercenary follows the character, and hurts what is close, but only while the character is linked to them and has
hit something not long ago. Monsters come closer and bite. `view` shows nothing but the bars over the heads, the slots
of the skills and the signs of the effects.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from types import SimpleNamespace

import numpy as np

from companion import duels, fates, places
from companion.chart import MIDDLE
from companion.clearing import (
    ABOVE,
    ORB_BELOW,
    OWN_BAR,
    SIGN_SIZES,
    SLOT_DOWN,
    SLOT_HALF,
    SLOTS,
)
from companion.ocr import Word
from PIL import Image, ImageDraw
from tests.hideout import FRAME, HEIGHT, WIDTH
from tests.wilds import (
    UNIT,
    Land,
    Place,
    Wilds,
    _bowl,
    _coin,
    _crystals,
    _heap,
    _pot,
)

WIDE = WIDTH / HEIGHT
RED, GREEN, SHIELD = (165, 32, 28), (70, 162, 87), (153, 205, 187)
LOST, EDGE = (50, 26, 17), (26, 14, 10)
# How far a hit of the character reaches, how far those of the mercenary do, and from where monsters bite.
HITS, HELPS, BITES, WAKES = 0.15 * UNIT, 0.7 * UNIT, 0.2 * UNIT, 0.7 * UNIT


class Monster(SimpleNamespace):
    """Somebody at a place, with so much life left, and so strong a bite in a second. The mercenary takes a second for
    each point of `life`."""

    def __init__(self, at: Place, life=1.0, bite=0.0, **more) -> None:
        super().__init__(at=at, life=life, left=1.0, bite=bite, moves=True)
        self.__dict__.update(more)


class Prisoner(SimpleNamespace):
    """A monster that essences hold. It takes three clicks, and then it fights with those around it."""

    def __init__(self, at: Place, *names: str, **more) -> None:
        super().__init__(at=at, names=list(names), clicks=0, corrupted=False)
        # What a Vaal Orb does: it adds these names, or it lets the monster out.
        self.becomes: list[str] | None = None
        self.life, self.bite = 1.0, 0.0
        self.__dict__.update(more)


# What the game shows when the character has died, and how far down.
GRAVE = {
    "You have died!": 0.215,
    "RESURRECT IN TOWN": 0.257,
    "RESURRECT AT CHECKPOINT": 0.294,
}


class Battle(Wilds):
    def __init__(
        self, lands: Mapping[str, Land], area: str, *monsters: Monster
    ) -> None:
        self.monsters, self.killed = list(monsters), 0
        # Where the mercenary is, whether the character is linked to them, how often a try works, and a pet that
        # nobody can be linked to.
        self.mercenary: Place | None = None
        self.linked, self.mana, self.pet = False, True, False
        self.links = self.jumps = 0
        # How far to the right the sign of the link is. The more effects there are, the farther.
        self.sign_at = 300
        # Whether the right button is held, when it has hit at last, and the shield of the character.
        self.right, self.hit, self.shield, self.bitten = False, -math.inf, 1.0, 0.0
        self.lowest = 1.0
        self.prisoners: list[Prisoner] = []
        # The shrines that nobody has taken yet with their names, the names of the others, and how many clicks miss.
        self.shrines: dict[Place, str] = {}
        self.taken: list[str] = []
        self.misses = 0
        # Whether nothing hurts the monsters while there is a shrine.
        self.guarded = False
        # How many Vaal Orbs the player has, and how many were used.
        self.vaal_orbs = self.vaal_orbs_used = 0
        # The cauldrons with the cards that each offers, those that the player has, those that lie where they are
        # invoked, which window is open, for which cauldron, and which card was clicked in it.
        self.pots: dict[Place, list[tuple[str, tuple[fates.Reward, ...]]]] = {}
        self.own, self.placed, self.window = [], [], ""
        # How many cauldrons the game says there are in the map.
        self.cauldrons = 0
        # Whether nothing is written over them while there are monsters around.
        self.guards_pots = False
        self.pot, self.picked = None, None
        # Where the witch is in the room of the boss, who waits there, and what was invoked.
        self.witch: Place | None = None
        self.guards: list[Monster] = []
        # How many clicks on the witch do nothing, for how long nothing is written over her after one of those, until
        # when that is, and who comes once she has invoked something.
        self.deaf, self.silence, self.silent_until = 0, 0.0, 0.0
        self.comes: list[Monster] = []
        self.invoked: list[str] | None = None
        # Whether the character is dead, and what was clicked then. A link reaches so far.
        self.dead, self.risen, self.reaches = False, [], math.inf
        # Where a mercenary waits to be challenged and what is in the rucksack, whether the window is open and whether
        # a thing can be chosen in it, whether there is gold enough, and how strong they are.
        self.rival: Place | None = None
        self.rucksack = ["Orb of Scouring", "Orb of Alchemy", "Abyss Thread"]
        self.offer, self.gold, self.strength = "", 10000, 1.5
        self.names = "Somebody, the Untested", "Ripper"
        # The wager as it is written, which thing was chosen, when the fight begins, and who they are in it. Then when
        # they were beaten, where a heap of gold lies, and which of the other buttons were clicked.
        self.wager = "3,302"
        self.chosen: str | None = None
        self.fight_at, self.enemy = math.inf, None
        self.beaten_at, self.heap = -math.inf, None
        self.regretted: list[str] = []
        # Whether something that the game says about what is below the pointer covers the small map, until the pointer
        # is somewhere else, and how often Tab was pressed.
        self.covered, self.tabs_pressed = False, 0
        # How many more times nothing can be read of what the game says, after the first click on a monster.
        self.unreadable = 0
        super().__init__(lands, area)
        self.follow(self.place)
        self.picture = np.random.default_rng(3).integers(0, 255, (12, 12, 3), np.uint8)

    def follow(self, to: Place) -> None:
        self.mercenary = to[0] - 0.2 * UNIT, to[1] + 0.1 * UNIT

    # ---- Time

    def advance(self) -> None:
        before = self.now
        super().advance()
        gone = min(0.3, max(0.0, self.now - before))
        if self.right:
            across, down = self.pointed()
            if math.hypot(across, down) * UNIT > HITS:
                self.go(across, down, gone * self.pace)
        if self.mercenary:
            self.follow(self.place)
        if self.now >= self.fight_at:
            self.fight_at = math.inf
            self.enemy = Monster(self.rival, life=self.strength)
            self.monsters.append(self.enemy)
            self.rival = None
        near = [one for one in self.monsters if self.off(one.at) < WAKES]
        for one in near:
            if one.moves and self.off(one.at) > BITES:
                share = min(1.0, 0.5 * UNIT * gone / self.off(one.at))
                step = (
                    a + (b - a) * share for a, b in zip(one.at, self.place, strict=True)
                )
                one.at = tuple(step)
            if self.right and self.off(one.at) < 0.3 * UNIT:
                self.hit = self.now
            if self.off(one.at) <= BITES * 1.3 and one.bite:
                self.shield, self.bitten = self.shield - one.bite * gone, self.now
        helped = self.linked and self.mercenary and self.now - self.hit < 4
        helped = helped and not (self.guarded and self.shrines)
        for one in near if helped else ():
            if self.off(one.at) < HELPS:
                one.left -= gone / one.life
        alive = [one for one in self.monsters if one.left > 0]
        self.killed += len(self.monsters) - len(alive)
        if self.enemy and self.enemy.left <= 0:
            self.enemy, self.beaten_at = None, self.now
        self.monsters = alive
        if self.now - self.bitten > 0.5:
            self.shield += 0.5 * gone
        self.shield = min(1.0, max(0.0, self.shield))
        self.lowest = min(self.lowest, self.shield)
        if self.sent and self.sent[-1] == "/remaining":
            self.sent.append("")
            self.chat.append(f"{len(self.monsters)} monsters remain.")

    def off(self, at: Place) -> float:
        return math.dist(at, self.place)

    # ---- Input

    def CGEventPost(self, tap: str, event: dict) -> None:
        super().CGEventPost(tap, event)
        if event["kind"] == "RightMouseDown":
            self.right, self.goal, self.stopped = True, None, self.clock()
        elif event["kind"] == "LeftMouseDown":
            self.leading = (
                self.leading and self.pointed_at() is None and self.shrine_at() is None
            )
        elif event["kind"] == "RightMouseUp" and self.right:
            self.right = False
            if self.stopped is not None:
                self.ahead, self.stopped = self.stopped - time.perf_counter(), None

    def shrine_at(self) -> Place | None:
        """The place of the shrine below the pointer."""
        for at in self.shrines:
            x, y = self.foot(at)
            aside = (self.pointer[0] / WIDTH - x) * WIDE, self.pointer[1] / HEIGHT - y
            if abs(aside[0]) < 0.05 and -0.13 < aside[1] < -0.02:
                return at
        return None

    def pointed_at(self) -> Prisoner | None:
        """The one below the pointer."""
        for one in self.prisoners:
            x, y = self.foot(one.at)
            aside = (self.pointer[0] / WIDTH - x) * WIDE, self.pointer[1] / HEIGHT - y
            if abs(aside[0]) < 0.05 and -0.15 < aside[1] < -0.01:
                return one
        return None

    def enter(self, area: str, at: str = "S") -> None:
        if area != "arena":
            super().enter(area, at)
            return
        # The room of a boss is a part of the same area.
        self.land = self.lands[area]
        self.place, self.goal, self.leading = self.land.inside("S"), None, False
        self.land.uncover(self.place)
        self.monsters, self.loaded = self.guards, self.clock() + 0.3

    # ---- The mercenary who can be challenged

    def cells(self) -> list[tuple[str, float, float]]:
        button = 0.402, 0.82
        cells = duels.rucksack(button, WIDE)
        return [(what, *at) for what, at in zip(self.rucksack, cells, strict=False)]

    def cell_at(self) -> str | None:
        x, y = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        for what, left, top in self.cells() if self.offer else ():
            if abs(x - left) * WIDE < 0.02 and abs(y - top) < 0.02:
                return what
        return None

    def rival_at(self) -> bool:
        """Whether the pointer is on the mercenary."""
        if self.rival is None:
            return False
        x, y = self.foot(self.rival)
        aside = (self.pointer[0] / WIDTH - x) * WIDE, self.pointer[1] / HEIGHT - y
        return abs(aside[0]) < 0.05 and -0.18 < aside[1] < -0.02

    def click_offer(self) -> None:
        x, y = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        if abs(y - 0.82) < 0.02:
            if abs(x - 0.402) < 0.03:
                if self.offer == "open" and self.gold >= duels.number(self.wager):
                    self.offer = "choose"
                else:
                    self.offer = "open"
            elif 0.44 < x < 0.62:
                self.regretted.append("rematch" if x < 0.52 else "hire")
        elif self.offer == "choose" and (what := self.cell_at()):
            self.chosen, self.offer = what, ""
            self.gold -= duels.number(self.wager)
            self.fight_at = self.clock() + 3

    # ---- The windows of the league

    def pots_here(self) -> list[Place]:
        return [] if self.land is self.lands.get("arena") else list(self.pots)

    def cards(self) -> list[tuple[str, tuple, float, float, str]]:
        """The cards that are shown, where their names are, and in which row."""
        down = 0.486 if self.window == "choose" else 0.535
        rows = [("own", self.own, down + 0.1)]
        if self.window == "choose":
            rows.append(("offered", self.pots[self.pot], down - 0.335))
        return [
            (*card, 0.5 + (2 * n - len(those) + 1) * fates.HALF_CARD / WIDE, y, row)
            for row, those, y in rows
            for n, card in enumerate(those)
            if card not in self.placed
        ]

    def discs(self) -> list[tuple[fates.Reward, float, float]]:
        spread = {1: (0,), 2: (-1, 1), 3: (-2, 0, 2)}
        return [
            (reward, x + step * fates.ICON / WIDE, y + fates.ICONS)
            for _, brings, x, y, _ in self.cards()
            for reward, step in zip(brings, spread[len(brings)], strict=True)
        ]

    def click_window(self) -> None:
        x, y = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        button = 0.486 if self.window == "choose" else 0.535
        if abs(x - 0.5) * WIDE < 0.06 and abs(y - button) < 0.02:
            if self.window == "invoke":
                self.invoked, self.window = [name for name, _ in self.placed], ""
                self.monsters += self.comes
            elif self.picked:
                self.own.append(self.picked)
                del self.pots[self.pot]
                self.window = ""
            return
        for name, brings, left, top, row in self.cards():
            if abs(x - left) * WIDE < 0.05 and 0 < y - top < 0.25:
                if self.window == "invoke":
                    self.placed.append((name, brings))
                elif row == "offered":
                    self.picked = name, brings

    def shown(self) -> dict[str, tuple[float, float]]:
        names = super().shown() if not self.window else {}
        signs = [("SELECT A FATE", at) for at in self.pots_here() if not self.window]
        if self.witch and self.invoked is None and self.land is self.lands.get("arena"):
            silent = self.window or self.clock() < self.silent_until
            signs += [("INVOKE FATES", self.witch)] * (not silent)
        if self.guards_pots:
            signs = [
                (name, at)
                for name, at in signs
                if name != "SELECT A FATE"
                or all(math.dist(one.at, at) > 1.2 * UNIT for one in self.monsters)
            ]
        if self.rival and self.fight_at == math.inf and not self.offer:
            x, y = self.foot(self.rival)
            if self.off(self.rival) < 0.6 * UNIT and self.clock() >= self.loaded:
                name, kind = self.names
                names[name] = x * WIDTH, (y - 0.2) * HEIGHT
                names[kind] = x * WIDTH, (y - 0.168) * HEIGHT
        for name, at in signs:
            if self.off(at) < 0.8 * UNIT and self.clock() >= self.loaded:
                way = ((a - b) / UNIT for a, b in zip(at, self.place, strict=True))
                x, y = places.window(tuple(way), WIDE, places.ABOVE_GROUND)
                names[name] = x * WIDTH, y * HEIGHT
        return names

    def draw_more(self, image: Image.Image, words, write) -> None:
        super().draw_more(image, words, write)
        if self.dead:
            for name, down in GRAVE.items():
                write(WIDTH / 2, down * HEIGHT, name)
        if self.offer:
            first = "TAKE ITEM" if self.offer == "open" else "CANCEL"
            for what, x, y in (
                ("Somebody, the Untested", 0.494, 0.079),
                ("Should Recruit", 0.584, 0.197),
                (f"Wager: {self.wager}", 0.397, 0.201),
                (first, 0.402, 0.82),
                ("REMATCH", 0.475, 0.82),
                ("HIRE", 0.589, 0.82),
            ):
                write(x * WIDTH, y * HEIGHT, what)
        if not self.window:
            return
        down = 0.486 if self.window == "choose" else 0.535
        title = "Fates" if self.window == "choose" else "Invoke Fates"
        write(WIDTH / 2, 0.06 * HEIGHT, title)
        write(WIDTH / 2, down * HEIGHT, "CONFIRM")
        write(WIDTH / 2 - 0.13 * HEIGHT, down * HEIGHT, f"{len(self.own)}/3")
        for name, _, x, y, _ in self.cards():
            write(x * WIDTH, y * HEIGHT, name)

    def click(self, ctrl: bool) -> None:
        if self.dead:
            x, y = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
            for name, down in GRAVE.items():
                if abs(x - 0.5) < 0.05 and abs(y - down) < 0.015:
                    self.risen.append(name)
                    self.dead = False
                    self.home()
            return
        if self.window:
            self.click_window()
            return
        if self.offer:
            self.click_offer()
            return
        if self.rival_at() and self.fight_at == math.inf:
            self.offer, self.goal = "open", None
            return
        x, y = self.pointer
        for name, (a, b) in self.shown().items():
            if abs(x - a) < 60 and abs(y - b) < 14:
                if name == "SELECT A FATE":
                    self.pot = min(self.pots, key=self.off)
                    self.window, self.picked = "choose", None
                    return
                if name == "INVOKE FATES" and self.deaf:
                    self.deaf -= 1
                    self.silent_until = self.clock() + self.silence
                    return
                if name == "INVOKE FATES":
                    self.window, self.placed = "invoke", []
                    return
        if self.vaal_orbs and (one := self.orb_at()):
            self.vaal_orbs -= 1
            self.vaal_orbs_used += 1
            one.corrupted = True
            if one.becomes is None:
                self.let_out(one)
            else:
                one.names = one.becomes
            return
        if at := self.shrine_at():
            self.misses -= 1
            if self.misses < 0:
                self.taken.append(self.shrines.pop(at))
            return
        one = self.pointed_at()
        if one is None:
            super().click(ctrl)
            return
        self.goal, self.arrival = None, None
        if self.off(one.at) > 0.25 * UNIT:
            share = 1 - 0.15 * UNIT / self.off(one.at)
            ends = zip(self.place, one.at, strict=True)
            self.goal = tuple(a + (b - a) * share for a, b in ends)
        one.clicks += 1
        if one.clicks == 3:
            self.let_out(one)

    def let_out(self, one: Prisoner) -> None:
        self.prisoners.remove(one)
        self.monsters.append(Monster(one.at, life=one.life, bite=one.bite))

    def orb(self, one: Prisoner) -> Place:
        """Where the picture of the Vaal Orb is: below what the game says about a monster."""
        x, y = self.foot(one.at)
        return x, y - 0.13 + ORB_BELOW

    def orb_at(self) -> Prisoner | None:
        """The monster whose picture of a Vaal Orb is below the pointer."""
        for one in self.prisoners:
            x, y = self.orb(one)
            aside = (self.pointer[0] / WIDTH - x) * WIDE, self.pointer[1] / HEIGHT - y
            if not one.corrupted and math.hypot(*aside) < 0.015:
                return one
        return None

    def press(self, key: str) -> None:
        if key == "w" and not self.focus:
            self.links += 1
            x, y = self.head(self.mercenary) if self.mercenary else (9.0, 9.0)
            pointer = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
            aside = abs(pointer[0] - x) * WIDE, pointer[1] - y
            near = self.mercenary and self.off(self.mercenary) < self.reaches * UNIT
            self.linked = (
                self.linked
                or near
                and self.mana
                and aside[0] < 0.05
                and 0 < aside[1] < 0.2
            )
        elif key == "space":
            self.window = self.offer = ""
        elif key == "tab":
            self.tabs_pressed += 1
        elif key == "q" and not self.focus:
            self.jumps += 1
            across, down = self.pointed()
            self.go(across, down, 0.3 * UNIT)
        super().press(key)

    # ---- The picture

    def foot(self, at: Place) -> Place:
        """Where somebody stands in the window."""
        way = tuple((a - b) / UNIT for a, b in zip(at, self.place, strict=True))
        return places.window(way, WIDE)

    def said(self) -> list[str]:
        """What the game says about the monster below the pointer."""
        one = self.pointed_at()
        if one is None:
            return []
        return [
            "BLOOD APE",
            "Leeches Life",
            *(name.upper() for name in one.names),
            "THE MONSTER IS IMPRISONED BY POWERFUL ESSENCES.",
        ]

    def read(self, image: Image.Image) -> list[Word]:
        across, high = (
            (b - a) * HEIGHT * fates.LARGER
            for a, b in (fates.COUNTER[::-1], fates.COUNTER_HIGH)
        )
        if math.dist(image.size, (across, high)) < 3 * fates.LARGER:
            # That is not there before the first card.
            here = self.own and self.cauldrons
            return (
                [Word(f"{len(self.own)}/{self.cauldrons}", 0, 0, 1, 1)] if here else []
            )
        if image.size == (round(0.2 * WIDTH), round(0.13 * HEIGHT)):
            shines = 0 <= self.clock() - self.beaten_at < 3
            return [Word("+4,292 Gold", 0, 0, 1, 1)] if shines else []
        if self.offer:
            lines = ["Should Recruit"]
            if what := self.cell_at():
                lines += [what.upper(), "STACK SIZE: 2/20", "USED FOR SOMETHING"]
            return [Word(line, 0, n, 1, n + 1) for n, line in enumerate(lines)]
        if self.unreadable and any(one.clicks for one in self.prisoners):
            self.unreadable -= 1
            return []
        # The name of a shrine is at the top of the window, in the middle.
        if at := self.shrine_at():
            top = image.size == (round(0.3 * WIDTH), round(0.08 * HEIGHT))
            return [Word(self.shrines[at], 0, 0, 1, 1)] if top else []
        if self.window:
            x, y = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
            for reward, left, top in self.discs():
                if math.hypot((x - left) * WIDE, y - top) < 0.015:
                    lines = [f"Empowered Monster will drop {reward.what}"]
                    if reward.needed > 1:
                        many = {2: "two", 3: "three"}[reward.needed]
                        lines.append(
                            f"To claim this reward, invoke {many} copies of it"
                        )
                    return [Word(line, 0, n, 1, n + 1) for n, line in enumerate(lines)]
            return []
        one = self.pointed_at()
        if one is None:
            return []
        # The last line stands a little above the middle of the monster.
        x, y = self.foot(one.at)
        left = max(0.0, self.pointer[0] - 0.45 * HEIGHT)
        x, y = x * WIDTH - left, (y - 0.13) * HEIGHT
        return [Word(line, x - 1, y - 1, x + 1, y + 1) for line in self.said()]

    def small_map(self) -> np.ndarray:
        if self.covered:
            aside = abs(self.pointer[0] / WIDTH - 0.5) + abs(
                self.pointer[1] / HEIGHT - 0.5
            )
            self.covered = aside > 0.05
        picture = super().small_map()
        if self.covered:
            picture[:] = 12
        if self.bag_open or self.window or self.large_map or self.clock() < self.loaded:
            return picture
        signs = [(one.at, _crystals) for one in self.prisoners]
        signs += [(at, _bowl) for at in self.shrines] + [
            (at, _pot) for at in self.pots_here()
        ]
        signs += [(self.rival, _coin)] * (self.rival is not None)
        signs += [(self.heap, _heap)] * (self.heap is not None)
        for at, sign in signs:
            x, y = (a - b + c for a, b, c in zip(at, self.place, MIDDLE, strict=True))
            if 60 < x < 340 and 50 < y < 330:
                sign(picture, round(x), round(y))
        return picture

    def head(self, at: Place) -> Place:
        """Where the bar of somebody is in the window."""
        way = tuple((a - b) / UNIT for a, b in zip(at, self.place, strict=True))
        return places.window(way, WIDE, ABOVE)

    def view(self, process: int) -> SimpleNamespace:
        self.skip(0.03 if self.stopped is not None else 0)
        self.advance()
        image = Image.new("RGB", (WIDTH, HEIGHT), (38, 46, 66))
        pen = ImageDraw.Draw(image)

        def bar(
            at: Place, wide: float, share: float, colour, shield: float = 0
        ) -> None:
            x, y = at[0] * WIDTH - wide * HEIGHT / 2, at[1] * HEIGHT - 0.0038 * HEIGHT
            w, h = round(wide * HEIGHT), round(0.0076 * HEIGHT)
            pen.rectangle((x - 2, y - 1, x + w + 2, y + h + 1), fill=EDGE)
            pen.rectangle((x, y, x + w, y + h), fill=LOST)
            pen.rectangle((x, y, x + w * share, y + h), fill=colour)
            if shield:
                pen.rectangle((x, y, x + w * shield, y + 1), fill=SHIELD)

        for one in self.prisoners:
            x, y = self.foot(one.at)
            x, y = x * WIDTH, y * HEIGHT
            pen.rectangle((x - 30, y - 110, x + 30, y - 10), fill=(75, 86, 150))
        one = self.pointed_at()
        if one and self.vaal_orbs and not one.corrupted:
            x, y = self.orb(one)
            x, y = x * WIDTH, y * HEIGHT
            pen.rectangle((x - 18, y - 18, x + 18, y + 18), fill=(20, 10, 8))
            pen.rectangle((x - 6, y - 6, x + 6, y + 6), fill=(220, 60, 30))
        if self.window:
            pen.rectangle((0, 0, WIDTH, HEIGHT), fill=(8, 10, 16))
            for _, x, y in self.discs():
                x, y = x * WIDTH, y * HEIGHT
                pen.ellipse((x - 14, y - 14, x + 14, y + 14), fill=(200, 170, 60))
        for one in self.monsters:
            bar(self.head(one.at), 0.0645, max(0.03, one.left), RED)
        if self.mercenary:
            bar(self.head(self.mercenary), 0.0645, 1, GREEN)
        if self.pet:
            bar(
                self.head((self.place[0] + 0.1 * UNIT, self.place[1])), 0.0645, 1, GREEN
            )
        if self.clock() >= self.loaded:
            bar((0.5, OWN_BAR), 0.0965, 1, GREEN, self.shield)
        side = round(2 * SLOT_HALF * HEIGHT)
        slot = Image.fromarray(self.picture).resize(
            (side, side), Image.Resampling.BICUBIC
        )
        x, y = WIDTH - SLOTS["w"] * HEIGHT, SLOT_DOWN * HEIGHT
        image.paste(slot, (round(x - side / 2), round(y - side / 2)))
        if self.linked:
            small = round(side * SIGN_SIZES[1])
            image.paste(
                slot.resize((small, small), Image.Resampling.BICUBIC),
                (self.sign_at, 12),
            )
        pointer = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        return SimpleNamespace(image=image, pointer=pointer, frame=FRAME)
