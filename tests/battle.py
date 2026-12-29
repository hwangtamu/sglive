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
from companion import places
from companion.clearing import ABOVE, OWN_BAR, SIGN_SIZES, SLOT_DOWN, SLOT_HALF, SLOTS
from PIL import Image, ImageDraw
from tests.hideout import FRAME, HEIGHT, WIDTH
from tests.wilds import UNIT, Land, Place, Wilds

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
        # Whether the right button is held, when it has hit at last, and the shield of the character.
        self.right, self.hit, self.shield, self.bitten = False, -math.inf, 1.0, 0.0
        self.lowest = 1.0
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
        for one in near if helped else ():
            if self.off(one.at) < HELPS:
                one.left -= gone / one.life
        alive = [one for one in self.monsters if one.left > 0]
        self.killed += len(self.monsters) - len(alive)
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
        elif event["kind"] == "RightMouseUp" and self.right:
            self.right = False
            if self.stopped is not None:
                self.ahead, self.stopped = self.stopped - time.perf_counter(), None

    def press(self, key: str) -> None:
        if key == "w" and not self.focus:
            self.links += 1
            x, y = self.head(self.mercenary) if self.mercenary else (9.0, 9.0)
            pointer = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
            aside = abs(pointer[0] - x) * WIDE, pointer[1] - y
            self.linked = (
                self.linked or self.mana and aside[0] < 0.05 and 0 < aside[1] < 0.2
            )
        elif key == "q" and not self.focus:
            self.jumps += 1
            across, down = self.pointed()
            self.go(across, down, 0.3 * UNIT)
        super().press(key)

    # ---- The picture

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
                slot.resize((small, small), Image.Resampling.BICUBIC), (300, 12)
            )
        pointer = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        return SimpleNamespace(image=image, pointer=pointer, frame=FRAME)
