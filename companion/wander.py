"""Finds the way where nothing is known yet: to the exits of an area, to its waypoint, and from there back to a town.

The character walks with the left button held and the pointer ahead of it, as players let it walk. The small map in the
corner tells where to go. Several times a second it is added to a chart (chart.py), and there the character goes to
where nobody has been, until there is the sign of an exit or a waypoint. Beside that the whole window is read now and
then: an exit has a plate that says where it leads to, a window can be in the way, and the character can be in trouble.

It only walks. What fights on the way is in clearing.py.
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
    Navigator,
    NoPortal,
    find,
    ready,
)
from companion.ocr import letters, same
from companion.panels import Point
from companion.play import SOMEBODY, Stopped, View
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
# When the button goes up, the character walks on for no longer than this.
RESTS = 1.5
# How fast the character is until that was measured, in a second, and what cannot be true. It is measured whenever the
# character should have come so many pixels of the small map. What stands in the way only makes it slower, so a higher
# speed counts for more than a lower one.
SPEED, SLOWEST, FASTEST = 0.8, 0.3, 2.0
MEASURED, FASTER, SLOWER = 4, 0.3, 0.06
# After the button went up, or after a jump, the character moves in a way of its own for so long, and that says nothing.
OWN_WAY = 1.0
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
# So much of a way it is worth if the character has never been close to anything around a place, and in proportion if it
# has. That counts the most: the small map shows an exit long before the character comes to it, and where it would have
# shown one there is no need to go.
FRESH = 3.0
# Over ground that nobody knows it is about so many times as far to a sign as straight on. And a way that is known is
# better even if it is so much longer.
AROUND, CERTAIN = 1.7, 1.0
# How much of the last directions goes into what counts as the same direction.
KEPT = 0.9

# The character is stuck if it has come no farther than so many pixels of the small map in so many seconds. Or it slides
# to and fro along something, and stays so close to one place. Nobody knows how large the thing is that it cannot get
# past. It is taken for so large at first, and for twice as large each time that the character gets stuck around the
# same place again, but no larger than this. After so many times it gives up.
STANDS, STUCK_AFTER = 3.0, 0.9
SLIDES, SLID_AFTER = 14.0, 2.5
SMALL, LARGE = 0.08, 0.5
# So close to the name of a thing on the ground the button does not go down, in heights of the window. The names move a
# little until then.
NAME_EDGE = 0.015
MOST_STUCK, SAME_PLACE, LATELY = 7, 0.6, 40.0
# If it can go no farther than this between what was taken for something in the way, all of that is forgotten so far
# around it. So many pictures are kept of what the window showed when it did not move at all.
SHUT_IN, AROUND_HERE, KEPT_PICTURES = 0.5, 1.5, 10
# When there is nowhere else to go, the narrowest gaps are tried. So many of them may turn out to be a wall. Then the
# lines around the character are forgotten, but for those that are still there, so many times. And at last all of them.
MOST_SQUEEZED, MOST_RENEWED = 4, 3
# What can be opened, from how far away, and how long that takes.
DOORS = {"door", "gate", "largedoor", "irongate", "barricade"}
DOOR_REACH, OPENS = 0.45, 0.9
# Behind this one there are traps, and nobody gets on there. Its name hangs so high above the ground, and so far around
# it is no way.
TRAPS, HANGS, SHUNS = "Trial of Ascendancy", 0.15, 0.25
# In a map such a trial has another name, and it is behind a portal. The stone beside it opens a window without a title
# that is known, and with that open the character does not walk.
TRIAL, STONE, STONE_WINDOW = "trialof", "ascendancyplaque", "trialplaque"
# The small map can be hidden for so many looks by what flies through the picture, and for so many seconds while an area
# loads. If looks do not fit to the chart so many times in a row, it is begun again.
MOST_HIDDEN, LOADING, LOST = 4, 20.0, 8
# So many windows may open on the way.
MOST_OPENED = 4
# How far the character steps aside to read the plate of an exit, and how often an exit is clicked.
ASIDE, MOST_CLICKS = 0.3, 3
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
# The model must not try that: it clicks on portals, and there are only six.
FIGHTS = re.compile(
    rf"{POLITE}(?: ?(?:打|杀|清|刷|击杀|攻击|消灭)(?:掉|完|光|一?下)*(?:所有|全部|这些|附近的?)*"
    r"(?:小?怪物?|图|地图|boss|首领))+"
    r"(?:去|吧|呗|了|一下|完)*[。.!！]?|"
    rf"{POLITE} ?(?:把|将)?(?:这张|整张|所有|全部|的)*(?:小?怪物?|图|地图)(?:都|全部?)*(?:打|杀|清|刷)(?:光|完|干净|掉)+(?:吧|了)?[。.!！]?|"
    rf"{POLITE} ?全清(?:这张)?(?:地?图)?(?:吧|了)?[。.!！]?|"
    rf"{POLITE} ?只?(?:打|刷|清|做)(?:一下)?(?:高价值|值钱|精华|怪|坩埚|命运|佣兵|首领|boss|目标|和|跟|、|与|的| )+(?:吧|就行)?[。.!！]?|"
    r"(?:please )?(?:fully )?(?:clear|farm)(?: (?:the|this|my))?(?: whole)? map[.!]?|"
    r"kill (?:(?:all|every) )?(?:the )?monsters?[.!]?",
    re.IGNORECASE,
)
SHRINES = re.compile(
    rf"{POLITE} ?(?:去|帮我)?(?:激活|开启|打开|开|点亮|点|摸|拿|吃)(?:掉|一?下)*(?:一?[个座])?(?:所有|全部|附近|旁边|那个?|这个?|的)*"
    r"[个座]?(?:神龛|神坛|圣坛|祭坛)(?:去|吧|呗|了|一下)*[。.!！]?|"
    r"(?:please )?(?:activate|take|click|use) (?:the |all |a |nearby |nearest |next )*shrines?[.!]?",
    re.IGNORECASE,
)
SPARED = re.compile(
    r" ?(?:但是?)?(?:别|不要?|不许|不准)(?:再)?用(?:精华|腐化|瓦尔)*(?:宝珠|残余|残片|遗骸)(?:了|吧)?[。.!！]?$|"
    r" (?:but )?(?:without|do ?n[o']t use)(?: the| any)? (?:vaal orbs?|remnants?(?: of corruption)?)[.!]?$",
    re.IGNORECASE,
)
# "清图，别打首领", "清图，不选命运".
NOT_THE_BOSS = re.compile(
    r" ?(?:但是?)?(?:别|不要?|不许|不准)(?:去|再)?(?:打|进|碰|杀)(?:首领|老怪|boss)(?:房间?)?(?:了|吧)?[。.!！]?$|"
    r" (?:but )?(?:without|skip|do ?n[o']t (?:fight|kill)) the boss[.!]?$",
    re.IGNORECASE,
)
NO_FATES = re.compile(
    r" ?(?:但是?)?(?:别|不要?|不许|不准)(?:去|再)?(?:选|用|碰|召唤)(?:命运|坩埚|fates?)(?:牌|卡)?(?:了|吧)?[。.!！]?$|"
    r" (?:but )?without (?:the )?fates[.!]?$",
    re.IGNORECASE,
)
NO_DUELS = re.compile(
    r" ?(?:但是?)?(?:别|不要?|不许|不准)(?:去|再|和|跟)*(?:打|碰|惹|挑战|理|管)?(?:那?个|那些)?佣兵(?:决斗|打|玩)?(?:了|吧)?[。.!！]?$|"
    r" (?:but )?(?:without|skip|do ?n[o']t (?:fight|challenge)) (?:the |any )?mercenar(?:y|ies)[.!]?$",
    re.IGNORECASE,
)
LEFT_OUT = SPARED, NOT_THE_BOSS, NO_FATES, NO_DUELS
# Every monster, and not only what is worth the way: "把怪打光", "清光地图", "全清".
ALL_OF_IT = re.compile(
    r"光|干净|所有|全部|全清|每[一只个]|\b(?:all|every|whole|full(?:y)?)\b",
    re.IGNORECASE,
)
# Where the character stands in the window.
CHARACTER = 0.5, 0.5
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


class Explored(Stopped):
    """The character has been everywhere it can get to."""


class Walk:
    """The way through one area, from where the character is to the first sign that will do."""

    longest = LONGEST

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
        # Where the character goes, and the places on the way there.
        self.goal: Goal | None = None
        self.way: list[Place] = []
        # In which direction the character walks, as a step of the length 1, and in which it mostly has. (0, 0) while it
        # stands.
        self.going = self.heading = 0.0, 0.0
        # Where names of things on the ground stood when the button was about to go down.
        self.names_there: list[tuple[float, float, float, float]] = []
        # How fast it is, and how far it should have come since the last look, in pixels of the small map. That is
        # counted up to a moment.
        self.speed, self.steps, self.counted = SPEED, (0.0, 0.0), 0.0
        # When the character has moved without the button at last.
        self.free_since = 0.0
        # When the last way was chosen.
        self.planned = 0.0
        # Whether the button is held, and where the pointer was put, on the screen and in the window.
        self.down = False
        self.spot, self.pointed = (0.0, 0.0), (0.0, 0.0)
        # Where the character was lately, for as long as the button is held, and where it got stuck.
        self.moments: collections.deque[tuple[float, Place]] = collections.deque()
        self.stuck: list[tuple[float, Place]] = []
        # Where the button went down at last, and where somebody has answered that.
        self.clicked: Place = 0.0, 0.0
        self.answered: list[Place] = []
        # The doors that were clicked, and those that nobody should go through. And where the exits lead to whose names
        # were read, in that order. The player can see the first ones too.
        self.opened: list[Place] = []
        self.shunned: list[Place] = []
        self.led: list[str] = []
        self.led_at_first = 0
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
        self.unblocked, self.renewed, self.again = False, 0, False
        # The largest share of its life that the character had, and how often it was in danger since.
        self.strongest, self.weak = 0.0, 0
        self.shown, self.told = "", 0.0

    async def go(self) -> Found:
        """Walks until the character is beside such a sign."""
        until, first = clock() + self.longest, True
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
                    self.led_at_first = len(self.led)
                    await asyncio.to_thread(self.plan)
                if found := self.arrived():
                    await self.rest()
                    return found
                if await self.busy():
                    pass
                elif self.stands():
                    await self.get_free()
                elif not await self.read_plate():
                    await self.steer()
                await self.read_on()
                await asyncio.sleep(max(0.0, TICK - (clock() - begin)))
        finally:
            self.halt()
            self.stop_reading()
            self.guide.remember(self.chart)
        minutes = f"走了 {self.longest / 60:.0f} 分钟还没找到，我先停下来。"
        raise Stopped(minutes + self.exits_seen())

    async def busy(self) -> bool:
        """Whether there is something else to do than walking, and does a part of that."""
        return False

    @property
    def holding(self) -> bool:
        """Whether a button of the mouse is down."""
        return self.down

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
        if self.holding and pulled > PULLED:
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
        if not (chart.shown(square, marks) or self.chart.still(marks)):
            # The sign of an exit or a name can hide that of the character, but never all the lines too. If its key was
            # pressed twice, these are not the lines of the large map.
            if self.tabbed < 2 or int(marks.walls.sum()) < chart.SURELY_LINED:
                return False
        self.marks = marks
        if self.known and self.known.still(marks):
            self.chart = self.known
        self.known = None
        before, should = self.chart.at, math.hypot(*self.steps)
        if self.chart.add(marks, self.steps):
            share = math.dist(before, self.chart.at) / max(should, 1)
            # Something in the way makes it slower for a while. But what is far too high has to come down again.
            least = 0.15 if self.speed > 1.5 * SPEED else 0.5
            walks = self.down and clock() - self.free_since > OWN_WAY
            if walks and should > MEASURED and least < share < 3:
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
        for noted in (
            self.moments,
            self.stuck,
            self.opened,
            self.shunned,
            self.answered,
        ):
            noted.clear()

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
            if scene.titled(self.guide.seen):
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
            await self.rest()
            await self.read_names()
            self.learn(self.p.view, self.chart.at)
            if not sign.name and await self.step_aside(sign):
                await self.read_names()
                self.learn(self.p.view, self.chart.at)
            if not sign.name:
                self.p.note("站在出口旁边，没读出它的名字")
                sign.name = UNREAD
            self.planned = 0.0
            return True
        return False

    async def step_aside(self, sign: Sign) -> bool:
        """Takes a step to where the window shows the plate of a sign in front of something else. What hangs over the
        character itself can hide it, or somebody else. False if there is no such place.
        """
        x, y = self.chart.at
        spots = [
            (x + ASIDE * UNIT * math.cos(angle), y + ASIDE * UNIT * math.sin(angle))
            for angle in (n * math.pi / 4 for n in range(8))
        ]
        ways = [self.ways.to(at, ASIDE / 3) for at in spots if self.in_view(sign, at)]
        goal = min(filter(None, ways), key=lambda way: way.distance, default=None)
        if goal is None:
            return False
        self.goal, self.way = goal, self.ways.way(goal.cell)
        until = clock() + RESTS
        while clock() < until and math.dist(self.chart.at, goal.at) > ENDS * UNIT:
            # Nothing else is chosen in the meantime.
            self.planned = clock()
            await self.steer()
            await asyncio.sleep(TICK)
            if not await self.look():
                break
        await self.rest()
        return True

    def far(self, sign: Sign) -> float:
        """How far a sign is from the character, in heights of the window."""
        return math.dist(sign.at, self.chart.at) / UNIT

    def learn(self, view: View, at: Place) -> None:
        """Takes in what could be read in the whole window when the character was at this place."""
        for word in view.words:
            # The game says it in the middle. In the chat anybody can.
            middle = 0.3 < word.centre[0] / view.size[0] < 0.7
            if middle and DEAD.search(word.text):
                raise Dead("角色死了，没法继续走。")
        self.check(view.scene.state)
        for thing in view.scene.things:
            if not thing.in_world:
                continue
            text, wide = letters(thing.text), view.size[0] / view.size[1]
            trial = same(TRAPS, thing.text) or text.startswith(TRIAL)
            trap = trial or text == STONE
            high = HANGS if trial else places.ABOVE_GROUND
            across, down = places.ground(thing.at, wide, high)
            place = at[0] + across * UNIT, at[1] + down * UNIT
            leads = areas.read(thing.text, self.area)
            if trap:
                if all(math.dist(place, one) > PLATE * UNIT for one in self.shunned):
                    what = TRAPS if same(TRAPS, thing.text) else thing.text.title()
                    self.p.note(f"绕开 {what}，里面有机关")
                    self.shunned.append(place)
                    self.planned = 0.0
            elif NAMES.get(text) == WAYPOINT:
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
        if kind == EXIT and name not in self.led:
            self.led.append(name)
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

    async def uncover(self) -> bool:
        """Takes the pointer to the character. What the game says about a monster that essences hold is so large that it
        can cover the small map, for as long as the pointer is on that monster. Whether the small map is there then.
        """
        self.halt()
        self.p.in_front()
        self.pointed = CHARACTER
        control.move_pointer(*self.p.on_screen(CHARACTER))
        await asyncio.sleep(LABEL_DELAY)
        return await self.look()

    async def find_map(self) -> None:
        """The small map cannot be seen, or a window is open. Finds out why, and gets the map back."""
        p, guide, until = self.p, self.guide, clock() + LOADING
        if self.hidden and await self.uncover():
            self.hidden = 0
            return
        while True:
            await self.read_now()
            self.check_area()
            if self.chart.trail:
                self.learn(p.view, self.chart.at)
            if ready(guide.seen) or clock() > until:
                break
            await asyncio.sleep(LABEL_DELAY)
        if await self.late_window():
            self.hidden = 0
            return
        if scene.titled(guide.seen) or self.hidden and scene.covered(guide.seen):
            if self.closed == MOST_OPENED:
                raise Stopped("总有窗口弹出来挡着，我先停下来。")
            self.closed += 1
            self.answered.append(self.clicked)
            p.note(f"关掉挡着的窗口：{scene.summary(guide.seen)}")
            await guide.clear()
        elif self.hidden and self.tabbed < 2:
            # The large map takes the place of the small one. If it was not open, the second try closes it again.
            self.tabbed += 1
            p.note("看不到小地图，按一下 Tab")
            await p.press("tab")
        elif self.hidden and not await self.look():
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
            others = {one.name for one in areas.beside(self.area)}
            others -= set(self.exits or ())
            if others and others <= {one.name for one in self.chart.seen(EXIT)}:
                # Every other one was found.
                return 3
            # It could be the way back.
            back = math.dist(sign.at, self.chart.trail[0]) < ENTRANCE * UNIT
            return 0 if back else 3 if self.exits is None else 1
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

    def in_view(self, sign: Sign, here: Place | None = None) -> bool:
        """Whether the window shows the plate of a sign, in front of all that lies over its lower part. Or whether it
        would do so if the character were here."""
        across, down = (
            (a - b) / UNIT for a, b in zip(sign.at, here or self.chart.at, strict=True)
        )
        width, height = self.p.view.size
        x, y = places.window((across, down), width / height, places.ABOVE_GROUND)
        return 0.05 < x < 0.95 and 0.05 < y < LOWEST

    def plan(self) -> None:
        """Chooses where to go from here."""
        self.planned = clock()
        for place in self.shunned:
            self.chart.shun(place, SHUNS)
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
        self.way = self.ways.way(self.goal.cell) if self.goal else []

    def hints(self) -> list[tuple[int, Sign]]:
        """The same for what has a sign only at the edge of the small map."""
        found = (
            (self.worth(kind, hint), hint)
            for kind in (EXIT, WAYPOINT, PORTAL)
            for hint in self.chart.hinted(kind)
        )
        return [one for one in found if one[0]]

    def choose(self, ways: Ways) -> Goal | None:
        """The best goal: a sign of those that are looked for, one whose name was not read yet, a place where nobody has
        been, and at last an exit whose name nobody could read."""
        signs, goals = self.signs(), ways.goals()
        reached: dict[int, list[Goal]] = {3: [], 2: [], 1: []}
        leads: dict[int, list[Place]] = {3: [], 2: [], 1: []}
        for worth, _, sign in signs:
            leads[worth].append(sign.at)
            if goal := ways.to(sign.at, PLATE if sign.guessed else TOUCHED):
                reached[worth].append(goal)
        for worth, hint in self.hints():
            leads[worth].append(hint.at)
        for worth in (3, 2):
            # Nobody goes a long way around if it can be shorter through where nobody has been.
            ways_there = [(self.cost(goal), goal) for goal in reached[worth]]
            if leads[worth]:
                ways_there += [
                    (self.cost(goal) + AROUND * far + CERTAIN * UNIT, goal)
                    for goal in goals
                    for far in [min(math.dist(goal.at, at) for at in leads[worth])]
                ]
            if ways_there:
                return min(ways_there, key=lambda one: one[0])[1]
        if goals:
            entry = self.chart.trail[0]
            fresh = self.chart.fresh([goal.at for goal in goals])
            ranks = [
                self.cost(goal)
                - UNIT * FRESH * new
                - UNIT * LENGTH * min(goal.length / UNIT, LONG_ENOUGH)
                - OUT * math.dist(goal.at, entry)
                for goal, new in zip(goals, fresh, strict=True)
            ]
            return goals[ranks.index(min(ranks))]
        return min(reached[1], key=lambda goal: goal.distance, default=None)

    def cost(self, goal: Goal) -> float:
        """What it takes to get to a goal, in pixels of the small map."""
        across, down = (a - b for a, b in zip(goal.at, self.chart.at, strict=True))
        along = across * self.heading[0] + down * self.heading[1]
        turn = 1 - along / (math.hypot(across, down) or 1) if any(self.heading) else 0
        more = TURN * turn + KNOWN * goal.ends + DOUBTED * (not goal.sure)
        return goal.distance + UNIT * more

    # ---- Walking

    async def steer(self) -> None:
        """Leads the character towards the next place on its way."""
        here = self.chart.at
        aim = self.ways.ahead(self.way, here) if self.goal else self.get_going()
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
            # The click must not hit anything that has a name, or that leads away from here.
            await self.see_names()
            at = p.beside(math.atan2(down, across), self.free)
            self.spot, self.clicked = p.on_screen(at), self.place(at)
            p.in_front()
            await control.hold_button(*self.spot)
            self.down = True
            self.moments.clear()
        self.count()
        self.pointed, self.going = at, way

    async def see_names(self) -> None:
        """Looks for the names of things on the ground just now. They can have dropped after the window was read, and
        what the player does not want would lie in the inventory for good."""
        self.names_there = []
        find = getattr(getattr(self.p.companion, "looter", None), "names_in", None)
        if find is None:
            return
        try:
            shown = await asyncio.to_thread(self.p.desktop.view, self.p.process)
            self.names_there = await asyncio.to_thread(find, shown.image)
        except Exception as error:
            self.p.note(f"没看清地上的名字：{error!r}")

    def on_name(self, at: Point) -> bool:
        """Whether a click there would pick something up."""
        beside = NAME_EDGE * self.p.view.size[1] / self.p.view.size[0]
        return any(
            left - beside < at[0] < right + beside
            and top - NAME_EDGE < at[1] < bottom + NAME_EDGE
            for left, top, right, bottom in self.names_there
        )

    def pointer(self, way: Place, far: float) -> Point:
        """Where the pointer has to be in the window so that the character walks in a direction."""
        width, height = self.p.view.size
        while True:
            at = places.window((way[0] * far, way[1] * far), width / height)
            if HIGHEST < at[1] < LOWEST or far < CLOSEST / 2:
                return at
            far -= 0.01

    def place(self, at: Point) -> Place:
        """The place on the chart that a point of the window shows."""
        width, height = self.p.view.size
        across, down = places.ground(at, width / height, above=0)
        return self.chart.at[0] + across * UNIT, self.chart.at[1] + down * UNIT

    def free(self, at: Point) -> bool:
        """Whether a click there only makes the character walk."""
        place, signs = self.place(at), itertools.chain(*self.chart.signs.values())
        ground = HIGHEST < at[1] < LOWEST and not self.p.taken(at)
        those = [*self.shunned, *(sign.at for sign in signs)]
        clear = all(math.dist(one, place) > TOUCHED * UNIT for one in those)
        alone = all(math.dist(one, place) > SOMEBODY * UNIT for one in self.answered)
        return ground and clear and alone and not self.on_name(at)

    def halt(self) -> None:
        """Lets go of the button, and of the key for the names."""
        self.free_since = clock()
        if self.down:
            self.down = False
            control.let_go(*self.spot)
        if self.named is not None:
            self.named = None
            self.p.release("alt")
        self.count()
        self.going = 0.0, 0.0
        self.moments.clear()

    async def rest(self) -> None:
        """Lets the character come to a stand. Without the button it still walks to where the pointer was, so that comes
        back to it first."""
        if self.down:
            self.pointed = 0.5, 0.5
            self.spot = self.p.on_screen(self.pointed)
            control.lead_to(*self.spot)
            await asyncio.sleep(TICK)
        self.halt()
        until, stood = clock() + RESTS, 0
        while stood < 2 and clock() < until:
            at = self.chart.at
            await asyncio.sleep(TICK)
            if not await self.look():
                break
            stood = stood + 1 if math.dist(at, self.chart.at) < 1 else 0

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
        elif self.renewed < MOST_RENEWED:
            self.renewed += 1
            self.p.note("附近没有路了，把这一带重新看一遍")
            self.chart.forget(self.marks, nearby=True)
        elif not self.again:
            self.again = True
            self.p.note("能走到的地方都走过了，重新拼一遍")
            self.chart.forget(self.marks)
        else:
            raise Explored(f"能走到的地方都走过了，没找到要找的。{self.exits_seen()}")
        return here

    def stands(self) -> bool:
        """Whether the character does not come on although the button is held."""
        moments = self.moments
        while len(moments) > 2 and moments[-1][0] - moments[1][0] > SLID_AFTER:
            moments.popleft()
        return self.down and (
            self.stays(STUCK_AFTER, STANDS) or self.stays(SLID_AFTER, SLIDES)
        )

    def stays(self, seconds: float, reach: float) -> bool:
        """Whether the character was so close to one place for so long."""
        moments = self.moments
        if not moments or moments[-1][0] - moments[0][0] < seconds:
            return False
        lately = [at for when, at in moments if moments[-1][0] - when <= seconds]
        middle = _middle(lately)
        return all(math.dist(at, middle) < reach for at in lately)

    async def get_free(self) -> None:
        """Opens a door, or looks for a way around what the small map does not show."""
        way, here = self.going, self.chart.at
        if slid := not self.stays(STUCK_AFTER, STANDS):
            # Where it goes at the moment says nothing. What it cannot get past is between the middle of these places
            # and where the way goes on.
            here = _middle([at for _, at in self.moments])
            beyond = (at for at in self.way if math.dist(at, here) > 2 * SLIDES)
            if aim := next(beyond, None):
                way = aim[0] - here[0], aim[1] - here[1]
        await self.read_names()
        shunned = len(self.shunned)
        self.learn(self.p.view, self.chart.at)
        self.planned = 0.0
        if scene.titled(self.guide.seen):
            await self.find_map()
            return
        if any(letters(one.text) == STONE_WINDOW for one in self.guide.seen.things):
            self.p.note("关掉试炼石碑的窗口")
            self.p.in_front()
            await self.p.press("space")
            self.answered.append(self.clicked)
            return
        if scene.covered(self.guide.seen) and await self.hush():
            return
        if len(self.shunned) > shunned:
            return
        self.stuck[:] = [one for one in self.stuck if clock() - one[0] < LATELY]
        times = sum(math.dist(at, here) < SAME_PLACE * UNIT for _, at in self.stuck)
        self.stuck.append((clock(), here))
        if times + 1 >= MOST_STUCK:
            raise Stopped(
                "角色走不动了，可能被怪物围住，或者有东西挡着。处理一下再叫我继续。"
            )
        if not slid and times == 0:
            if await self.late_window():
                return
            # Some windows have no title that is known, and with one open the character does not move at all.
            self.p.note(
                f"站着没动，按空格关掉可能挡着的窗口：{scene.summary(self.guide.seen)}"
            )
            self.p.in_front()
            await self.p.press("space")
        elif not slid and times == 1:
            self.keep_stuck()
        if not await self.open_door():
            self.squeezed += bool(self.ways and self.ways.narrow)
            self.p.note("走不动，换条路" if not slid else "来回蹭着走不过去，换条路")
            self.chart.block(way, min(SMALL * 2 ** (times + slid), LARGE), here)
            if times > 1 and self.shut_in():
                self.p.note("被自己记下的障碍围住了，忘掉这一带的障碍")
                self.chart.unblock(self.chart.at, AROUND_HERE)

    def shut_in(self) -> bool:
        """Whether what was taken for something in the way leaves the character nowhere to go."""
        return self.chart.ways().reach() < SHUT_IN * UNIT

    async def late_window(self) -> bool:
        """Does what there is to do in a window that has opened late. False if there is none."""
        return False

    def keep_stuck(self) -> None:
        """Keeps what the window shows, to find out later why the character did not move."""
        self.keep("stuck", self.p.view.picture.jpeg, "还是没动")

    def keep(self, folder: str, jpeg: bytes, why: str) -> None:
        """Keeps a picture in a folder of the results, and the last few before it."""
        folder = PICTURE.parent / folder
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}.jpg"
            path.write_bytes(jpeg)
            for old in sorted(folder.glob("*.jpg"))[:-KEPT_PICTURES]:
                old.unlink()
            self.p.note(f"{why}，存了一张截图：{folder.name}/{path.name}")
        except (OSError, AttributeError) as error:
            self.p.note(f"没能存下截图：{error!r}")

    async def hush(self) -> bool:
        """Ends a conversation. False if there is none: loose words can be anywhere in the world."""
        said = scene.summary(self.guide.seen)
        self.p.in_front()
        await self.p.press("space")
        if scene.covered(self.guide.seen):
            return False
        self.p.note(f"关掉对话：{said}")
        self.answered.append(self.clicked)
        return True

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
        signs = [one[::2] for one in self.signs()]
        if near := [worth for worth, sign in signs if self.aimed_at(sign)]:
            text = (
                "看到了，走过去……" if near[0] == 3 else "看到一个出口，去看看通到哪里……"
            )
        elif leads := [worth for worth, _ in signs + self.hints() if worth > 1]:
            what = "要找的" if max(leads) == 3 else "一个出口"
            text = f"小地图上标着{what}，往那边找路……"
        else:
            text = "跟着小地图找路……"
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

    def exits_seen(self, but: str = "") -> str:
        """The exits that were found on the way, in words for the player. If the right one was found, only those that
        are news."""
        names = self.led[self.led_at_first :] if but else self.led
        others = "、".join(name for name in names if name != but)
        return f"路上见到的出口通到：{others}。" if others else ""


def _middle(those: list[Place]) -> Place:
    return (
        sum(x for x, _ in those) / len(those),
        sum(y for _, y in those) / len(those),
    )


class Dead(Stopped):
    """The character has died."""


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
        # "清图，别用宝珠" keeps the Vaal Orbs.
        plain, spared = re.sub(r"[\s,，]+", " ", words.strip()), set()
        while found := next(
            filter(None, (one.search(plain) for one in LEFT_OUT)), None
        ):
            spared.add(found.re)
            plain = plain[: found.start()]
        if FIGHTS.fullmatch(plain):
            # That module is made of this one.
            from companion import clearing

            orbs, boss, fates, duels = (one not in spared for one in LEFT_OUT)
            every = ALL_OF_IT.search(plain) is not None
            try:
                return await clearing.clear(self, orbs, boss, fates, every, duels)
            except Dead:
                await self.go_home()
                return "角色死了，已经在城镇复活，回到藏身处了。这张图没打完。"
        if SHRINES.fullmatch(plain):
            from companion import clearing

            return await clearing.shrines(self)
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
        walk = Walk(self, () if here else {PORTAL}, leads)
        kind, sign = await walk.go()
        if kind == PORTAL:
            return "找到了，就在旁边，是回城的传送门。"
        if sign.name in ("", UNREAD):
            return "找到一个出口，就在旁边，不过没读出它通到哪里。"
        others = walk.exits_seen(but=sign.name)
        return f"找到出口了，就在旁边，通到 {sign.name}。{others}"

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

            if await self.arrive(through, THROUGH):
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
            await self.open_world(target)
        return True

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
        if not self.at_home:
            return f"回到 {p.whereabouts()} 了。"
        # Back from a map, the loot goes into the stash, unique items identified first.
        stower = getattr(p.companion, "stower", None)
        tidied = await stower.clean() if stower is not None else ""
        return f"回到藏身处了。{tidied}"

    async def by_scroll(self) -> None:
        try:
            await super().by_scroll()
        except NoPortal as why:
            self.p.note(f"{why}走着回去")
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
