"""A wilderness to walk in, with the small map of the game in the corner, and a character that follows the pointer while
the left button is held.

The areas are drawn with letters. What the character has seen is uncovered on the small map, and exits, the waypoint and
portals get their signs there. While the button is held only the looks at the small map take time, a tenth of a second
each, so that it does not matter how fast this computer is.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping

import cv2
import numpy as np
from companion import places
from companion.chart import BOWL, CRYSTALS, Drawn
from PIL import Image
from tests.hideout import BAR, HEIGHT, LEFT_ALT, WIDTH, Hideout, Item

# The small map as chart.py wants it, with the character at this place, and how many pixels of it are as long as the
# window is high.
SIDE, UNIT, MIDDLE = 390, 79.44, (200.06, 189.94)
# How far the character sees, in the same pixels, from how far away the small map shows a sign for the first time, and
# how far away that can be from then on. And how far from the character it can stand to each side.
SIGHT = round(1.22 * UNIT), round(0.98 * UNIT)
NOTICED, RANGE, HELD = 3.4 * UNIT, 5 * UNIT, 154
# How long and how high one letter of a plan is, and how much rock is around it all.
CELL, AROUND = 32, 300
# So far away from an exit the character comes in, and from so far away a thing is used.
INSIDE, NEAR = 0.45 * UNIT, 0.12 * UNIT
WALL, RIM, BORDER = (104, 108, 146), (39, 114, 153), (88, 105, 126)
HOME, HIDEOUT, SOMEBODY = "HideoutCoastal", "COASTAL HIDEOUT", "somebody"
TRIAL = "TRIAL OF ASCENDANCY"

Place = tuple[float, float]


class Land:
    """An area. A dot is ground and a blank is rock. A small x looks like ground, but nobody gets through there. Capital
    letters stand for things: W is the waypoint, D a door, T that of a trial, S where somebody comes in who does not
    come through an exit, and all others are exits. `leads` gives what is written on their plates, and the area behind
    them.
    """

    def __init__(self, name: str, plan: str, **leads: tuple[str, str]) -> None:
        self.name, self.leads = name, leads
        rows = plan.strip("\n").split("\n")
        rows = [row.ljust(max(map(len, rows))) for row in rows]
        self.ground = _mask(rows, lambda letter: letter != " ")
        self.solid = _mask(rows, lambda letter: letter in "xDT", soft=0)
        self.spots = {
            letter: (AROUND + (x + 0.5) * CELL, AROUND + (y + 0.5) * CELL)
            for y, row in enumerate(rows)
            for x, letter in enumerate(row)
            if letter.isupper()
        }
        self.line = cv2.morphologyEx(
            self.ground, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)
        )
        # The sign of an exit stands on the line around the ground.
        self.signs = {letter: self.edge(self.spots[letter]) for letter in leads}
        self.seen = np.zeros_like(self.ground)
        # What has had its sign on the small map.
        self.noticed: set[Place] = set()

    def edge(self, spot: Place) -> Place:
        rows, columns = np.nonzero(self.line)
        n = np.argmin((columns - spot[0]) ** 2 + (rows - spot[1]) ** 2)
        return float(columns[n]), float(rows[n])

    def inside(self, letter: str) -> Place:
        """Where somebody stands who has just come in there."""
        if letter not in self.signs:
            return self.spots.get(letter) or self.inside(next(iter(self.signs)))
        room = cv2.distanceTransform(self.ground, cv2.DIST_L2, 5)
        x, y = self.signs[letter]
        down, across = np.mgrid[0 : room.shape[0], 0 : room.shape[1]]
        room[np.hypot(across - x, down - y) > INSIDE] = 0
        y, x = np.unravel_index(np.argmax(room), room.shape)
        return float(x), float(y)

    def free(self, x: float, y: float) -> bool:
        at = round(y), round(x)
        return bool(self.ground[at] and not self.solid[at])

    def uncover(self, at: Place) -> None:
        cv2.ellipse(self.seen, tuple(map(round, at)), SIGHT, 0, 0, 360, 1, -1)


def _mask(rows: list[str], wanted: Callable[[str], bool], soft: int = 9) -> np.ndarray:
    cells = np.array([[wanted(letter) for letter in row] for row in rows], np.float32)
    mask = np.pad(np.kron(cells, np.ones((CELL, CELL), np.float32)), AROUND)
    if soft:
        mask = cv2.GaussianBlur(mask, (0, 0), soft)
    return (mask > 0.5).astype(np.uint8)


class Wilds(Hideout):
    def __init__(self, lands: Mapping[str, Land], area: str, at: str = "S") -> None:
        # How far the clock of the game is ahead, and what it shows while the button is held.
        self.ahead, self.stopped = 0.0, None
        self.log = None
        super().__init__()
        self.lands, self.people, self.things = lands, {}, {}
        # How fast the character walks, and how long it is until a look at the small map and until something is done.
        self.pace, self.ticks = 1.2 * UNIT, (0.07, 0.03)
        # Whether the character follows the pointer, and what the button went down on.
        self.leading, self.pressed = False, ""
        # A portal that was opened with a scroll, where that is not possible, and what is behind it.
        self.portal: Place | None = None
        self.no_portals: set[str] = set()
        self.behind = HOME
        # Whether the large map is shown in the place of the small one, whether the player has a small one at all, and
        # until when an area loads.
        self.large_map, self.has_map, self.loaded = False, True, 0.0
        # Whether somebody's name hides the sign of the character on the small map.
        self.beside_somebody = False
        # Where the small map shows a waypoint, and there is none.
        self.ghosts: list[Place] = []
        # Somebody whose name cannot be read, and what a click there brings up. While somebody talks nobody walks.
        self.somebody: Place | None = None
        self.answer: Callable[[], None] = lambda: None
        # The names that only Alt shows, and those that cannot be read.
        self.names_with_alt, self.unread = {"DOOR"}, set()
        self.home = lambda: self.enter(HOME)
        # The areas that the character has come into, how many looks at the small map there were, and what happens at
        # some of them.
        self.entered, self.looks = [], 0
        self.then: dict[int, Callable[[], None]] = {}
        self.noise = np.random.default_rng(5)
        # What shines through the small map, on ground of this colour.
        self.scenery, self.ground = _scenery(self.noise), (8.0, 12.0, 30.0)
        self.enter(area, at)
        self.loaded = 0.0

    def clock(self) -> float:
        if self.stopped is not None:
            return self.stopped
        return time.perf_counter() + self.ahead

    def skip(self, seconds: float) -> None:
        if self.stopped is None:
            self.ahead += seconds
        else:
            self.stopped += seconds

    @property
    def journal(self):
        return self.log

    @journal.setter
    def journal(self, journal) -> None:
        self.log = journal
        self.tell()

    def tell(self) -> None:
        """Writes into the log of the game where the character is."""
        if self.log:
            state, there = self.log.state, self.clock() >= self.loaded
            state.area_id, state.area_name = self.area, self.land.name * there
            state.since = str(len(self.entered))

    def enter(self, area: str, at: str = "S") -> None:
        came = self.area if self.entered else ""
        self.area, self.land = area, self.lands[area]
        back = (letter for letter, lead in self.land.leads.items() if lead[1] == came)
        self.place = self.land.inside(next(back, at))
        self.goal, self.portal, self.leading = None, None, False
        self.land.uncover(self.place)
        self.entered.append(area)
        self.loaded = self.clock() + 0.3
        self.tell()

    # ---- Time

    def soon(self, action: Callable[[], None]) -> None:
        self.later.append((self.clock() + self.delay, action))

    def advance(self) -> None:
        now = self.clock()
        gone, self.now = now - self.now, now
        self.tell()
        if self.leading and self.talk:
            pass
        elif self.leading:
            across, down = self.pointed()
            self.go(across, down, gone * self.pace)
        elif self.goal:
            across, down = (a - b for a, b in zip(self.goal, self.place, strict=True))
            far = math.hypot(across, down)
            self.go(across, down, min(far, gone * self.pace))
            # A wall has ended it.
            if self.goal is None:
                pass
            elif math.dist(self.place, self.goal) < NEAR:
                self.goal, arrival, self.arrival = None, self.arrival, None
                if arrival:
                    self.soon(arrival)
        for due, action in [entry for entry in self.later if entry[0] <= now]:
            self.later.remove((due, action))
            action()

    def pointed(self) -> Place:
        """How far the ground below the pointer is from the character."""
        at = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        return places.ground(at, WIDTH / HEIGHT, above=0)

    def go(self, across: float, down: float, length: float) -> None:
        """Walks so far in a direction. Where something is in the way, the character slides along it."""
        size = math.hypot(across, down)
        while size and length > 0:
            for turn in (0, 0.35, -0.35, 0.8, -0.8, 1.2, -1.2):
                angle, step = math.atan2(down, across) + turn, min(1, length)
                x = self.place[0] + step * math.cos(angle)
                y = self.place[1] + step * math.sin(angle)
                if self.land.free(x, y):
                    self.place = x, y
                    break
            else:
                break
            length -= 1
        self.land.uncover(self.place)

    def walk(self, to: Place, near: float, arrival) -> None:
        self.goal, self.arrival = to, arrival

    # ---- Input

    def CGEventPost(self, tap: str, event: dict) -> None:
        super().CGEventPost(tap, event)
        kind = event["kind"]
        if kind == "LeftMouseDown":
            self.pressed = self.target()
            self.leading = self.pressed == "ground"
            if self.pressed == SOMEBODY:
                self.done.append(SOMEBODY)
                self.soon(self.answer)
            self.goal = None
            self.stopped = self.clock()
        elif kind == "LeftMouseUp":
            if self.leading:
                # The character walks on to where the pointer was.
                ends = zip(self.place, self.pointed(), strict=True)
                self.goal, self.arrival = tuple(a + b for a, b in ends), None
            self.leading = False
            if self.stopped is not None:
                self.ahead = self.stopped - time.perf_counter()
                self.stopped = None
        elif kind == "RightMouseUp" and self.bag_open:
            self.use(self.cell())

    def use(self, index: int | None) -> None:
        item = self.bag.get(index)
        if item is None or item.name != "Portal Scroll":
            return
        self.done.append("scroll")
        if self.area in self.no_portals:
            self.chat.append("Failed to use item: Portals are disabled here.")
            return
        self.bag[index] = Item(item.name, item.count - 1)
        if item.count == 1:
            del self.bag[index]
        at = self.place[0] + 0.2 * UNIT, self.place[1] - 0.1 * UNIT
        self.soon(lambda: setattr(self, "portal", at))

    def press(self, key: str) -> None:
        if key == "tab":
            self.large_map = not self.large_map
        super().press(key)

    def click(self, ctrl: bool) -> None:
        name = self.target()
        if name not in self.spots() or self.pressed != name:
            if self.pressed not in ("ground", SOMEBODY):
                super().click(ctrl)
            return
        self.done.append(name)
        at = self.spots()[name]
        if name == "DOOR":
            self.walk(at, 0, lambda: self.unlock(at))
        elif name == "WAYPOINT":
            self.walk(at, 0, lambda: self.open(name))
        elif name == HIDEOUT:
            self.walk(at, 0, lambda: self.enter(self.behind))
        else:
            area = next(to for plate, to in self.land.leads.values() if plate == name)
            self.walk(at, 0, lambda: self.enter(area))
        # It is enough to come close.
        far = math.dist(self.place, at)
        share = max(0.0, 1 - 0.3 * UNIT / far) if far else 0.0
        self.goal = tuple(
            a + (b - a) * share for a, b in zip(self.place, at, strict=True)
        )

    def unlock(self, at: Place) -> None:
        cv2.circle(self.land.solid, tuple(map(round, at)), CELL, 0, -1)
        self.land.spots.pop("D", None)

    def target(self) -> str:
        name = super().target()
        if name != "ground":
            return name
        # What a name belongs to can be clicked too.
        across, down = self.pointed()
        at = self.place[0] + across * UNIT, self.place[1] + down * UNIT
        if self.somebody and math.dist(self.somebody, at) < 0.25 * UNIT:
            return SOMEBODY
        spots = self.spots().items()
        return next((n for n, spot in spots if math.dist(spot, at) < NEAR), name)

    # ---- The picture

    def spots(self) -> dict[str, Place]:
        """The places of everything that has a name here."""
        land = self.land
        found = {plate: land.signs[letter] for letter, (plate, _) in land.leads.items()}
        found |= {
            name: land.spots[letter]
            for letter, name in {"W": "WAYPOINT", "D": "DOOR", "T": TRIAL}.items()
            if letter in land.spots
        }
        return found | ({HIDEOUT: self.portal} if self.portal else {})

    def shown(self) -> dict[str, Place]:
        if self.clock() < self.loaded:
            return {}
        alt, names = LEFT_ALT in self.held, {}
        for name, spot in self.spots().items():
            way = tuple((a - b) / UNIT for a, b in zip(spot, self.place, strict=True))
            x, y = places.window(way, WIDTH / HEIGHT, places.ABOVE_GROUND)
            x, y = x * WIDTH, y * HEIGHT
            if 40 < x < WIDTH - 40 and BAR + 20 < y < 790:
                if name not in self.unread and (alt or name not in self.names_with_alt):
                    names[name] = x, y
        return names

    def corner(self, process: int, share: float) -> tuple[Image.Image, Place]:
        self.skip(self.ticks[0])
        self.looks += 1
        self.advance()
        self.then.pop(self.looks, lambda: None)()
        pointer = self.pointer[0] / WIDTH, self.pointer[1] / HEIGHT
        picture = Image.fromarray(self.small_map())
        self.skip(self.ticks[1])
        return picture, pointer

    def small_map(self) -> np.ndarray:
        """The corner of the window, enlarged as chart.py does it."""
        left, top = (round(at - x) for at, x in zip(self.place, MIDDLE, strict=True))
        part = slice(top, top + SIDE), slice(left, left + SIDE)
        # The world shines through, and moves many times as fast as the map.
        x, y = (int(at * 9) % 1900 for at in self.place)
        world = self.scenery[y : y + SIDE, x : x + SIDE, None]
        picture = np.array(self.ground) + world * (0.35, 0.28, 0.2)
        hidden = self.large_map or self.bag_open or self.clock() < self.loaded
        if hidden or not self.has_map:
            return picture.astype(np.uint8)
        land, small = self.land, np.ones((3, 3), np.uint8)
        seen = land.seen[part]
        edge = cv2.morphologyEx(seen, cv2.MORPH_GRADIENT, small)
        rim = cv2.dilate(edge, small) & cv2.erode(land.ground[part], small)
        _paint(picture, cv2.dilate(rim, small), BORDER, 0.9)
        _paint(picture, rim, RIM, 0.9)
        _paint(picture, land.line[part] & cv2.dilate(seen, small), WALL, 0.95)
        ghosts = [("WAYPOINT", ghost) for ghost in self.ghosts]
        for name, spot in [*self.spots().items(), *ghosts]:
            way = spot[0] - left - MIDDLE[0], spot[1] - top - MIDDLE[1]
            if name in ("DOOR", TRIAL) or math.hypot(*way) > RANGE:
                continue
            if math.hypot(*way) < NOTICED:
                land.noticed.add(spot)
            if spot not in land.noticed:
                continue
            held = [max(-HELD, min(HELD, step)) for step in way]
            x, y = (round(a + b) for a, b in zip(MIDDLE, held, strict=True))
            if held != list(way):
                _arrow(picture, x, y, math.atan2(way[1], way[0]))
            SIGNS.get(name, _arch)(picture, x, y)
        x, y = map(round, MIDDLE)
        for step in (3, -3):
            ends = (x - 3, y - step), (x + 3, y + step)
            cv2.line(picture, *ends, (225, 95, 45), 2, cv2.LINE_AA)
        if self.beside_somebody:
            _name(picture, x, y)
        picture = cv2.GaussianBlur(picture, (0, 0), 0.55)
        picture += self.noise.normal(0, 2, picture.shape)
        return np.clip(picture, 0, 255).astype(np.uint8)


def _scenery(noise: np.random.Generator) -> np.ndarray:
    rough = noise.normal(0, 1, (120, 120)).astype(np.float32)
    rough = cv2.GaussianBlur(rough, (0, 0), 1.2) * 60 + 25
    return np.clip(cv2.resize(rough, (2400, 2400)), 0, 120)


def _paint(picture: np.ndarray, mask: np.ndarray, colour, strength: float) -> None:
    soft = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 0.6)[..., None] * strength
    picture[:] = picture * (1 - soft) + np.array(colour, np.float32) * soft


def _name(picture: np.ndarray, x: int, y: int) -> None:
    letters = np.zeros(picture.shape[:2], np.uint8)
    cv2.putText(letters, "NESSA", (x - 30, y + 6), 3, 0.6, 1, 2)
    picture[y - 9 : y + 10, x - 32 : x + 33] = 24
    picture[letters > 0] = 190


def _arch(picture: np.ndarray, x: int, y: int) -> None:
    corners = (-6, 9), (6, 9), (6, -3), (0, -9), (-6, -3)
    shape = np.array(corners) + (x, y)
    cv2.fillPoly(picture, [shape.astype(np.int32)], (226, 108, 38), cv2.LINE_AA)


def _ring(picture: np.ndarray, x: int, y: int) -> None:
    cv2.ellipse(picture, (x, y), (10, 7), 0, 0, 360, (186, 201, 250), 3, cv2.LINE_AA)
    for across, down in ((0, -6), (-5, 4), (5, 4)):
        end = x + across, y + down
        cv2.line(picture, (x, y), end, (240, 240, 250), 2, cv2.LINE_AA)


def _door_of_light(picture: np.ndarray, x: int, y: int) -> None:
    cv2.ellipse(picture, (x, y), (7, 8), 0, 0, 360, (40, 90, 220), -1, cv2.LINE_AA)
    cv2.ellipse(picture, (x, y), (7, 8), 0, 0, 360, (190, 225, 245), 2, cv2.LINE_AA)


def _drawn(picture: np.ndarray, sign: Drawn, x: int, y: int, colour) -> None:
    """A sign that is known by its shape."""
    wide, high = sign.size
    for left, top, right, bottom, light in sign.lines:
        ends = (x + round(left) - wide // 2, y + round(top) - high // 2), (
            x + round(right) - wide // 2,
            y + round(bottom) - high // 2,
        )
        shade = [round(min(1.0, light) * part) for part in colour]
        thick = round(sign.thick)
        cv2.line(picture, *ends, shade, thick, cv2.LINE_AA)


def _crystals(picture: np.ndarray, x: int, y: int) -> None:
    """The sign of a monster that essences hold."""
    _drawn(picture, CRYSTALS, x, y, (80, 156, 185))


def _bowl(picture: np.ndarray, x: int, y: int) -> None:
    """The sign of a shrine."""
    _drawn(picture, BOWL, x, y, (205, 180, 60))


def _pot(picture: np.ndarray, x: int, y: int) -> None:
    """The sign of a cauldron that offers fates."""
    cv2.rectangle(picture, (x - 2, y - 6), (x + 2, y + 1), (110, 100, 92), -1)
    cv2.ellipse(picture, (x, y + 5), (5, 3), 0, 0, 360, (150, 48, 40), -1)


def _coin(picture: np.ndarray, x: int, y: int) -> None:
    """The sign of a mercenary who can be challenged."""
    cv2.circle(picture, (x, y), 7, (205, 165, 55), -1, cv2.LINE_AA)
    for ends in (((-4, -5), (4, 4)), ((4, -5), (-4, 4))):
        one, two = ((x + a, y + b) for a, b in ends)
        cv2.line(picture, one, two, (95, 75, 15), 1, cv2.LINE_AA)


def _heap(picture: np.ndarray, x: int, y: int) -> None:
    """The sign of something else that is golden."""
    cv2.rectangle(picture, (x - 6, y - 6), (x + 6, y + 6), (235, 190, 70), -1)
    cv2.rectangle(picture, (x - 4, y - 4), (x + 4, y + 4), (190, 150, 45), -1)


def _arrow(picture: np.ndarray, x: int, y: int, angle: float) -> None:
    """The golden arrow beside the sign of something that is farther away than the map reaches."""
    tip, *ends = (
        (
            round(x + far * math.cos(angle + turn)),
            round(y + far * math.sin(angle + turn)),
        )
        for far, turn in ((19, 0), (15, 0.5), (15, -0.5))
    )
    for end in ends:
        cv2.line(picture, tip, end, (235, 190, 90), 2, cv2.LINE_AA)


SIGNS = {"WAYPOINT": _ring, HIDEOUT: _door_of_light}
