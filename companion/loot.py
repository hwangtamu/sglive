"""Picks up what is worth it from the ground: currency, maps and unique items.

The player's filter says what that is. It writes the names of such things in colours of their own, by which labels.py
finds them, and each name is read before anything is clicked. That happens once, when the player asks for it, or for as
long as it is switched on. Then the player plays, and the program only takes the mouse while the player's hands rest.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Container, Iterable, Mapping
from dataclasses import dataclass
from typing import NamedTuple

from companion import control, filters, ocr, scene, wishes
from companion import labels as plates
from companion.exchange import ALIKE, Point, alike, number
from companion.filters import CURRENCY, MAP, UNIQUE, USUAL_INK, Look
from companion.labels import Box, Label
from companion.trade import Hands, Trader, Trouble
from companion.wishes import Wish
from PIL import Image

clock = time.monotonic

# What the words ask for: to pick up what lies there now, to go on with it, to end that, and what it has brought so far.
ONCE, FOLLOW, STOP, TOLD = "once", "follow", "stop", "told"
PICKS = "(?:捡(?!漏)|拣|拾取|拾起|(?<!收)拾)"
ALWAYS = "自动|一直|持续|不停|随时|顺手|沿途|路上|路过|边[打跑走刷]边|[看见遇碰][见到](?=.*就)"
OFF = "停止|停下|停|关闭|关掉|关|结束|取消"
ENDS = f"(?:{OFF}|别再?|不要再?|不用再?|不再?)(?:{ALWAYS})?{PICKS}|{PICKS}(?:功能|模式)?(?:{OFF})"
SO_FAR = f"{PICKS}(?:起来|到|了)+些?(?:什么|啥|多少|哪些)"
UNIQUES = "(?:暗金|传奇|橙装|橙色)(?:的|色)?(?:装备|物品|东西|道具)?"
MONEY = "通货|货币"
MAPS = "(?:异界)?地图(?!碎片|[里中内上装])"
# What is currency here too, but no item that wishes.py knows: what players call it, and what is in all of its names.
GOODS = {
    "丝线": (r"丝线|threads?(?![a-z])", r"\bThread\b"),
    "地图碎片": ("(?:地图)?碎片", r"\bFragment\b"),
}
# These say nothing about what is to be picked up.
FILLERS = (
    "(?:地上|地面上?|地下|脚下|附近|周围|旁边|身边|眼前|屏幕上?|掉落?|落|爆)(?:出来|出|下来|下)?(?:的|了)?|"
    f"{PICKS}(?:起来?|上来?|回来|到|走|光|完|干净)*|一下|一遍|功能|模式|开始|开启|打开|启动|继续|"
    "(?:到|进|放进|放到)?(?:我的?)?背?包里?|有用的?|值钱的?|只(?:要|用)?|就|(?<!除)了|吧|啊|呢"
)
# With one of these the words are about something else, or a part of them would be left undone.
ELSE = f"仓库|金币|黄金|任务|地图(?=[里中内上装])|{wishes.TURN}|{wishes.ASKED}"
ENGLISH = (
    (
        r"\b(?:auto(?:matic(?:ally)?)?|keep(?:\s+on)?)[\s-]*(?:loot|pick)(?:ing)?(?:[\s-]*up)?\b",
        "自动捡",
    ),
    (r"\b(?:loot|pick)(?:ing|ed)?(?:[\s-]*up)?\b", "捡"),
    (r"\b(?:stop|end|disable|turn\s+off|do\s*n[o']t)\b", "停止"),
    (r"\b(?:start|begin|enable|turn\s+on|only|please)\b|\ball\s+(?:the\s+)?", " "),
    (r"\b(?:from|off|on)\s+the\s+(?:ground|floor)\b", "地上的"),
    (r"\buniques?(?:\s+(?:items?|gear|equipment))?\b", "暗金"),
    (r"\bcurrency\b", "通货"),
    (r"\bmaps?\b(?!\s+device)", "地图"),
    (r"\b(?:the|items?|stuff|things?|everything|drops?)\b", " "),
    (r"\s*(?:\band\b|&)\s*", "和"),
)

# "4X CHAOS ORB"
COUNT = re.compile(r"^\W*(\d[\d.,]*)\s*[xX×]\s*")
# "MAP (TIER 7)". Its letters are small, and "TIER" is misread at times.
A_MAP = re.compile(r"\bmap\W*[a-z]{0,5}\W*(\d{1,2})\b", re.IGNORECASE)
# Nothing that can be picked up has a shorter name.
SHORTEST = 4
# If so many of the rules with one look are for unique items, a name with this look is one.
MOSTLY = 0.8
# What the game's own colours mean, on their ground that lets the world shine through. Those of currency are those of
# much else.
BLACK, WHITE = (0, 0, 0), (255, 255, 255)
USUAL = {(USUAL_INK[UNIQUE], BLACK): UNIQUE, (USUAL_INK[CURRENCY], BLACK): ""}
# The title of the inventory is so far from the right edge and from the top, and those of windows over the whole screen
# stand in the middle. So much of the picture around them is read: to both sides, and above and below. A window on a Mac
# can have a bar above that, which is so high.
TITLE, WIDE_TITLE, TITLE_REACH, BARS = (0.307, 0.064), 0.062, (0.1, 0.022), (0, 0.026)

# Where the character stands, and how far around it something lies near. In heights of the window, as all that follows.
HERE, NEAR = (0.5, 0.5), 0.3
# A name that has moved farther than this between two looks does not stand still. So far it can jump when the game puts
# the names of things that lie together into another order, and no character is so fast.
STOOD, JUMP, FASTEST = 0.006, 0.2, 0.3
# How long the player's hands have to rest before the program takes the mouse for what lies near, and for the rest. The
# character then walks away from where the player has left it.
SHORT_REST, LONG_REST = 0.25, 1.2
# How often it looks at the player's hands, how often at the ground, and how often if it has to read all of the screen
# for that. The filter is looked up again after so long.
EVERY, LOOKS, READS, LEARNS = 0.05, 0.3, 1.5, 10.0
# How long the character can need for the way, how long a name can stand still before the click has failed, and how
# often a click is tried.
WALK, STAYS, TRIES = 6.0, 0.8, 2
# A name that is not found for so long is gone if it was so close to the character. On the way there it can also be
# hidden for a moment, so then it takes longer.
GONE, BESIDE, HIDDEN = 0.1, 0.2, 1.5
# A character that has to walk to what was clicked is on its way after so long.
STARTS = 0.25
# What was seen before can be out of view once the character stands somewhere else. Then it goes back, so far with each
# step, and so often. How long it looks out for it after each of them.
STEP, STEPS, ARRIVES = 0.3, 4, 1.0
# If a name stands there, it tries other ways. Each number makes the way shorter, or turns it.
DETOURS = 1, 0.8, 1 + 0.3j, 1 - 0.3j, 0.6, 1 + 0.6j, 1 - 0.6j, 0.4
# So many different things that stay on the ground mean that nothing fits into the inventory any more.
MOST_REFUSED = 3
# How long picking up once can take, and how long it takes until everything stands still.
MOST_SECONDS, SETTLES = 90, 3.0
# After an error it rests so long, and after so many of them in a row it ends.
PAUSE, MOST_ERRORS = 5.0, 5

BOTH = "通货、地图和暗金装备"
STARTED = (
    "自动拾取开了，我会捡{what}。你站住、手里没按着东西的时候我才动鼠标，你一动我就让开。"
    "不要了就说“停止自动拾取”。"
)
LATER = "现在不在野外，进了地图才开始捡。"
STOPPED, NOT_ON = "自动拾取关了。", "自动拾取本来就没开。"
PICKED, NOTHING_YET = "捡起来的有：{what}。", "还没捡到什么。"
NOTHING = "地上没看到{what}。"
STAYED = "{what}捡不起来，背包可能放不下了。"
LOST = "刚才还看到{what}，走开以后没再找到。"
FULL = "有几样东西都捡不起来，背包可能满了，自动拾取先关掉。清理好背包再说“自动拾取”。"
COVERED = "背包或者别的窗口开着，捡起来的东西会挂在鼠标上。关掉它再说一次。"
UNSTEADY = "画面一直在动，点不准，我先不捡了。等角色站住再说一次。"
FAILING = "自动拾取一直出错，我先把它关掉。"
NO_READER = "要自动拾取，得先装上认字的组件，命令写在日志里了。"


class Taste(NamedTuple):
    """What the player wants to have picked up."""

    uniques: bool = True
    maps: bool = True
    # All currency, or else only what the wish names.
    currency: bool = True
    wish: Wish = Wish("name", "")
    # Which of GOODS it names.
    goods: tuple[str, ...] = ()

    def wants(self, kind: str, name: str) -> bool:
        if kind == UNIQUE:
            return self.uniques
        if kind == MAP:
            return self.maps
        if wishes.stays(name, self.wish.without):
            return False
        return (
            self.currency
            or any(re.search(GOODS[one][1], name) for one in self.goods)
            or not wishes.names_nothing(self.wish)
            and self.wish.means(name)
        )

    def __str__(self) -> str:
        """What to call it."""
        named = [
            *map(wishes.spoken, self.wish.items),
            *self.wish.kinds,
            *self.goods,
        ]
        if self.currency:
            named = ["通货"]
        elif not (named or wishes.names_nothing(self.wish)):
            named = ["你说的精华"]
        if self.maps:
            named.append("地图")
        if self.uniques:
            named.append("暗金装备")
        without = [
            wishes.spoken(one) if isinstance(one, str) else "你说的精华"
            for one in self.wish.without
        ]
        said = "、".join(named[:-1]) + "和" * (len(named) > 1) + named[-1]
        return said + (f"（{'、'.join(without)}除外）" if without else "")


class Order(NamedTuple):
    """What the words of the player ask for."""

    what: str
    taste: Taste = Taste()


PRECIOUS = re.compile(
    r"divine|mirror|exalted|annulment|fracturing|hinekora|tainted|essence|thread",
    re.IGNORECASE,
)


class Drop(NamedTuple):
    """Something on the ground that is wanted."""

    label: Label
    kind: str
    # Its English name, as it is written everywhere else, and how many of it lie there.
    name: str
    count: int = 1

    @property
    def at(self) -> Point:
        return self.label.at

    def same(self, other: Drop) -> bool:
        return self[1:] == other[1:]


def hear(text: str) -> Order | None:
    """What is to be picked up. None if the words are about something else, or not all of them are known."""
    plain = _chinese(text)
    if not re.search(PICKS, plain) or re.search(wishes.ADVICE, plain):
        return None
    if re.search(SO_FAR, plain):
        return Order(TOLD)
    if re.search(ELSE, plain):
        return None
    always = re.search(ALWAYS, plain)
    rest, ends = re.subn(ENDS, " ", plain)
    rest = re.sub(f"{ALWAYS}|{FILLERS}", " ", rest)
    rest, uniques = re.subn(UNIQUES, " ", rest)
    rest, maps = re.subn(MAPS, " ", rest)
    rest, currency = re.subn(MONEY, " ", rest)
    goods = []
    # The longest first, because one of them is a part of another.
    for one in sorted(GOODS, key=len, reverse=True):
        rest, found = re.subn(GOODS[one][0], " ", rest, flags=re.IGNORECASE)
        goods += [one] * bool(found)
    wish = wishes.about(rest)
    if wish.rest:
        return None
    named = bool(goods) or not wishes.names_nothing(wish)
    if ends:
        # "不要捡混沌石" is about nothing but these.
        return None if named or uniques or maps or currency else Order(STOP)
    everything = not (uniques or maps or currency or named)
    taste = Taste(
        bool(uniques) or everything,
        bool(maps) or everything,
        bool(currency) or everything,
        wish,
        tuple(goods),
    )
    return Order(FOLLOW if always else ONCE, taste)


def _chinese(text: str) -> str:
    """An English request in the words of a Chinese one."""
    for english, chinese in ENGLISH:
        text = re.sub(english, chinese, text, flags=re.IGNORECASE)
    # No space is left between two of these words.
    return re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)


@dataclass
class Spot:
    """Something near the character, while one thing after the other is clicked."""

    drop: Drop
    # Whether it was clicked, and since when it is not seen any more.
    clicked: bool = False
    missing: float | None = None


class Looter:
    """Picks up what lies on the ground."""

    def __init__(
        self,
        trader: Trader,
        show: Callable[[str], None],
        note: Callable[[str], None],
        playing: Callable[[], tuple[int, str] | None],
        reader: filters.Reader | None = None,
    ) -> None:
        self.trader, self.show, self.note = trader, show, note
        # The process of the game and the area, while the player plays there and has asked for nothing else.
        self.playing = playing
        self.reader = reader or filters.Reader()
        # The filter that the rest was made of, what each look can be, and the names of all currency by their letters.
        # What was read is kept too, because the same name is seen many times.
        self.filter: filters.Filter | None = None
        self.learnt = -math.inf
        # Where the pointer was in the last picture. The name under it looks different.
        self.over: Point | None = None
        self.looks: dict[Look, str] = {}
        # The looks that a map can have, even if other things share them.
        self.map_looks: set[Look] = set()
        # The looks of everything that the filter shows.
        self.every: list[Look] = []
        self.names: dict[str, str] = {}
        self.read: dict[tuple[str, bool], str] = {}
        # What is picked up while the player plays, and the task that does it.
        self.taste: Taste | None = None
        self.task: asyncio.Task[None] | None = None
        # What was picked up since then, and what stayed on the ground of this area.
        self.got: Counter[tuple[str, str]] = Counter()
        self.area, self.refused = "", set[str]()
        # What was picked up by the last `clear`.
        self.just: Counter[tuple[str, str]] = Counter()
        # What the last look showed while it waited for something to be gone.
        self.seen_last: list[Drop] = []
        # Where the pointer was in the last look, and since when it is there.
        self.pointer, self.rests = (0.0, 0.0), 0.0

    async def answer(
        self, words: str, process: int, begin: Callable[[], None]
    ) -> str | None:
        """Does what the words ask for, and gives what to say then. None if they are about something else, or if only
        the model can do it.

        `begin` is called before the first click.
        """
        order = hear(words)
        if order is None:
            return None
        if order.what == STOP:
            return self.stop()
        if order.what == TOLD:
            return self.told()
        if not await asyncio.to_thread(ocr.ready):
            if order.what == ONCE:
                # The model can do that too, by what it sees in a picture.
                return None
            self.note(ocr.MISSING)
            return NO_READER
        if order.what == FOLLOW:
            return self.start(order.taste)
        self.trader.attach(process)
        begin()
        try:
            return await self.clear(order.taste)
        except Trouble as trouble:
            self.note(f"捡东西停下来了：{trouble}")
            return str(trouble)

    # While the player plays.

    def start(self, taste: Taste) -> str:
        """Switches it on, or changes what is picked up."""
        self.taste, self.got, self.refused = taste, Counter(), set()
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.follow())
        self.note(f"自动拾取开了：{taste}")
        later = "" if self.trader.in_the_wild() else LATER
        return STARTED.format(what=taste) + later

    def stop(self) -> str:
        """Switches it off. Gives a report."""
        if self.task is None or self.task.done():
            return NOT_ON
        self.task.cancel()
        self.taste = None
        self.note("自动拾取关了")
        return STOPPED + (self.told() if self.got else "")

    def told(self) -> str:
        """What was picked up so far."""
        return PICKED.format(what=listed(self.got)) if self.got else NOTHING_YET

    @property
    def on(self) -> bool:
        return self.task is not None and not self.task.done()

    async def follow(self) -> None:
        """Picks up what is wanted whenever the player's hands rest."""
        touched, looked, errors = clock(), 0.0, 0
        while self.taste:
            await asyncio.sleep(EVERY)
            place = self.playing()
            if place is None or self.trader.desktop.pressing():
                touched = clock()
                continue
            pause = LOOKS if self.looks or self.filter is None else READS
            if clock() - touched < SHORT_REST or clock() - looked < pause:
                continue
            process, area = place
            if area != self.area:
                self.area, self.refused = area, set()
            looked = clock()
            try:
                if await self.pick(Hands(self.trader.desktop, process), touched):
                    # There can be more of it.
                    looked = 0.0
                errors = 0
            except Trouble:
                # The game is no longer in front, or it shows nothing.
                touched = clock()
            except Exception as error:
                errors += 1
                self.note(f"自动拾取出错：{error!r}")
                if errors == MOST_ERRORS:
                    self.show(FAILING)
                    return
                await asyncio.sleep(PAUSE)
            if len(self.refused) >= MOST_REFUSED:
                self.note(FULL)
                self.show(FULL)
                return

    async def pick(self, hands: Hands, touched: float) -> bool:
        """Picks up one thing, if there is one within reach. Gives whether it did. The player's hands rest since
        `touched`."""
        drops = await self.look(hands, self.taste)
        if math.dist(hands.pointer, self.pointer) > STOOD:
            self.pointer, self.rests = hands.pointer, clock()
        if not all(0 < share < 1 for share in hands.pointer):
            # The player does something beside the game.
            return False
        resting = clock() - max(touched, self.rests) > LONG_REST
        drops = [drop for drop in drops if drop.name not in self.refused]
        if not resting:
            drops = [drop for drop in drops if far(drop.at, hands) < NEAR]
        if not drops:
            return False
        drop = drops[0]
        for tries in range(TRIES):
            if tries:
                # The character may have come closer.
                drop = nearest(await self.look(hands, self.taste), drop)
            drops = await self.look(hands, self.taste, sure=True)
            now = nearest(drops, drop) if drop else None
            if now is None or far(now.at, hands, drop.at) > STOOD or self.touched():
                # It moves, so the character is on its way, or the player does something else.
                return False
            back = hands.pointer
            await hands.click(now.at)
            hands.move(back)
            # The player has not pressed this button.
            self.trader.desktop.pressing()
            taken, _ = await self.gone(hands, now, drops, self.touched)
            if taken is None:
                return False
            if taken:
                self.note(
                    f"自动捡起来了：{listed({(drop.kind, drop.name): drop.count})}"
                )
                self.got[drop.kind, drop.name] += drop.count
                return True
        self.refused.add(drop.name)
        said = STAYED.format(what=called(drop.kind, drop.name))
        self.note(said)
        self.show(said)
        return False

    def touched(self) -> bool:
        """Whether the player does something else."""
        return self.playing() is None or self.trader.desktop.pressing()

    # When the player asks for it.

    async def clear(self, taste: Taste) -> str:
        """Picks up all that can be seen. Gives a report."""
        hands, until = self.trader.hands, clock() + MOST_SECONDS
        # Whoever ends this early can still see what there is so far.
        got = self.just = Counter[tuple[str, str]]()
        failed: Counter[str] = Counter()
        refused: dict[str, str] = {}
        # What was seen before, by where it has to be now.
        others: list[Drop] = []
        self.show("看看地上有什么……")
        before: list[Drop] = []
        # The names of what is not clicked in a row any more.
        alone: set[str] = set()
        while clock() < until and len(refused) < MOST_REFUSED:
            began = clock()
            drops = await self.settled(hands, taste, refused, before)
            before = []
            # What is still in view was seen again, or it is gone.
            others = [
                one
                for one in others
                if one.name not in refused and not visible(one, hands)
            ]
            if not drops:
                if others and await self.goes_back(hands, taste, refused, others):
                    continue
                break
            near = [
                one
                for one in drops
                if far(one.at, hands) < BESIDE and one.name not in alone
            ]
            if len(near) > 1 and near[0] is drops[0]:
                # Whatever stays there in spite of it is clicked on its own.
                alone.update(one.name for one in near)
                self.show(f"连着捡脚边的 {len(near)} 样东西……")
                step = await self.burst(hands, taste, near, drops, got)
                away = [one for one in drops if one not in near]
                others = [_moved(one, (0, 0), step) for one in (*away, *others)]
                continue
            drop = drops[0]
            self.show(f"去捡{called(drop.kind, drop.name)}……")
            clicked = clock()
            await hands.click(drop.at)
            taken, at = await self.gone(hands, drop, drops)
            # The character has walked, even if it could not pick it up.
            rest = drops[1:] if taken else drops
            others = [_moved(one, drop.at, at) for one in (*rest, *others)]
            if taken:
                failed.pop(drop.name, None)
                got[drop.kind, drop.name] += drop.count
                # The picture that showed that it is gone shows where the others are now.
                before = self.seen_last
                self.note(
                    f"捡起来了：{listed({(drop.kind, drop.name): drop.count})}"
                    f"（看准 {clicked - began:.1f} 秒，点击到捡起 {clock() - clicked:.1f} 秒）"
                )
            elif taken is False:
                failed[drop.name] += 1
                if failed[drop.name] == TRIES:
                    refused[drop.name] = called(drop.kind, drop.name)
        said = PICKED.format(what=listed(got)) if got else ""
        if refused:
            said += STAYED.format(what="、".join(refused.values()))
        if others and len(refused) < MOST_REFUSED:
            lost = dict.fromkeys(called(one.kind, one.name) for one in others)
            said += LOST.format(what="、".join(lost))
        return said or NOTHING.format(what=taste)

    async def burst(
        self,
        hands: Hands,
        taste: Taste,
        near: list[Drop],
        drops: list[Drop],
        got: Counter[tuple[str, str]],
    ) -> Point:
        """Clicks what lies `near` the character in a row, without waiting until each of them is gone. What is gone at
        the end is added to `got`. Gives how far everything has moved. `drops` is all that is wanted here.

        A click while the character walks would end that walk, so nothing is clicked while the picture moves. Names
        change places when one of them goes. So the pointer is there first, and then a look tells what it is on.
        """
        began, spots = clock(), [Spot(one) for one in near]
        before, way, moved = drops, (0.0, 0.0), (0.0, 0.0)
        aside, until = False, clock() + SETTLES
        # What was clicked last, when, how far everything has moved since then, and since when it stands still.
        last: Spot | None = None
        pressed, walked, stood = began, (0.0, 0.0), began
        try:
            while clock() < until:
                left = [one for one in spots if not one.clicked and not one.missing]
                if left:
                    hands.move(left[0].drop.at)
                    await asyncio.sleep(control.HOVER_S)
                elif not aside:
                    # What the game tells about a thing under the pointer can hide the names around it.
                    hands.move(await self.free(hands, (0, BESIDE)))
                    aside = True
                await asyncio.sleep(0 if left else EVERY)
                # Reading takes a while, so what counts is when the picture was taken.
                taken = clock()
                now = await self.look(hands, Taste())
                step = shift(before, now, way, hands)
                way = step or (0.0, 0.0)
                moved, walked = _on(moved, way), _on(walked, way)
                before = now or before
                follow(spots, now, way, hands)
                if (now and not step) or far(way, hands, (0, 0)) > STOOD:
                    # It is on its way to one of them.
                    stood = taken
                    until = min(max(until, clock() + 2 * STAYS), began + 2 * WALK)
                    continue
                if last and last.clicked and not last.missing:
                    # Another click would end the way to it.
                    walks = far(walked, hands, (0, 0)) > STOOD
                    if taken - max(pressed, stood) < (STAYS if walks else STARTS):
                        continue
                under = [
                    one
                    for one in spots
                    if not one.clicked
                    and not one.missing
                    and one.drop.label.covers(hands.pointer)
                ]
                if under and taste.wants(under[0].drop.kind, under[0].drop.name):
                    await hands.click(hands.pointer, hover=False)
                    last, aside = under[0], False
                    last.clicked = True
                    pressed, walked = clock(), (0.0, 0.0)
                    until = pressed + (SETTLES if len(left) > 1 else STAYS)
                elif not left and all(
                    one.missing and clock() - one.missing >= GONE for one in spots
                ):
                    break
        finally:
            # Whoever ends this early can see that, too.
            gone = Counter[tuple[str, str]]()
            for one in spots:
                if one.clicked and one.missing:
                    gone[one.drop.kind, one.drop.name] += one.drop.count
            got.update(gone)
            if gone:
                self.note(
                    f"连着捡起来了：{listed(gone)}（{len(near)} 样，{clock() - began:.1f} 秒）"
                )
        return moved

    async def goes_back(
        self,
        hands: Hands,
        taste: Taste,
        without: Container[str],
        others: list[Drop],
    ) -> bool:
        """Walks to where something was seen before. Gives whether anything can be seen there. `others` moves along."""
        wide = hands.frame[2] / hands.frame[3]
        for _ in range(STEPS):
            goal = min(others, key=lambda one: far(one.at, hands)).at
            across, down = (goal[0] - HERE[0]) * wide, goal[1] - HERE[1]
            part = min(1.0, STEP / (math.hypot(across, down) or 1.0))
            step = await self.free(hands, (part * across, part * down))
            await hands.click(step)
            others[:] = [_moved(one, step, HERE) for one in others]
            until = clock() + ARRIVES
            while clock() < until:
                await asyncio.sleep(EVERY)
                drops = await self.look(hands, taste)
                if any(drop.name not in without for drop in drops):
                    return True
        return False

    async def free(self, hands: Hands, way: Point) -> Point:
        """Where to click to go that way, so far in heights of the window. On a name, the click would pick something
        up, so another place close by is taken then."""
        image = await hands.glance()
        self.over = hands.pointer
        labels = await asyncio.to_thread(self.labels, image, self.every)
        wide = hands.frame[2] / hands.frame[3]
        first = HERE[0] + way[0] / wide, HERE[1] + way[1]
        for detour in DETOURS:
            to = complex(*way) * detour
            x, y = HERE[0] + to.real / wide, HERE[1] + to.imag
            covered = any(
                left < x < right and top < y < bottom
                for left, top, right, bottom in (label.box for label in labels)
            )
            if plates.reachable((x, y), wide) and not covered:
                return x, y
        return first

    def names_in(self, image: Image.Image) -> list[Box]:
        """Where the names of all things on the ground stand. A click on one of them would pick it up. Without a filter
        nobody knows that in time."""
        self.learn()
        return [one.box for one in self.labels(image, self.every)] if self.looks else []

    async def settled(
        self,
        hands: Hands,
        taste: Taste,
        without: Container[str],
        seen: Iterable[Drop] = (),
    ) -> list[Drop]:
        """What is wanted, once it stands still. A character that walks takes the picture along. What was `seen` just
        now counts as a look, if there was something."""
        until = clock() + SETTLES
        before = [one for one in seen if taste.wants(one.kind, one.name)] or None
        if before:
            await asyncio.sleep(EVERY)
        while clock() < until:
            drops = await self.look(hands, taste, sure=True)
            drops = [drop for drop in drops if drop.name not in without]
            if not drops and before == []:
                return []
            last = nearest(before or [], drops[0]) if drops else None
            if last and far(last.at, hands, drops[0].at) <= STOOD:
                return drops
            before = drops
            await asyncio.sleep(EVERY)
        raise Trouble(UNSTEADY)

    # What both have in common.

    async def look(self, hands: Hands, taste: Taste, sure: bool = False) -> list[Drop]:
        """What lies on the ground and is wanted, the nearest first. With `sure`, something is to be clicked next, and a
        window that is in the way is an error."""
        image = await hands.glance()
        self.over = hands.pointer
        drops, covered = await asyncio.to_thread(self.seen, image, taste, sure)
        if drops and covered:
            raise Trouble(COVERED)
        # There can be no room for all of it, so what is worth the most comes first.
        return sorted(
            drops,
            key=lambda drop: (
                sure and not PRECIOUS.search(drop.name),
                far(drop.at, hands),
            ),
        )

    async def gone(
        self,
        hands: Hands,
        drop: Drop,
        drops: list[Drop],
        stops: Callable[[], bool] = lambda: False,
    ) -> tuple[bool | None, Point]:
        """Waits until something that was clicked is no longer there. False if it stays, and None if the player does
        something else, or if the character goes elsewhere. Gives where it is then, too. `drops` is all that could be
        seen at the click.

        More of the same can lie there, and come into view or leave it on the way. So each of them is followed.
        """
        at, way, before = drop.at, (0.0, 0.0), drops
        known = [one.at for one in drops if drop.same(one)]
        until, taste, stood, missing = clock() + WALK, Taste(), clock(), None
        while clock() < until:
            await asyncio.sleep(EVERY)
            stopped = stops()
            now = self.seen_last = await self.look(hands, taste)
            if step := shift(before, now, way, hands):
                way = step
            at, *known = (_on(one, step or (0.0, 0.0)) for one in (at, *known))
            places = [one.at for one in now if drop.same(one)]
            lost = without_partner(known, places, hands)
            before, known = now or before, [*places, *lost]
            # The names of things that lie together can change places, so any one of them can be the one that is gone.
            if any(far(one, hands, at) < JUMP for one in lost):
                # With nothing left to tell how far it has moved, it may have gone on like that, and out of view.
                ahead = at if step else _on(at, way, 2)
                if not visible(_moved(drop, drop.at, ahead), hands):
                    return None, ahead
                missing = missing or clock()
                beside = far(at, hands) < BESIDE
                # Somebody who goes on at once has often picked it up already.
                patience = 0 if stopped else GONE
                if clock() - missing >= (patience if beside else HIDDEN):
                    return True, at
            else:
                missing = None
            if stopped:
                return None, at
            if step and far(step, hands, (0, 0)) > STOOD:
                stood = clock()
            elif not missing and clock() - stood > STAYS:
                break
        return False, at

    def seen(
        self, image: Image.Image, taste: Taste, sure: bool
    ) -> tuple[list[Drop], bool]:
        """What is wanted in a picture of the window, and whether a window of the game is in the way."""
        self.learn()
        wide = image.width / image.height
        found = self.labels(image, self.looks)
        found = [label for label in found if plates.reachable(label.at, wide)]
        if not found:
            return [], False
        cuts = [image.crop(_pixels(label.box, image)) for label in found]
        # A map is written in two lines, its name and "Map (Tier 6)" below it. Only the first line is a plate that
        # is found, so for a look that a map can have, what stands below it is read as well.
        below = [
            (
                image.crop(_pixels(_below(label.box), image))
                if label.look in self.map_looks
                else None
            )
            for label in found
        ]
        titles = [image.crop(box) for box in _titles(image)] if sure else []
        read = ocr.rows([*cuts, *[cut for cut in below if cut], *titles])
        texts, rest = read[: len(found)], read[len(found) :]
        for at, cut in enumerate(below):
            if cut:
                texts[at] = f"{texts[at]} {rest.pop(0)}"
        drops = [
            drop
            for label, text in zip(found, texts)
            if (drop := self.what(label._replace(text=text)))
            and taste.wants(drop.kind, drop.name)
        ]
        return drops, any(map(_covers, rest))

    def labels(self, image: Image.Image, looks: Iterable[Look]) -> list[Label]:
        """The names on the ground with one of these looks."""
        import numpy as np

        if not self.looks:
            return self.usual(image)
        return plates.find(np.asarray(image), looks, self.over)

    def usual(self, image: Image.Image) -> list[Label]:
        """The names of items if the player has no filter. All that is on the screen has to be read then."""
        import numpy as np

        found = []
        for word in scene.words_of(image):
            if not scene.capital(word.text):
                continue
            box = (
                word.left / image.width,
                word.top / image.height,
                word.right / image.width,
                word.bottom / image.height,
            )
            plate = np.asarray(image.crop(_pixels(box, image)))
            ink = plates.ink(plate, USUAL_INK.values())
            found += [Label(box, (ink, BLACK))] if ink else []
        return found

    def learn(self) -> None:
        """Takes in the filter, if it is another one than before."""
        if clock() - self.learnt < LEARNS:
            return
        self.learnt, now = clock(), self.reader.now()
        if now is self.filter:
            return
        self.filter, kinds = now, {}
        for rule in now.rules:
            if rule.look:
                kinds.setdefault(rule.look, Counter())[rule.kind] += 1
        self.every = [*kinds]
        self.map_looks = {look for look, rules in kinds.items() if rules[MAP]}
        self.looks = {
            look: _surely(rules, look)
            for look, rules in kinds.items()
            if rules[UNIQUE] or rules[CURRENCY] or rules[MAP]
        }
        if self.looks:
            # The game shows some maps like that, whatever the filter says about their ground.
            self.looks.setdefault((WHITE, BLACK), "")
            self.every.append((WHITE, BLACK))
        names = [*wishes.ITEMS, *now.money]
        self.names, self.read = {ocr.letters(name): name for name in names}, {}
        self.note(
            f"过滤器：{self.reader.path.name if self.reader.path else '没找到，按游戏原来的颜色认'}，"
            f"{len(self.looks)} 种颜色可能是通货、地图或暗金"
        )

    def what(self, label: Label) -> Drop | None:
        """What a name on the ground says. None if that is none of currency, a map or a unique item."""
        many = COUNT.match(label.text)
        text = COUNT.sub("", label.text).strip()
        if len(ocr.letters(text)) < SHORTEST:
            return None
        sure = (self.looks or USUAL)[label.look]
        if tier := A_MAP.search(text):
            # That is what the game calls most maps, whatever they look like.
            return Drop(label, MAP, f"Map (Tier {int(tier[1])})")
        if sure == MAP:
            return Drop(label, MAP, wishes.written(text))
        if name := self.money(text, sure == CURRENCY):
            count = number(many[1]) if many else 1
            return Drop(label, CURRENCY, name, count or 1)
        if sure == UNIQUE:
            return Drop(label, UNIQUE, wishes.written(text))
        # A map can share its colours with something else, as low maps share theirs with gold in some filters.
        # Then the name tells: a map is called one.
        if label.look in self.map_looks and _called_a_map(text):
            return Drop(label, MAP, wishes.written(text))
        return None

    def money(self, text: str, surely: bool) -> str:
        """The name of an item of currency that was read. Empty if it is something else. With `surely`, its colours say
        that it is currency, and only its name can be unknown."""
        seen = ocr.letters(text), surely
        if seen not in self.read:
            alike = (name for name in self.names.values() if ocr.same(name, text))
            name = self.names.get(seen[0]) or next(alike, "")
            if not name and (surely or scene.meaning(wishes.written(text))):
                name = wishes.written(text)
            self.read[seen] = name
        return self.read[seen]


def _below(box: Box) -> Box:
    """Where the second line of a name stands, below the plate that was found."""
    left, top, right, bottom = box
    down = 0.85 * (bottom - top)
    return left, top + down, right, bottom + down


def _called_a_map(text: str) -> bool:
    """Whether a name on the ground is the name of a map, as "Strand Map" or "Dusk Nexus Map (Tier 6)"."""
    return bool(re.search(r"[a-z]map(tier\d*)?$", ocr.letters(text)))


def _surely(rules: Counter[str], look: Look) -> str:
    """What everything with this look is, if that can be said without its name. `rules` says how many rules there are
    for each kind."""
    if rules[UNIQUE] >= MOSTLY * rules.total():
        return UNIQUE
    if rules[MAP] == rules.total():
        return MAP
    # On a dark ground stand the names of people and of gold too, so there a name only counts if it is known.
    bright = max(look[1]) > plates.DARK
    return CURRENCY if bright and rules[CURRENCY] == rules.total() else ""


def _pixels(box: Box, image: Image.Image) -> tuple[int, int, int, int]:
    left, top, right, bottom = box
    wide, high = image.size
    return (
        round(left * wide),
        round(top * high),
        round(right * wide),
        round(bottom * high),
    )


def _titles(image: Image.Image) -> list[Box]:
    """Where the titles of windows stand that are in the way."""
    wide, high = image.size
    aside, above = (reach * high for reach in TITLE_REACH)
    middles = (wide - TITLE[0] * high, TITLE[1] * high), (wide / 2, WIDE_TITLE * high)
    return [
        (round(x - aside), round(y - above), round(x + aside), round(y + above))
        for bar in BARS
        for x, y in ((x, y + bar * high) for x, y in middles)
    ]


def _covers(title: str) -> bool:
    """Whether a text is the title of the inventory, or of a window over the whole screen."""
    text = ocr.letters(title)
    whole = text.startswith(("atlas", "world")) or "skilltree" in text
    return whole or alike(title, "INVENTORY") >= ALIKE


def visible(drop: Drop, hands: Hands) -> bool:
    """Whether the whole of a name can be seen, with nothing over it."""
    left, _, right, _ = drop.label.box
    wide = hands.frame[2] / hands.frame[3]
    return 0 < left and right < 1 and plates.reachable(drop.at, wide)


def _on(at: Point, step: Point, times: int = 1) -> Point:
    return at[0] + times * step[0], at[1] + times * step[1]


def _moved(drop: Drop, start: Point, end: Point) -> Drop:
    """Where something is to be seen once what was at one place of the window is at another one."""
    across, down = end[0] - start[0], end[1] - start[1]
    left, top, right, bottom = drop.label.box
    box = left + across, top + down, right + across, bottom + down
    return drop._replace(label=drop.label._replace(box=box))


def far(at: Point, hands: Hands, other: Point = HERE) -> float:
    """How far apart two places of the window are, in heights of it."""
    wide = hands.frame[2] / hands.frame[3]
    return math.hypot((at[0] - other[0]) * wide, at[1] - other[1])


def shift(
    before: list[Drop], now: list[Drop], last: Point, hands: Hands
) -> Point | None:
    """How far everything has moved between two looks. That is what most of the names agree on. If they do not, it goes
    on as in the `last` step. None if nothing is seen again."""
    import numpy as np

    steps = [
        (other.at[0] - one.at[0], other.at[1] - one.at[1])
        for one in before
        for other in now
        if one.same(other) and far(other.at, hands, one.at) < FASTEST
    ]
    if not steps:
        return None
    # In heights of the window.
    ways = np.array([*steps, last]) * (hands.frame[2] / hands.frame[3], 1)
    ways, last = ways[:-1], ways[-1]
    # Two names never stand so close together, so each name agrees with a step only once.
    apart = np.linalg.norm(ways[:, None] - ways[None], axis=2)
    agree = (apart < STOOD).sum(axis=1)
    return steps[np.lexsort((np.linalg.norm(ways - last, axis=1), -agree))[0]]


def without_partner(known: list[Point], seen: list[Point], hands: Hands) -> list[Point]:
    """Which of the known places are not among those where the same things are seen now. The closest ones belong
    together, and a name can jump a little."""
    left, used = dict(enumerate(known)), set[int]()
    pairs = [
        (far(one, hands, other), here, there)
        for here, one in left.items()
        for there, other in enumerate(seen)
    ]
    for apart, here, there in sorted(pairs):
        if apart < JUMP and here in left and there not in used:
            del left[here]
            used.add(there)
    return [*left.values()]


def follow(spots: list[Spot], now: list[Drop], step: Point, hands: Hands) -> None:
    """Takes in where things are in the next look, when everything has moved so far."""
    for one in spots:
        one.drop = _moved(one.drop, (0, 0), step)
    pairs = [
        (far(one.drop.at, hands, other.at), here, there)
        for here, one in enumerate(spots)
        for there, other in enumerate(now)
        if one.drop.same(other)
    ]
    found: dict[int, int] = {}
    for apart, here, there in sorted(pairs):
        if apart < JUMP and here not in found and there not in found.values():
            found[here] = there
    for here, one in enumerate(spots):
        if here in found:
            one.drop, one.missing = now[found[here]], None
        else:
            one.missing = one.missing or clock()
    # Of two that are the same, the one that is gone is the one that was clicked.
    for one in spots:
        if one.missing and not one.clicked:
            for other in spots:
                if other.clicked and not other.missing and one.drop.same(other.drop):
                    one.clicked, other.clicked = True, False
                    break


def nearest(drops: Iterable[Drop], drop: Drop) -> Drop | None:
    """The one of the same things that is closest to where this one was."""
    same = filter(drop.same, drops)
    return min(same, key=lambda one: math.dist(one.at, drop.at), default=None)


def called(kind: str, name: str) -> str:
    if kind == UNIQUE:
        return f"暗金 {name}"
    if kind == MAP:
        tier = A_MAP.search(name)
        return f" T{tier[1]} 地图" if tier else f"{name} 地图"
    return wishes.spoken(name)


def listed(got: Mapping[tuple[str, str], int]) -> str:
    """What was picked up, in words."""
    return "、".join(
        f"{count} {'件' if kind == UNIQUE else '张' if kind == MAP else '个'}{called(kind, name)}"
        for (kind, name), count in got.items()
    )
