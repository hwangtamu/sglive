"""Finds the way where nothing is known yet: to the exits of an area, to its waypoint, and from there back to a town.

The character walks with the left button held and the pointer ahead of it, as players let it walk. The small map in the
corner tells where to go. Several times a second it is added to a chart (chart.py), and there the character goes to
where nobody has been, until there is the sign of an exit or a waypoint. Beside that the whole window is read now and
then: an exit has a plate that says where it leads to, a window can be in the way, and the character can be in trouble.

It only walks. It does not fight.
"""

from __future__ import annotations

import asyncio
import collections
import itertools
import math
import re
import time
from collections.abc import Callable, Collection
from pathlib import Path
from typing import NamedTuple

from companion import areas, chart, control, places, scene
from companion.areas import Area
from companion.chart import (
    EXIT,
    PORTAL,
    UNIT,
    WAYPOINT,
    Chart,
    Goal,
    Marks,
    Place,
    Sign,
    Ways,
)
from companion.control import Action
from companion.journal import MAP, TOWN
from companion.navigation import (
    LABEL_DELAY,
    NAMES,
    WORLD,
    Navigator,
    NoPortal,
    find,
    ready,
)
from companion.ocr import letters
from companion.panels import Point
from companion.play import Stopped, View
from PIL import Image

# The chart of the last walk, for people who want to know why it went where it did.
PICTURE = Path(__file__).resolve().parents[1] / "results/companion/chart.png"
clock = time.perf_counter

# How long it is from one look at the small map to the next at least, and until a way is looked for again. In seconds.
TICK, PLAN = 0.06, 0.35
# How often the whole window is read, and how often if there is a sign nearby that has something to say.
SELDOM, OFTEN = 3.0, 0.6
# So long the way through one area may take, and so many areas the character walks through for one request.
LONGEST, MOST_AREAS = 600.0, 4

# All of these are in heights of the window. The pointer is so far ahead of the character, or closer if the way bends
# before that, and stays between these two heights of the window, because below them there are buttons.
AHEAD, CLOSEST, HIGHEST, LOWEST = 0.3, 0.15, 0.16, 0.76
# If the player's hand moves the pointer farther than this, the player has something else in mind.
PULLED = 0.04
# How fast the character is until that was measured, in a second, and what cannot be true. It is measured whenever the
# character should have come so many pixels of the small map. What stands in the way only makes it slower, so a higher
# speed counts for more than a lower one.
SPEED, SLOWEST, FASTEST = 0.8, 0.3, 4.0
MEASURED, FASTER, SLOWER = 4, 0.3, 0.06
# So near to its sign the character has arrived. If its name can be read, it can be clicked from farther away. And from
# so far away it is worth a try to read the name.
BESIDE, READABLE, NOTICED = 0.45, 0.75, 0.95
# The plate can stand so far from the place that the sign has on the map. So close to a sign the way has to lead, or it
# only leads to the other side of a wall. And with less than this left the character is at the end of its way.
PLATE, TOUCHED, ENDS = 0.6, 0.25, 0.1
# An exit so close to where the character came into the area is most likely the way back.
ENTRANCE = 0.75
# How the places are ranked where nobody has been: a long line is worth so much of a way, as far as this length, and so
# is getting away from where the walk began, and going on in the same direction. Tried out in made-up areas: that leads
# to the exit on ways that are about one and a half times as long as the shortest. Where only the map ends, the player
# has been already. That is only a way to where nobody has been. And what was seen only once may be nothing.
LENGTH, LONG_ENOUGH, OUT, TURN, KNOWN, DOUBTED = 0.6, 1.5, 0.6, 0.35, 1.0, 3.0
# How much of the last directions goes into what counts as the same direction.
KEPT = 0.9

# The character is stuck if it has come no farther than so many pixels of the small map in so many seconds. Nobody knows
# how large the thing is that it cannot get past. It is taken for so large at first, and for twice as large each time
# that the character gets stuck around the same place again, but no larger than this. After so many times it gives up.
STANDS, STUCK_AFTER = 3.0, 0.9
SMALL, LARGE = 0.08, 0.5
MOST_STUCK, SAME_PLACE, LATELY = 7, 0.6, 40.0
# When there is nowhere else to go, the narrowest gaps are tried. So many of them may turn out to be a wall.
MOST_SQUEEZED = 4
# What can be opened, from how far away, and how long that takes.
DOORS = {"door", "gate", "largedoor", "irongate", "barricade"}
DOOR_REACH, OPENS = 0.45, 0.9
# The small map can be hidden for so many looks by what flies through the picture, and for so many seconds while an area
# loads. If looks do not fit to the chart so many times in a row, it is begun again.
MOST_HIDDEN, LOADING, LOST = 4, 20.0, 8
# So many windows may open on the way.
MOST_OPENED = 4
# So often the plate of an exit is looked for from close by, and so often an exit is clicked.
MOST_READ, MOST_CLICKS = 2, 3
# How long it may take until the game begins to load the next area after a click on its exit.
THROUGH = 8.0
# So many signs of waypoints and portals may turn out to be nothing, and so long it takes to find that out.
MOST_FALSE, TRIED = 3, 4.0
# With so much less life than at the beginning the player should take over.
IN_DANGER = 0.5

UNREAD = "?"
TOWNS = "towns"
STATE = re.compile(r"(?:life|shield)\W*(\d[\d,.]*)\s*/\s*(\d[\d,.]*)", re.IGNORECASE)
DEAD = re.compile(r"resurrect|you have died", re.IGNORECASE)

NO_MAP = "看不到右上角的小地图，没法认路。在游戏里把小地图打开，再叫我。"
SET_OUT = "好，我{}。只走路，不打怪。先别动鼠标，轻按一下键我就停。"
NOT_OPENED = "传送点就在旁边，但是我点不开，你点一下它。"

# ---- What the player says

POLITE = r"(?:请|麻烦|帮我|给我|我要|我想|想要?|带我|带路|先|快|直接|自己|自动|继续|接着|再|在?野外)*"
END = r"(?:的路)?(?:去|吧|呗|一下|那里|那边|里)*[。.!！]?"
HERE = r"(?:这个|这张|这里|当前|本|的|地图|图|区域|野外|附近|周围)*"
# "回城", "先开门回城", "找路回城", "回最近的城镇", "take me back to town".
TOWNWARD = re.compile(
    rf"{POLITE}(?:(?:开|用)(?:个|一?张)?(?:传送)?(?:门|卷轴?)?)?(?:传送|走路?|飞|[找寻]路?|tp)*(?:返?回|去|到)+(?:最近的?|附近的?)*"
    rf"(?:城(?:镇|里|市)?|镇(?:上|子)?|主城|营地){END}|"
    r"(?:please )?(?:go|return|travel|walk|get|(?:take|bring) me)(?: back)?(?: to)?(?: the)?(?: nearest)? town[.!]?",
    re.IGNORECASE,
)
# "找一下这张图的出口", "自动寻路", "find the exit".
OUTWARD = re.compile(
    rf"{POLITE}(?:寻?找到?(?:一下)?|走?(?:去|到)|前往|寻路)+(?:一?个)?{HERE}(?:出口|出路){END}|{POLITE}[找寻]路{END}|"
    r"(?:please )?(?:find|look for|go to|walk to|(?:take|bring) me to) (?:me )?(?:the |an? )?(?:next )?(?:way out|exits?)"
    r"(?: of (?:this|the) (?:area|map|zone))?[.!]?",
    re.IGNORECASE,
)
# "去下一张图", "过图", "继续往前走", "go to the next area".
ONWARD = re.compile(
    rf"{POLITE}(?:过图|往前走|(?:寻?找到?|去|到|进入?|前往|走到?)*(?:下一?(?:个|张|块|片)?)(?:地图|图|区域|地区|场景)(?:的?(?:入口|出口))?)"
    rf"{END}|(?:please )?(?:(?:go|walk|continue|move on|(?:take|bring) me)(?: on)?(?: to)?(?: the)? )?next (?:area|map|zone)"
    r"[.!]?",
    re.IGNORECASE,
)
# "找传送点", "去把传送点点开", "find the waypoint".
WAYPOINTWARD = re.compile(
    rf"{POLITE}(?:寻?找到?(?:一下)?|去|到|走到|前往|打?开|激活|点[开亮]|把)+(?:一?个)?{HERE}(?:传送点|waypoint|wp)"
    rf"(?:打开|点开|点亮|激活|开)*(?:了|掉)?{END}|"
    r"(?:please )?(?:find|go to|walk to|open|activate|get|(?:take|bring) me to) (?:me )?(?:the |a )?(?:nearest )?"
    r"(?:waypoint|wp)[.!]?",
    re.IGNORECASE,
)
# "去 The Mud Flats", "找去 mud flats 的出口", "take me to the ledge". What the name is, the table of areas knows.
THERE = re.compile(
    rf"{POLITE}(?:寻?找到?|走|去|到|进入?|前往|通往|回)+\s*(?P<zh>[a-z][a-z0-9'’ ]*?)\s*(?P<only>的?(?:出口|入口))?{END}|"
    r"(?:please )?(?P<find>find|look for)?\s*(?:go|walk|travel|run|(?:take|bring) me|the (?:exit|way))(?: back)? to "
    r"(?P<en>[a-z][a-z0-9'’ ]*?)[.!]?",
    re.IGNORECASE,
)
# How the large model can write a town.
TOWN_NAMES = {
    "城",
    "城镇",
    "镇",
    "镇上",
    "城里",
    "主城",
    "营地",
    "回城",
    "town",
    "thetown",
}


class Wish(NamedTuple):
    """What the player wants to get to."""

    # The sign of an exit or of a waypoint, or TOWNS.
    kind: str
    # Where the exit leads to, if the player has said that, and whether the character is to go through it.
    to: Area | None = None
    through: bool = False


def wished(words: str, area: str) -> Wish | None:
    """What somebody in this area wants who says this. None if it is nothing that is found by walking."""
    words = words.strip()
    if not area:
        return None
    if TOWNWARD.fullmatch(words):
        return Wish(TOWNS)
    if WAYPOINTWARD.fullmatch(words):
        return Wish(WAYPOINT)
    if OUTWARD.fullmatch(words):
        return Wish(EXIT)
    if area not in areas.known():
        # From a hideout nobody can walk to an area, and the next map is one that has to be opened first.
        return None
    if ONWARD.fullmatch(words):
        return Wish(EXIT, through=True)
    if found := THERE.fullmatch(words):
        if to := areas.named(found["zh"] or found["en"], area):
            return Wish(EXIT, to, not (found["only"] or found["find"]))
    return None


class Found(NamedTuple):
    kind: str
    sign: Sign


class Elsewhere(Stopped):
    """The character is in another area than the one it was walking through."""


class Walk:
    """The way through one area, from where the character is to the first sign that will do."""

    def __init__(
        self,
        guide: Wanderer,
        kinds: Collection[str],
        exits: Collection[str] | None = (),
    ) -> None:
        self.guide, self.p = guide, guide.p
        # What will do: these kinds of signs, and exits to areas with these names, or None for any of them.
        self.kinds, self.exits = kinds, exits
        self.area = guide.area
        # The chart of the last walk is good for this one too if the character is still where that has ended.
        self.chart, self.known = Chart(), guide.remembered()
        # What the small map has shown at last.
        self.marks: Marks | None = None
        self.ways: Ways | None = None
        self.goal: Goal | None = None
        # In which direction the character walks, as a step of the length 1, and in which it mostly has. (0, 0) while it
        # stands.
        self.going = self.heading = 0.0, 0.0
        # How fast it is, and how far it should have come since the last look, in pixels of the small map. That is
        # counted up to a moment.
        self.speed, self.steps, self.counted = SPEED, (0.0, 0.0), 0.0
        # When the last way was chosen.
        self.planned = 0.0
        # Whether the button is held, and where the pointer was put, on the screen and in the window.
        self.down = False
        self.spot, self.pointed = (0.0, 0.0), (0.0, 0.0)
        # Where the character was lately, for as long as the button is held, and where it got stuck.
        self.moments: collections.deque[tuple[float, Place]] = collections.deque()
        self.stuck: list[tuple[float, Place]] = []
        # The doors that were clicked, and the names of all exits that were read.
        self.opened: list[Place] = []
        self.led: set[str] = set()
        # The whole window, while it is read: since when, on which chart, and where the character was then. And since
        # when the names of everything are shown for that.
        self.reading: asyncio.Task[View] | None = None
        self.read_at, self.read_from = 0.0, (self.chart, (0.0, 0.0))
        self.named: float | None = None
        # For how many looks the small map was hidden, and how often its key was pressed since.
        self.hidden = self.tabbed = 0
        # How many windows were closed, how often there was nowhere to go, and what was done about that. And how often
        # what looked like a narrow gap was none.
        self.closed = self.nowhere = self.squeezed = 0
        self.unblocked = self.again = False
        # The largest share of its life that the character had, and how often it was in danger since.
        self.strongest, self.weak = 0.0, 0
        self.shown, self.told = "", 0.0

    async def go(self) -> Found:
        """Walks until the character is beside such a sign."""
        until, first = clock() + LONGEST, True
        try:
            # What can be read from here tells which of the signs is which.
            await self.read_names()
            while clock() < until:
                begin = clock()
                self.check_area()
                if not await self.look():
                    self.hidden += 1
                    if self.hidden > MOST_HIDDEN or not self.chart.trail:
                        await self.find_map()
                    await asyncio.sleep(TICK)
                    continue
                self.hidden = self.tabbed = 0
                if first:
                    first = False
                    self.learn(self.p.view, self.chart.at)
                    await asyncio.to_thread(self.plan)
                if found := self.arrived():
                    return found
                if self.stands():
                    await self.get_free()
                elif not await self.read_plate():
                    await self.steer()
                await self.read_on()
                await asyncio.sleep(max(0.0, TICK - (clock() - begin)))
        finally:
            self.halt()
            self.stop_reading()
            self.guide.remember(self.chart)
        minutes = f"走了 {LONGEST / 60:.0f} 分钟还没找到，我先停下来。"
        raise Stopped(minutes + self.exits_seen())

    # ---- Looking

    async def look(self) -> bool:
        """Adds the small map to the chart as it is now. False if it cannot be seen."""
        p = self.p
        p.in_front()
        self.count()
        try:
            corner, pointer = await asyncio.to_thread(
                p.desktop.corner, p.process, scene.MAP_WIDTH
            )
        except Exception as error:
            # While an area loads the picture can be black. If the window is gone, the next look at it will tell.
            p.note(f"截小地图出错：{error!r}")
            return False
        wide, (x, y) = p.view.size[0] / p.view.size[1], self.pointed
        pulled = math.hypot((pointer[0] - x) * wide, pointer[1] - y)
        if self.down and pulled > PULLED:
            raise Stopped("你动了鼠标，我先停手。")
        return await asyncio.to_thread(self.take, corner)

    def count(self) -> None:
        """Adds up how far the character should have come by now."""
        now = clock()
        far = self.speed * UNIT * (now - self.counted)
        across, down = (
            a + b * far for a, b in zip(self.steps, self.going, strict=True)
        )
        self.steps, self.counted = (across, down), now

    def take(self, corner: Image.Image) -> bool:
        square = chart.square(corner)
        marks = chart.read(square)
        if not chart.shown(square) and not self.chart.still(marks):
            # The sign of an exit can hide that of the character, but never all the lines too.
            return False
        self.marks = marks
        if self.known and self.known.still(marks):
            self.chart = self.known
        self.known = None
        before, should = self.chart.at, math.hypot(*self.steps)
        if self.chart.add(marks, self.steps):
            share = math.dist(before, self.chart.at) / max(should, 1)
            if should > MEASURED and 0.5 < share < 3:
                speed = self.speed * (
                    1 + (FASTER if share > 1 else SLOWER) * (share - 1)
                )
                self.speed = min(max(speed, SLOWEST), FASTEST)
            self.moments.append((self.counted, self.chart.at))
            self.steps = 0.0, 0.0
        elif self.chart.misfits >= LOST:
            self.begin_again("小地图对不上已经拼好的")
        if clock() - self.planned > PLAN:
            self.plan()
        return True

    def begin_again(self, why: str) -> None:
        """Forgets the chart, and every place on it, but what the small map has just shown."""
        self.p.note(f"{why}，重新拼")
        self.chart, self.goal, self.planned = Chart(), None, 0.0
        self.chart.add(self.marks)
        self.steps = 0.0, 0.0
        for places_there in (self.moments, self.stuck, self.opened):
            places_there.clear()

    def check_area(self) -> None:
        if self.guide.area != self.area:
            where = self.p.whereabouts()
            raise Elsewhere(f"换了区域，现在在 {where}，我先停下来。")

    async def read_on(self) -> None:
        """Reads the whole window now and then, while the character walks on."""
        now = clock()
        if self.reading is None:
            close = self.something_to_read()
            if close and self.named is None:
                # Not everybody lets the game show the names all the time.
                self.p.hold("alt")
                self.named = now
            elif self.named is not None and not close:
                self.p.release("alt")
                self.named = None
            shown = self.named is None or now - self.named > LABEL_DELAY
            if shown and now - self.read_at > (OFTEN if close else SELDOM):
                self.read_at, self.read_from = now, (self.chart, self.chart.at)
                self.reading = asyncio.create_task(self.p.look())
        elif self.reading.done():
            self.p.view, self.reading = self.reading.result(), None
            known, at = self.read_from
            if known is self.chart:
                self.learn(self.p.view, at)
            if _window(self.guide.seen):
                await self.find_map()

    def stop_reading(self) -> None:
        if self.reading:
            self.reading.cancel()
            # Nobody wants to hear any more that it has failed.
            self.reading.add_done_callback(
                lambda done: done.cancelled() or done.exception()
            )
            self.reading = None

    async def read_now(self) -> None:
        """Reads the whole window while the character stands still."""
        self.halt()
        self.stop_reading()
        self.p.in_front()
        self.p.view = await self.p.look()
        self.read_at = clock()

    async def read_names(self) -> None:
        """The same with the names of everything."""
        self.halt()
        with self.guide.names_shown():
            await asyncio.sleep(LABEL_DELAY)
            await self.read_now()

    def something_to_read(self) -> bool:
        """Whether there is a sign nearby of which the name in the world has to be read."""
        return any(
            not sign.name and self.far(sign) < NOTICED for _, _, sign in self.signs()
        )

    async def read_plate(self) -> bool:
        """Stops at an exit whose plate nobody could read on the way, and reads it there. False if there is none."""
        for _, kind, sign in self.signs():
            if kind != EXIT or sign.name or sign.sure < 0.8:
                continue
            if not self.aimed_at(sign) or not self.beside(sign, BESIDE):
                continue
            for _ in range(MOST_READ):
                await self.read_names()
                self.learn(self.p.view, self.chart.at)
                if sign.name:
                    break
            else:
                self.p.note("站在出口旁边，没读出它的名字")
                sign.name = UNREAD
            self.planned = 0.0
            return True
        return False

    def far(self, sign: Sign) -> float:
        """How far a sign is from the character, in heights of the window."""
        return math.dist(sign.at, self.chart.at) / UNIT

    def learn(self, view: View, at: Place) -> None:
        """Takes in what could be read in the whole window when the character was at this place."""
        for word in view.words:
            # The game says it in the middle. In the chat anybody can.
            middle = 0.3 < word.centre[0] / view.size[0] < 0.7
            if middle and DEAD.search(word.text):
                raise Stopped("角色死了，没法继续走。")
        self.check(view.scene.state)
        for thing in view.scene.things:
            if not thing.in_world:
                continue
            across, down = places.ground(thing.at, view.size[0] / view.size[1])
            place = at[0] + across * UNIT, at[1] + down * UNIT
            text, leads = letters(thing.text), areas.read(thing.text, self.area)
            if NAMES.get(text) == WAYPOINT:
                self.name(WAYPOINT, place, thing.text)
            elif leads and leads.id != self.area:
                self.name(EXIT, place, leads.name)
            elif text not in {*NAMES, *DOORS} and not text.endswith("hideout"):
                # Some exits lead to places that are not in the table. What lies on the ground has a name too, so that
                # is only believed from close by.
                signs = self.chart.signs[EXIT]
                here = min(
                    signs, key=lambda sign: math.dist(sign.at, place), default=None
                )
                if (
                    here
                    and not here.name
                    and math.dist(here.at, place) < PLATE / 2 * UNIT
                    and math.dist(here.at, at) < BESIDE * UNIT
                ):
                    self.name(EXIT, place, thing.text)

    def name(self, kind: str, place: Place, name: str) -> None:
        """Notes the name of something that has a sign on the small map, or will get one."""
        signs = self.chart.signs[kind]
        near = [
            sign
            for sign in signs
            if sign.name in ("", UNREAD, name)
            and math.dist(sign.at, place) < PLATE * UNIT
        ]
        sign = min(
            near,
            key=lambda sign: (sign.guessed, math.dist(sign.at, place)),
            default=None,
        )
        if sign is None:
            sign = Sign(place, guessed=True)
            signs.append(sign)
        if sign.name != name:
            self.p.note(f"读到：{name}")
        sign.name, sign.sure = name, 1.0
        if kind == EXIT:
            self.led.add(name)
        # Where it was only guessed that the exit is, there is none.
        signs[:] = [
            other
            for other in signs
            if other is sign or not other.guessed or other.name != name
        ]

    def check(self, state: str) -> None:
        """Stops if the character has lost much of its life since the walk began."""
        pairs = [
            [int(re.sub(r"\D", "", number)) for number in pair]
            for pair in STATE.findall(state)
        ]
        now, most = (sum(numbers) for numbers in zip(*pairs)) if pairs else (0, 0)
        if not most:
            return
        self.strongest = max(self.strongest, now / most)
        if now / most >= IN_DANGER * self.strongest:
            self.weak = 0
            return
        # A digit is misread at times, so it is read once more.
        self.weak, self.read_at = self.weak + 1, 0.0
        if self.weak > 1:
            raise Stopped("血量掉得厉害，我先停手，你来处理。安全了再叫我继续。")

    async def find_map(self) -> None:
        """The small map cannot be seen, or a window is open. Finds out why, and gets the map back."""
        p, guide, until = self.p, self.guide, clock() + LOADING
        while True:
            await self.read_now()
            self.check_area()
            if self.chart.trail:
                self.learn(p.view, self.chart.at)
            if ready(guide.seen) or clock() > until:
                break
            await asyncio.sleep(LABEL_DELAY)
        if _window(guide.seen) or self.hidden and scene.covered(guide.seen):
            if self.closed == MOST_OPENED:
                raise Stopped("总有窗口弹出来挡着，我先停下来。")
            self.closed += 1
            p.note(f"关掉挡着的窗口：{scene.summary(guide.seen)}")
            await guide.clear()
        elif self.hidden and self.tabbed < 2:
            # The large map takes the place of the small one. If it was not open, the second try closes it again.
            self.tabbed += 1
            p.note("看不到小地图，按一下 Tab")
            await p.press("tab")
        elif self.hidden:
            raise Stopped(NO_MAP)
        if self.chart.trail:
            self.hidden = 0

    # ---- Choosing the way

    def worth(self, kind: str, sign: Sign) -> int:
        """What there is to a sign: 3 if it is one of those that are looked for, 2 if only its name can tell that, 1 if
        nobody could read its name, and 0 if it will not do."""
        if kind != EXIT:
            return 3 if kind in self.kinds and sign.name != UNREAD else 0
        if self.exits is not None and not self.exits:
            return 0
        if not sign.name:
            return 2
        if sign.name == UNREAD:
            # It could be the way back.
            back = math.dist(sign.at, self.chart.trail[0]) < ENTRANCE * UNIT
            return 0 if back else 1
        return 3 if self.exits is None or sign.name in self.exits else 0

    def signs(self) -> list[tuple[int, str, Sign]]:
        """The signs that are of any use, the best ones first."""
        found = [
            (self.worth(kind, sign), kind, sign)
            for kind in (EXIT, WAYPOINT, PORTAL)
            for sign in self.chart.seen(kind)
        ]
        return sorted(filter(lambda one: one[0], found), key=lambda one: -one[0])

    def aimed_at(self, sign: Sign) -> bool:
        """Whether the character is on its way to this sign."""
        return self.goal is not None and math.dist(self.goal.at, sign.at) < 5

    def arrived(self) -> Found | None:
        """The sign that is looked for, if the character has come to it."""
        for worth, kind, sign in self.signs():
            if worth != 2 and self.aimed_at(sign):
                known = sign.name not in ("", UNREAD)
                if self.beside(sign, READABLE if known else BESIDE):
                    return Found(kind, sign)
        return None

    def beside(self, sign: Sign, reach: float) -> bool:
        """Whether the character has come close enough to a sign that is its goal: no farther away than this, and so
        that the window shows its plate. Closer than to the end of the way it does not get.
        """
        way = self.goal.distance / UNIT
        # Behind a wall it can be close, and the way there long.
        close = max(self.far(sign), way / 1.5) < reach
        return close and (way < ENDS or self.in_view(sign))

    def in_view(self, sign: Sign) -> bool:
        """Whether the window shows the plate of a sign, in front of all that lies over its lower part."""
        across, down = (
            (a - b) / UNIT for a, b in zip(sign.at, self.chart.at, strict=True)
        )
        width, height = self.p.view.size
        x, y = places.window((across, down), width / height, places.ABOVE_GROUND)
        return 0.05 < x < 0.95 and 0.05 < y < LOWEST

    def plan(self) -> None:
        """Chooses where to go from here."""
        self.planned = clock()
        self.ways = self.chart.ways()
        self.goal = self.choose(self.ways)
        if self.goal is None and self.squeezed < MOST_SQUEEZED:
            narrow = self.chart.ways(narrow=True)
            if goal := self.choose(narrow):
                self.ways, self.goal = narrow, goal
        if self.goal is None:
            # There is no better way than to the wall in front of a sign.
            ways = (self.ways.to(sign.at) for _, _, sign in self.signs())
            self.goal = next(filter(None, ways), None)

    def choose(self, ways: Ways) -> Goal | None:
        """The best goal: a sign of those that are looked for, one whose name was not read yet, a place where nobody has
        been, and at last an exit whose name nobody could read."""
        signs, reached = self.signs(), {3: [], 2: [], 1: []}
        for worth, _, sign in signs:
            if goal := ways.to(sign.at, PLATE if sign.guessed else TOUCHED):
                reached[worth].append(goal)
        best = reached[3] or reached[2]
        if not best and (goals := ways.goals()):
            entry = self.entry()
            lead = self.lead() or next((at.at for n, _, at in signs if n == 3), None)
            return min(goals, key=lambda goal: self.rank(goal, lead, entry))
        return min(best or reached[1], key=lambda goal: goal.distance, default=None)

    def lead(self) -> Place | None:
        """Where something lies that is looked for, if the edge of the small map has an arrow to it."""
        arrows = [way for kind in self.kinds for way in self.chart.far[kind]]
        return (
            self.beyond(min(arrows, key=lambda way: math.hypot(*way)))
            if arrows
            else None
        )

    def entry(self) -> Place:
        """Where the player has come from. The way out is seldom beside the way in."""
        arrows = self.chart.far[EXIT]
        if len(arrows) == 1 and not self.chart.seen(EXIT):
            # The walk has begun somewhere in the middle, and so far the player has only seen this exit.
            return self.beyond(arrows[0])
        return self.chart.trail[0]

    def beyond(self, arrow: Place) -> Place:
        """A place in the direction of an arrow at the edge of the small map, and farther away than that."""
        at = self.chart.at
        return at[0] + 2 * arrow[0], at[1] + 2 * arrow[1]

    def rank(self, goal: Goal, lead: Place | None, entry: Place) -> float:
        """What it costs to look at a place next where nobody has been, in pixels of the small map."""
        here = self.chart.at
        if lead:
            nearer = math.dist(here, lead) - math.dist(goal.at, lead)
        else:
            nearer = OUT * (math.dist(goal.at, entry) - math.dist(here, entry))
        across, down = goal.at[0] - here[0], goal.at[1] - here[1]
        along = across * self.heading[0] + down * self.heading[1]
        turn = 1 - along / (math.hypot(across, down) or 1) if any(self.heading) else 0
        cost = goal.distance - LENGTH * min(goal.length, LONG_ENOUGH * UNIT) - nearer
        more = TURN * turn + KNOWN * goal.ends + DOUBTED * (not goal.sure)
        return cost + UNIT * more

    # ---- Walking

    async def steer(self) -> None:
        """Leads the character towards the next place on its way."""
        here = self.chart.at
        aim = self.ways.ahead(self.goal.way, here) if self.goal else self.get_going()
        across, down = aim[0] - here[0], aim[1] - here[1]
        length = math.hypot(across, down)
        if length < 2:
            self.planned = 0.0
            return
        way = across / length, down / length
        self.heading = tuple(
            KEPT * old + (1 - KEPT) * new
            for old, new in zip(self.heading, way, strict=True)
        )
        self.tell()
        p, far = self.p, min(max(length / UNIT, CLOSEST), AHEAD)
        at = self.pointer(way, far)
        if self.down:
            self.spot = p.on_screen(at)
            control.lead_to(*self.spot)
        else:
            # The click must not hit anything that has a name, or that leads away from here. Once the button is down
            # that cannot happen any more.
            turns = [
                self.pointer(_turned(way, turn), far * share)
                for turn in (0, 25, -25, 50, -50)
                for share in (1.0, 0.6)
            ]
            at = next((at for at in turns if self.free(at)), at)
            self.spot = p.on_screen(at)
            p.in_front()
            await control.hold_button(*self.spot)
            self.down = True
            self.moments.clear()
        self.count()
        self.pointed, self.going = at, way

    def pointer(self, way: Place, far: float) -> Point:
        """Where the pointer has to be in the window so that the character walks in a direction."""
        width, height = self.p.view.size
        while True:
            at = places.window((way[0] * far, way[1] * far), width / height)
            if HIGHEST < at[1] < LOWEST or far < CLOSEST / 2:
                return at
            far -= 0.01

    def free(self, at: Point) -> bool:
        """Whether a click there only makes the character walk."""
        width, height = self.p.view.size
        across, down = places.ground(at, width / height, above=0)
        place = self.chart.at[0] + across * UNIT, self.chart.at[1] + down * UNIT
        signs = itertools.chain(*self.chart.signs.values())
        clear = all(math.dist(sign.at, place) > TOUCHED * UNIT for sign in signs)
        return clear and not self.p.taken(at)

    def halt(self) -> None:
        """Lets go of the button, and of the key for the names."""
        if self.down:
            self.down = False
            control.let_go(*self.spot)
        if self.named is not None:
            self.named = None
            self.p.release("alt")
        self.count()
        self.going = 0.0, 0.0
        self.moments.clear()

    def get_going(self) -> Place:
        """There is no way to anywhere. That can be so because what shines through the map looks like walls until the
        character has moved a little, or because something stood in the way that has gone since.
        """
        self.nowhere += 1
        trail, here = self.chart.trail, self.chart.at
        if math.dist(trail[0], here) < 0.4 * UNIT and self.nowhere <= 40:
            angle, step = self.nowhere // 5 * math.radians(100), 0.4 * UNIT
            return here[0] + step * math.cos(angle), here[1] + step * math.sin(angle)
        if not self.unblocked and self.chart.blocked.any():
            self.unblocked = True
            self.chart.blocked[:] = 0
        elif not self.again:
            self.again = True
            self.begin_again("能走到的地方都走过了")
        else:
            raise Stopped(f"能走到的地方都走过了，没找到要找的。{self.exits_seen()}")
        return here

    def stands(self) -> bool:
        """Whether the character does not come on although the button is held."""
        moments = self.moments
        while len(moments) > 2 and moments[-1][0] - moments[1][0] > STUCK_AFTER:
            moments.popleft()
        if not self.down or len(moments) < 2:
            return False
        if moments[-1][0] - moments[0][0] < STUCK_AFTER:
            return False
        return all(math.dist(at, self.chart.at) < STANDS for _, at in moments)

    async def get_free(self) -> None:
        """Opens a door, or looks for a way around what the small map does not show."""
        way, here = self.going, self.chart.at
        await self.read_names()
        self.learn(self.p.view, here)
        self.planned = 0.0
        if scene.covered(self.guide.seen):
            await self.find_map()
            return
        self.stuck[:] = [one for one in self.stuck if clock() - one[0] < LATELY]
        times = sum(math.dist(at, here) < SAME_PLACE * UNIT for _, at in self.stuck)
        self.stuck.append((clock(), here))
        if times + 1 >= MOST_STUCK:
            raise Stopped(
                "角色走不动了，可能被怪物围住，或者有东西挡着。处理一下再叫我继续。"
            )
        if not await self.open_door():
            self.squeezed += bool(self.ways and self.ways.narrow)
            self.p.note("走不动，换条路")
            self.chart.block(way, min(SMALL * 2**times, LARGE))

    async def open_door(self) -> bool:
        """Clicks a door that is close to the character. False if there is none that was not tried yet."""
        p = self.p
        for thing in p.view.scene.things:
            if letters(thing.text) not in DOORS:
                continue
            across, down = places.ground(thing.at, p.view.size[0] / p.view.size[1])
            place = self.chart.at[0] + across * UNIT, self.chart.at[1] + down * UNIT
            tried = any(math.dist(place, at) < 0.2 * UNIT for at in self.opened)
            if math.hypot(across, down) < DOOR_REACH and not tried:
                self.opened.append(place)
                p.note(f"开门：{thing.text}")
                p.in_front()
                await p.press_button(Action("click", "", "click door"), thing.at)
                await asyncio.sleep(OPENS)
                self.chart.clear(place)
                return True
        return False

    # ---- Telling

    def tell(self) -> None:
        """Says in the captions what the character is about to do, when that changes. The log gets more than that."""
        worth = max(
            (w for w, _, sign in self.signs() if self.aimed_at(sign)), default=0
        )
        text = {
            3: "看到了，走过去……",
            2: "看到一个出口，去看看通到哪里……",
        }.get(worth, "跟着小地图找路……")
        if text != self.shown:
            self.shown = text
            self.p.companion.show(text)
        elif clock() - self.told < SELDOM:
            return
        self.told, at, start = clock(), self.chart.at, self.chart.trail[0]
        across, down = ((a - b) / UNIT for a, b in zip(at, start, strict=True))
        left = f"还有 {self.goal.distance / UNIT:.1f}" if self.goal else "没有目标"
        self.p.note(
            f"{text}离起点 ({across:.1f}, {down:.1f})，{left}，速度 {self.speed:.1f}，吻合 {self.chart.fit:.2f}"
        )

    def exits_seen(self) -> str:
        """The exits that were found on the way, in words for the player."""
        return f"见到的出口通到：{'、'.join(sorted(self.led))}。" if self.led else ""


def _window(seen: scene.Scene) -> bool:
    """Whether a window with a title is open. Loose words in the middle can be anything out there."""
    return bool(seen.left or seen.right or seen.wide)


def _turned(way: Place, degrees: float) -> Place:
    angle = math.atan2(way[1], way[0]) + math.radians(degrees)
    return math.cos(angle), math.sin(angle)


class Wanderer(Navigator):
    """The navigator, who also finds what has never been seen."""

    def _instance(self) -> tuple[str, str]:
        """What tells this visit of the area from any other."""
        state = self.p.companion.journal.state
        return state.area_id, state.since

    def remembered(self) -> Chart | None:
        """The chart of the last walk, if that was in the same place."""
        instance, known = self.p.companion.charted or (None, None)
        return known if instance == self._instance() else None

    def remember(self, known: Chart) -> None:
        if not known.trail:
            return
        self.p.companion.charted = self._instance(), known
        try:
            PICTURE.parent.mkdir(parents=True, exist_ok=True)
            chart.picture(known).save(PICTURE)
        except (OSError, ValueError) as error:
            self.p.note(f"没能存下拼好的地图：{error}")

    async def answer(self, words: str) -> str | None:
        if wish := wished(words, self.area):
            return await self.fulfil(wish)
        return await super().answer(words)

    async def go(self, place: str) -> str:
        """Goes to a place that the large model names. Gives what has come of it."""
        called, wish = letters(place), None
        if called in TOWN_NAMES:
            wish = Wish(TOWNS)
        elif "传送点" in called or called in ("waypoint", "wp"):
            wish = Wish(WAYPOINT)
        elif self.area in areas.known() and (to := areas.named(place, self.area)):
            wish = Wish(EXIT, to, through=True)
        elif "出口" in called or "exit" in called:
            wish = Wish(EXIT)
        if wish is None or not self.area:
            return await super().go(place)
        try:
            return (await self.fulfil(wish)).rstrip("。")
        except Stopped as stopped:
            # The model can still do something else, or tell the player.
            raise ValueError(str(stopped)) from stopped

    async def fulfil(self, wish: Wish) -> str:
        """Goes there. Gives what the player is told then."""
        p = self.p
        control.letters_only()
        p.in_front()
        p.view = await p.look()
        await self.clear()
        if wish.kind == TOWNS:
            return await self.go_town()
        if wish.kind == WAYPOINT:
            return await self.go_waypoint()
        return await self.go_exit(wish)

    def set_out(self, aim: str) -> None:
        """Says what comes now, and lets it take its time."""
        self.p.companion.begin_trade(SET_OUT.format(aim))

    # ---- Exits

    async def go_exit(self, wish: Wish) -> str:
        p, here = self.p, areas.known().get(self.area)
        if self.at_home:
            raise Stopped("藏身处没有出口，要出去就点传送点，或者开一张图。")
        if wish.to:
            if wish.to.id == self.area:
                return f"人就在 {wish.to.name}。"
            way = areas.route(self.area, wish.to.id)
            if not way:
                raise Stopped(f"从 {p.whereabouts()} 走不到 {wish.to.name}。")
            if len(way) > MOST_AREAS:
                raise Stopped(
                    f"去 {wish.to.name} 要走过 {len(way)} 个区域，太远了，坐传送点去吧。"
                )
        else:
            way = areas.onward(self.area)
            names = "、".join(one.name for one in way)
            if wish.through and not way:
                back = "、".join(one.name for one in areas.beside(self.area))
                raise Stopped(f"{here.name} 是尽头，往前没有路了，只能回 {back}。")
            if wish.through and len(way) > 1:
                return f"从 {here.name} 往前有 {len(way)} 条路：{names}。说“去 {way[0].name}”，我就走那边。"
        if wish.through:
            self.set_out(f"去 {way[-1].name}")
            for one in way:
                await self.pass_to(one)
            return f"到 {p.whereabouts()} 了。"
        # Of several areas that come next any will do, and so will any exit where the table does not know what comes.
        # Out of a map only its portals lead.
        leads = {way[0].name} if wish.to else {one.name for one in way} or None
        self.set_out(f"去找通到 {way[0].name} 的出口" if wish.to else "去找出口")
        kind, sign = await Walk(self, () if here else {PORTAL}, leads).go()
        if kind == PORTAL:
            return "找到了，就在旁边，是回城的传送门。"
        if sign.name in ("", UNREAD):
            return "找到一个出口，就在旁边，不过没读出它通到哪里。"
        return f"找到出口了，就在旁边，通到 {sign.name}。"

    async def pass_to(self, area: Area) -> None:
        """Goes to the exit to an area beside this one, and through it."""
        p, origin, found = self.p, self.area, None
        if origin == area.id:
            return
        p.companion.show(f"去 {area.name}……")
        if not self.plate(area):
            try:
                found = await Walk(self, (), {area.name}).go()
            except Elsewhere:
                # A click on the ground can have hit the right exit.
                if self.area == area.id and await self.arrive(lambda: True):
                    return
                raise
        for tries in range(MOST_CLICKS):
            with self.names_shown():
                await asyncio.sleep(LABEL_DELAY)
                p.view = await p.look()
                plate = self.plate(area)
                at = plate.at if plate else found and tries and self.spot(found.sign)
                if not at:
                    continue
                self.refused = scene.refusals(p.view.words)
                p.note(f"进出口：{area.name}")
                p.in_front()
                await p.press_button(Action("click", "", "click exit"), at)

            def through() -> bool:
                return self.area != origin

            if await self.arrive(through, THROUGH) or (
                # It takes longer to load.
                through()
                and await self.arrive(through)
            ):
                p.changed = True
                if self.area != area.id and p.whereabouts() != area.name:
                    raise Stopped(f"那个出口通到 {p.whereabouts()}，不是 {area.name}。")
                return
        raise Stopped(f"到了去 {area.name} 的出口旁边，但是没能进去。{self.refusal()}")

    def plate(self, area: Area) -> scene.Thing | None:
        """The plate of the exit to an area, if it can be read."""
        for thing in self.seen.things:
            leads = areas.read(thing.text, self.area) if thing.in_world else None
            if leads and leads.name == area.name:
                return thing
        return None

    def spot(self, sign: Sign) -> Point | None:
        """Where a sign of the last chart is in the window, or None if that is too far away."""
        known = self.remembered()
        if known is None:
            return None
        width, height = self.p.view.size
        way = tuple((a - b) / UNIT for a, b in zip(sign.at, known.at, strict=True))
        at = places.window(way, width / height)
        return at if 0.05 < at[0] < 0.95 and HIGHEST / 2 < at[1] < LOWEST else None

    # ---- Waypoints and towns

    async def go_waypoint(self) -> str:
        """Goes to the waypoint and opens it."""
        p, here = self.p, areas.known().get(self.area)
        if MAP.match(self.area):
            raise Stopped("异界地图里没有传送点，要回去就说“回城”。")
        if here and not here.waypoint:
            raise Stopped(f"{here.name} 里没有传送点。")
        if not find(WAYPOINT, self.seen):
            self.set_out("去找传送点")
        for _ in range(MOST_FALSE):
            sign = None
            if not find(WAYPOINT, self.seen):
                _, sign = await Walk(self, {WAYPOINT}).go()
            if await self.open_waypoint(sign):
                p.changed = True
                return "到传送点了，世界地图已经打开。"
        raise Stopped(NOT_OPENED)

    async def open_waypoint(self, sign: Sign | None) -> bool:
        """Clicks the waypoint, by its name or else by its sign on the small map. False if there is none."""
        p = self.p
        with self.names_shown():
            await asyncio.sleep(LABEL_DELAY)
            p.view = await p.look()
            target = find(WAYPOINT, self.seen)
            if not target:
                return bool(sign) and await self.click_sign(sign, self.world_open)
            p.in_front()
            await p.press_button(Action("click", "", "click waypoint"), target.at)
            await p.settle(p.view, aim=target)
        if not self.world_open():
            raise Stopped("点了传送点，世界地图没有打开。")
        return True

    def world_open(self) -> bool:
        return letters(self.seen.left) == WORLD

    async def click_sign(self, sign: Sign, opened: Callable[[], bool]) -> bool:
        """Clicks where the small map shows something whose name cannot be read. False if nothing has come of that. Then
        something else looked like a sign, and the next walk leaves it alone."""
        p, at = self.p, self.spot(sign)
        if at and not p.taken(at):
            p.note(f"没读出名字，点小地图上标着的地方：({at[0]:.2f}, {at[1]:.2f})")
            p.in_front()
            await p.press_button(Action("click", "", "click sign"), at)
            until = clock() + TRIED
            while clock() < until:
                await asyncio.sleep(LABEL_DELAY)
                p.in_front()
                p.view = await p.look()
                if opened():
                    return True
        p.note("那里什么也没有")
        sign.name = UNREAD
        return False

    async def go_town(self) -> str:
        """Goes back to a town, or to the hideout where only that can be reached."""
        p = self.p
        if self.at_home:
            return "已经在藏身处了，不用回城。"
        if TOWN.match(self.area):
            return f"已经在 {p.whereabouts()} 了，不用回城。"
        p.companion.begin_trade("好，这就回城。先别动鼠标，轻按一下键我就停。")
        if not await self.by_name():
            await self.by_scroll()
        p.changed = True
        return "回到藏身处了。" if self.at_home else f"回到 {p.whereabouts()} 了。"

    async def by_scroll(self) -> None:
        try:
            await super().by_scroll()
        except NoPortal as why:
            self.p.companion.begin_trade(f"{why}{SET_OUT.format('走着回去')}")
            await self.on_foot()

    async def on_foot(self) -> None:
        """Walks to a waypoint, to a portal, or to an exit to a town, whichever comes first, and leaves there. If there
        is no waypoint, the way leads through the areas to the next one."""
        p, false = self.p, 0
        while not TOWN.match(self.area):
            way = areas.refuge(self.area)
            beside = way[:1] or [one for one in areas.beside(self.area) if one.town]
            exits = {one.name: one for one in beside}
            no_waypoint = way or MAP.match(self.area)
            kinds = {PORTAL} if no_waypoint else {WAYPOINT, PORTAL}
            kind, sign = await Walk(self, kinds, set(exits)).go()
            if kind == EXIT:
                await self.pass_to(exits[sign.name])
                continue
            p.view = await p.look()
            if await self.by_name() or await self.by_sign(kind, sign):
                return
            false += 1
            if false == MOST_FALSE:
                raise Stopped(NOT_OPENED)

    async def by_sign(self, kind: str, sign: Sign) -> bool:
        """Leaves where the small map shows a waypoint or a portal. False if there is none."""
        origin, on_foot = self.area, kind == WAYPOINT
        opened = self.world_open if on_foot else lambda: self.area != origin
        if not await self.click_sign(sign, opened):
            return False
        await self.leave(origin, on_foot)
        return True
