"""Makes maps ready and opens them. Players call that alch and go.

An Orb of Alchemy turns a white map into a rare one. What it says then is read, and if this player cannot play it, an
Orb of Scouring takes that off again. In the map device the map opens six portals. The program does every step by itself
and looks whether it has worked before it takes the next one, because a map that was opened is gone.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import itertools
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence
from functools import partial
from typing import NamedTuple

from companion import (
    atlas,
    cards,
    control,
    exchange,
    landmarks,
    map_names,
    ocr,
    panels,
    progress,
    scene,
    stow,
    trade,
    wishes,
)
from companion.atlas import Node, Window
from companion.cards import NORMAL, RARE, UNIQUE, Card
from companion.desk import CURRENCY_TABS, LOADS, MOST_TABS, SAME_CELL, Desk
from companion.exchange import ALIKE, Point, alike, scan
from companion.icons import Known, grouped
from companion.loot import TITLE
from companion.ocr import Word, same
from companion.panels import Panels
from companion.scene import Thing
from companion.stow import IN_THE_WAY, NO_BAG, POLITE, TOO_LONG, Stower
from companion.trade import Trader, Trouble
from PIL import Image

clock = time.monotonic

# What becomes of a map after it was made ready: it is opened, or only put into the map device, or the one that is there
# already is opened. Or the player only wants to see the Atlas.
OPEN, PLACE, ACTIVATE, ATLAS = "open", "place", "activate", "atlas"
# All maps that are there.
ALL = -1

# What is said to maps. "洗点" and "洗天赋" are about something else.
SOME = rf"(?<!第)(?P<count>\d+|[{progress.DIGITS}]+)(?:张|个|幅)"
YELLOW = "(?:黄|稀有)(?:色|的|图)*"
ROLLS = (
    "(?:重新?)?洗(?!点|澡|天赋|技能)(?:[一了]?洗|一?下|一?遍)*(?:完|好|掉|成)?|"
    f"点(?:成)?(?:金(?!石)|{YELLOW})(?:一?下|好|完)?|点(?:一?下|成|好|完|(?=[{progress.DIGITS}\\d]*(?:张|图|[Tt]\\d)))"
)
WHAT_ROLLS = (
    f"洗|点(?:成)?(?:金(?!石)|{YELLOW})|(?:点金|重铸|知识|鉴定)[石卷].*点|"
    f"点(?=[{progress.DIGITS}\\d]*(?:张|图|[Tt]\\d))"
)
NOT_ROLLED = "(?:不用|不要|不必|不需要|别|不)(?:再|先|去)?(?:洗|点金(?!石))"
# "地图", "图" and "T6" are maps. So is what a number counts like this: "五张".
DEVICE = "(?:地图|开图)(?:装置|设备|仪|机器)|(?<!地)装置|map ?device"
MAP = r"地图|图|张|(?<![A-Za-z])[Tt]\d"
# With one of these the words are about something else, such as another window or the stash, or somebody only tells what
# has happened: "我刚开了一张图".
ELSE = (
    f"{wishes.ADVICE}|{wishes.ASKED}|{wishes.TURN}|星图|地图页|图[标鉴]|回城|仓库页|天赋|技能|装备|价|钱|"
    "[放存收丢扔塞]进?(?:回|到|进|入)?仓库|离开|开[过着]|捡|拾|死|多久|多长|"
    f"刚|已经|昨天|今天|上次|[洗开点]了[{progress.DIGITS}几\\d]"
)
# "打开地图装置" shows the Atlas. After the maps were made ready, "然后开" is enough, and with the map device "打开地图"
# is not the map over the world.
SHOWS = f"(?:打?开|点)(?:一?下|开)?(?:我的)?(?:{DEVICE})"
OPENS = "(?:打|激活)?开(?![始过着心关页])(?:一?下|掉|了|启)?"
# "把背包里的地图开了", and "把这张图打开"
OPENED = f"把.*(?:{MAP}).*(?<![打离分])开(?:了|掉|吧|$)|把这一?张.*打开"
# "开 Strand" names a place on the Atlas, and "打开 Discord" does not. In an English sentence, only words with a capital
# can be such a name.
NAMED = f"(?<!打)开(?:一?下|[{progress.DIGITS}个张])*[A-Za-z]{{3}}"
CHINESE, CAPITALS = "[\u4e00-\u9fff]", r"(?:(?:[A-Z][a-z']+|of|the) ?)+"
# To go through a portal.
NOT_ENTERED = "(?:先|都)?(?:不用|不要|不必|别|不)(?:急着|着急|再|先|去|走)*进(?:去|图|门|传送门|地图)?"
ENTERS = "(?<![放塞插装搬挪移])(?:走|跑|钻|直接)?进(?:去|入|图|门)?(?:地图|传送门|图|去)*(?:里面?)?(?:打|刷|玩)?"
ONLY_ENTERS = f"(?:那|就|好|现在|快|直接|我们?|帮我)*(?:{ENTERS})[吧了啊]*"
# "再来一张" and "下一张" ask for the same as the last time. "再来一次" and "再来一个" can be about anything.
AGAIN = (
    "(?:再|继续|接着)(?:(?:洗|开)(?:一?[张个])?(?:图|地图)?|来?一?(?:张|个(?=图|地图))(?:图|地图)?)[吧了啊]*|"
    "(?:来|洗|开)?下一?(?:张|个(?=图|地图))(?:图|地图)?[吧了啊]*"
)
# Where the maps are: "从仓库拿一张", and "洗背包里的".
STASHED = "(?:从|在|去|把)?(?:我的)?仓库(?:里面?|中)?的?"
TAKES = f"(?:{STASHED}(?:再|先)?)?(?:拿|取(?!消)|掏|抽)(?:出来?|一?下|上|来|了)*"
IN_BAG = "(?:从|在|把|用|到)?(?:我的?)?(?:身上|背?包(?!括)里?面?)的?"
OUT_OF_BAG = "(?:从|用|把)(?:我的?)?(?:身上|背?包)|(?:身上|背?包)里?面?的"
EVERY = "所有|全部?|都|每一?张?|剩下|[这那]些|这几[张个]"
THIS = "[这它](?!些|几)(?:一?[张个幅])?"
TIER = rf"[Tt](?:\d+|[{progress.DIGITS}]+)|(?:\d+|[{progress.DIGITS}]+)[级阶]"
# Several tiers: "T14 到 T16", "14-16 级", "T14 以上" and "最高级的". The best ones of these come first. Nobody gets a
# map of tier 17 without saying so, because these are far harder and cost much more.
_N = rf"(?:\d+|[{progress.DIGITS}]+)"
_TO = "[级阶]?(?:到|至|或者?|[-~～—–]+|to)"
BETWEEN = (
    f"[Tt](?P<low>{_N}){_TO}[Tt]?(?P<high>{_N})[级阶]?|"
    f"(?P<low2>{_N}){_TO}(?P<high2>{_N})[级阶]"
)
AT_LEAST = (
    f"(?:至少|最低|起码)(?:要|是)?(?P<a>{TIER})|"
    f"(?P<b>{TIER})(?:或者?|及|和)?(?:[以之]上|更高|orhigher|orabove|[+])"
)
AT_MOST = (
    f"(?:至多|最多|最高)(?:到|是)?(?P<a>{TIER})|"
    f"(?P<b>{TIER})(?:或者?|及|和)?(?:[以之]下|更低|orlower|orbelow)"
)
BEST = r"(?:等级)?最高(?!.{0,4}(?:词缀|价))(?:的?(?:等级|级别|级|阶))?的?"
HIGHEST = 16
# What is said about properties. Whoever speaks of one of them does not want to have it, unless with one of the first.
LIKED = "不怕|可以有|能打|允许|接受|无所谓|没关系|没事|随便|随意|不管|不挑|都行|也行|都可以|也可以|不介意"
AVOIDS = "避开|避免|躲开|去掉|洗掉|排除|跳过|除了|(?:不要|别|不能|不想要?|没|不)[带有]?|[带有]"
NEVER = "(?:避开|避免|躲开|排除|跳过|除了|不要|别|不能|不想要?|没)[带有]?"
# "不能回复的不要"
REFUSES = "都?(?:不要|别要|不能要|不行|不可以|除外|排除|跳过)"
PROPERTY = "词缀|词条|属性|前缀|后缀|mods?"
# These say nothing more about it.
FILLERS = (
    "帮我|给我|替我|请|麻烦|你|我(?:的|要|想)?|想要?|需要|现在|马上|直接|赶紧|快|先|再|又|然后|接着|之后|以后|完|就|并且?|"
    "顺便|而且|还有?|和|跟|与|或者?|及|都|也|只|把|将|给|用|拿|从|在|到|对|往|里面?|上面?|中|的话?|地|得|要|来|去|成|"
    "出来?|下来|回来|直到|为止|一?下|一遍|一次|一点|另一?|另外|随便|合适|能用|可以|能|会|别的|"
    "点金石?|重铸石?|知识卷轴|鉴定卷轴?|普通|白色?|稀有|黄色?|蓝色?|新|等级?|激活|启动|"
    "了|吧|啊|呢|哦|呀|啦|嘛|吗|好|行|掉|那|个|张|幅|级|阶|门|传送门|六个|"
    "打(?!死)|刷|跑|走|进|开|洗|放|塞|插|装|入"
)
SPACE = r"[\s,，。.!！?？、“”\"'：:；;~～&+]+"

# English requests in the words of Chinese ones.
ENGLISH = (
    (
        r"\balch(?:emy|ing)?\s*(?:and|&|\+|'?n'?|then|,)?\s*go\b",
        "洗地图然后开",
    ),
    (r"\b(?:re)?-?roll(?:ing)?\b|\balch(?:emy)?(?!\w)", "洗"),
    (r"\b(?:open|run|start|launch)\b", "开"),
    (r"\b(?:activate)\b", "激活"),
    (r"\b(?:go|get|step|walk)\s+(?:inside|in|into\s+it)\b|\benter(?:\s+it)?\b", "进去"),
    (r"\b(?:take|grab|fetch)(?:\s+out)?\b", "拿"),
    (r"\b(?:put|place)\b", "放"),
    (r"\b(?:in|into|with|using|at)\s+(?:the\s+|my\s+)?map\s+device\b", "进地图装置"),
    (r"\bmap\s+device\b", "地图装置"),
    (r"\b(?:from|in)\s+(?:the\s+|my\s+)?stash\b", "从仓库"),
    (r"\b(?:from|in)\s+(?:the\s+|my\s+)?(?:bag|inventory)\b", "背包里的"),
    (r"\b(?:all|every)\b", "所有"),
    (r"\b(?:without|avoid|no|except)\b", "不要"),
    # A Chinese character beside it counts as a letter for "\b".
    (r"(?<![A-Za-z])tier\s*(\d+)(?!\d)", r"T\1"),
    (r"\bhighest(?:\s+tier)?\b", "最高级的"),
    (r"\bor\s+(higher|above|lower|below)\b", r"or\1"),
    (r"\b(\d+)\s+(?=(?:T\d+(?:\s*(?:to|-)\s*T?\d+)?\s+)?maps?\b)", r"\1张"),
    (r"\b(?:an?|one)\s+(?=(?:T\d+(?:\s*(?:to|-)\s*T?\d+)?\s+)?maps?\b)", "一张"),
    (r"(?<![A-Za-z])maps?(?![A-Za-z])", "地图"),
    (r"\b(?:and\s+then|and|then)\b", "然后"),
    (r"\b(?:the|my|please|some|it|them|an?|of)\b", " "),
)


# What the orbs are called. The first makes a white map rare, the second makes any map white, and the scroll shows what
# an unidentified one says.
ALCHEMY, SCOURING, WISDOM = "Orb of Alchemy", "Orb of Scouring", "Scroll of Wisdom"
PORTAL, VAAL = "Portal Scroll", "Vaal Orb"
# What has to be in the inventory before a map is opened or entered, and is fetched from the stash if there is less.
# Without a Portal Scroll there is no way back out of a map, so fewer than five is not entered with; a Vaal Orb is
# only for the essences in there, so fewer than three is fetched but does not keep the map from being opened.
SUPPLY_LEAST = {PORTAL: 5, VAAL: 3}
# Where they lie on the page of the stash that the game has for currency, from the top left corner of the game's picture
# and in heights of it. The two kinds of scrolls lie side by side, so both places are tried for each of them. Nothing is
# clicked before the game has said what it is, because the next one can be worth much more.
SPOTS = {
    ALCHEMY: ((0.4042, 0.2556),),
    SCOURING: ((0.4285, 0.3729),),
    WISDOM: ((0.132, 0.193), (0.186, 0.193)),
    PORTAL: ((0.186, 0.193), (0.132, 0.193)),
    VAAL: ((0.4722, 0.4271),),
}
# That page has several pages of its own. What lies there is on this one, and its name stands in this part of the
# window.
GENERAL, GENERAL_IN = "GENERAL", (0, 0.05, 0.615, 0.3)
MAP_TABS = re.compile("map|地图|图", re.IGNORECASE)
CURRENCY = re.compile(CURRENCY_TABS, re.IGNORECASE)

# The name that stands over the map device.
DEVICE_NAME = "MAP DEVICE"
# How often a click is tried, and how often a single map is made anew before it is given up.
TRIES, MOST_ROLLS = 2, 8
# If only one map is needed, so many unknown things in the inventory are looked at. If what comes out of the stash
# cannot be opened, so many others are tried.
MOST_READ, MOST_TAKEN = 12, 3
# How long a description takes to come up, and the small window after the Atlas or after a click on a place.
APPEARS, FOLLOWS = 1.2, 1.5
# What is said about a place while the pointer is on its node stands so close to it. So many nodes are looked at.
NODE_AROUND, MOST_NODES = (-0.45, -0.6, 0.45, 0.6), 150
# The search box is below the title of the Atlas: the part of the window where its words stand, the field, and the cross
# that empties it. They are given from the title and in heights of the window. After a click the caret gets there in
# this time, and the game marks the places that fit.
BOX, FIELD, CROSS = (-0.17, 0.018, 0.17, 0.055), (0.055, 0.036), (0.18, 0.036)
FIELD_REACH, CARET_LEVELS = (0.1, 0.012), 40
# Where the title is if it cannot be read, from the top.
TITLE_DOWN = 0.062
SAME_NODE = 0.008
FOCUSES, MARKS = 0.8, 0.6
# So much around a node is compared with how it was before, and so many of those that have changed unlike the others are
# looked at first.
MARKED_AROUND, MOST_MARKED = 0.022, 12
# If a name can mean more places than this, the player is not asked which.
MOST_ASKED = 8
# When a map is opened, the portals of the last one fade first, and it takes a while until six new ones stand there.
# Some of their names can be hidden by others. Then it takes the game so long to load the map.
FADES, OPENS_IN, FEWEST_PORTALS, COMPLETED = 1.5, 12.0, 2, "complet"
ENTERS_IN = 25.0
# Two pieces of a name stand on one line and no farther apart than this, in heights of the window.
SAME_LINE, NEXT_TO = 0.01, 0.15
# How long the whole takes at most.
MOST_SECONDS = 600

SHOWN = "星图开着了。"
MORE = "多拿了 {count} 张，留在背包里。"
FEWER, FULL = "仓库里少了 {count} 张。", "背包放不下，少拿了 {count} 张。"
UNKNOWN = "我还不认得“{what}”这样的词缀。洗地图的时候我能避开的有：{names}。"
WHICH = "要哪一级的地图？说清楚一点，比如“洗一张 T6 然后开”。"
NONE_HERE = (
    "背包里没看到{tier}地图。要我从仓库拿，就说清楚几张、几级，比如“洗五张 T6”。"
)
HOW_MANY = "从仓库拿几张？说清楚一点，比如“从仓库拿五张 T6 洗了”。"
NOT_POINTED = "鼠标没停在背包里的地图上，不知道你说的是哪一张。"
NO_MAP_TAB = "没翻到仓库里放地图的那一页。先自己打开它，再说一次。"
NONE_LEFT = "仓库里没看到 {tier} 地图了。"
NOT_TAKEN = "没能把地图从仓库拿出来，背包可能满了。"
USED_UP = "仓库里的{orb}用完了。放几个到背包里，再说一次也行。"
NO_ORB = "在仓库的通货页，该放{orb}的那格没看到它：可能用完了，也可能那格的位置变了。放几个到背包里，再说一次也行。"
NO_USE = "{orb}点上去没有反应，我先停下来。"
DROPPED = "地图挂在鼠标上放不回去，我先停下来。你把它放回背包，再说一次。"
NO_DEVICE = (
    "没找到地图装置。先回藏身处，走到看得见它的地方再说一次；还是认不出来，"
    "就把鼠标停在它上面，按住键说“记住这个是地图装置”。"
)
NO_WINDOW = "星图开了，但是放地图的小窗没出来。你点一下要开的地方，再说一次。"
WHICH_PLACE = "你说的“{part}”可能是 {names}。说全名或者英文名，我就去开。"
NO_PLACE = "在星图上没找到 {area}，也可能是你还没打通过它。你点一下它，等小窗出来，再说“开图”。"
OCCUPIED = "装置里已经有一张地图，我拿不出来，先停下来。"
EMPTY = "装置里没有地图。说“开一张 T6”，我就去拿一张放进去。"
REFUSED = "地图放不进装置，这个地方要的等级可能更高。我先停下来。"
NOT_LIT = "地图放进去了，但是 ACTIVATE 按不动。我先停下来。"
NOT_ACTIVATED = "按了 ACTIVATE 没有反应，我先停下来。"
NO_CARD = "看不清地图的说明，不知道有什么词缀，所以没有开。"
BAD_INSIDE = "装置里的地图带着“{names}”，我没有激活。真要开，你自己点一下 ACTIVATE。"
UNREAD_INSIDE = "装置里的地图还没鉴定，不知道有什么词缀，我没有激活。真要开，你自己点一下 ACTIVATE。"
# Why no map was opened as it is.
IS_BAD = "地图带着“{names}”，没有开。说“洗一张地图然后开”，我就洗掉重来。"
IS_UNREAD = "地图还没鉴定，不知道有什么词缀，没有开。说“洗一张地图然后开”，我会先鉴定。"
IS_PLAIN = "手上的地图不是黄图，又没洗成：{why}没有开。"
IS_UNIQUE = "手上只有传奇地图，我没有动。要开它，就把鼠标停在上面说“把这张开了”。"
# Why a map was not made ready.
CORRUPT, LEGEND = "已经腐化，改不了", "是传奇地图"
STUBBORN, UNCLEAR = f"洗了 {MOST_ROLLS} 次还是带着不要的词缀", "看不清说明"
PLACED = "地图放进装置了，还没激活。说“激活”我就开。"
READY_TO_GO = "开好了：{name}（T{tier}）。"
UNSEEN = "地图用掉了，不过传送门的名字我没看清，你看一眼。"
ONE_AT_A_TIME = "一次只能开一张，打完了说“再开一张”。"
HAS = "注意，这张有：{names}。"
ENTERED = "进图了。"
NO_PORTAL = "没看到 {name} 的传送门。"
NO_SUPPLY = (
    "背包里只有 {count} 张传送卷轴，仓库里也没能补上（至少要 {least} 张），"
    "没有开图，免得进去出不来。先自己拿几张传送卷轴，再说一次。"
)
FEW_VAAL = "注意，背包里只有 {count} 个瓦尔宝珠，仓库里也没能补上。"
NOT_ENTERED_YET = "点了传送门，但是还没看到进图。"


class Order(NamedTuple):
    """What the player wants to have done with maps."""

    # Whether they are made ready, and what comes after that.
    rolls: bool = False
    aim: str = ""
    # Whether the character goes through a portal at the end.
    enters: bool = False
    # How many maps are meant. 0 if nobody has said it.
    count: int = 0
    # Whether they come out of the stash, or are what the player points at.
    takes: bool = False
    this: bool = False
    # 0 if it can be any tier, and "" if it can be any place on the Atlas. With `least`, it can be any from there up to
    # the tier, and the higher the better.
    tier: int = 0
    least: int = 0
    area: str = ""
    # The properties that no map may have, and what was said about them that nobody here knows.
    avoid: tuple[str, ...] = cards.USUAL
    unknown: str = ""
    # Whether it is the same as the last time, and the rest only says which part of it. What is ready since then does
    # not count for it.
    again: bool = False
    # What to ask the player if a name can mean several places.
    unclear: str = ""

    def allows(self, tier: int) -> bool:
        return self.least <= tier <= self.tier if self.least else self.tier in (0, tier)

    @property
    def called(self) -> str:
        """The tiers that are meant."""
        if self.least > 1 and self.least < self.tier:
            return f"T{self.least} 到 T{self.tier}"
        return f"T{self.tier}" + (" 以下的" if self.least == 1 else "")


def hear(text: str) -> Order | None:
    """What is to be done with maps. None if the words are about something else, or not all of them are known. A part of
    the name of a place is enough if they are about a map."""
    if order := _hear(text):
        return order
    part, found = map_names.like(re.sub(ELSE, " ", text, flags=re.IGNORECASE))
    if not found or not re.search(MAP, text.replace(part, " ")):
        return None
    orders = {name: _hear(text.replace(part, name)) for name in found}
    if not all(order and order.area for order in orders.values()):
        return None
    if len(places := set(found.values())) == 1:
        return next(iter(orders.values()))
    if len(places) > MOST_ASKED:
        return None
    # The first name of each place, which is a simplified one.
    first = {english: name for name, english in reversed(found.items())}
    names = "、".join(f"{first[place]}（{place}）" for place in sorted(places))
    return Order(unclear=WHICH_PLACE.format(part=part, names=names))


def _several(text: str) -> tuple[str, int]:
    """A text in which several tiers are only the highest of them, and the lowest one. That is 0 if there is only
    one."""
    lows = list[int]()

    def one(words: str) -> int:
        found = progress.tiers(words if re.search("[Tt级阶]", words) else f"T{words}")
        return int(found.pop()[1:]) if found else 0

    def between(found: re.Match) -> str:
        ends = [found["low"] or found["low2"], found["high"] or found["high2"]]
        low, high = sorted(map(one, ends))
        lows.append(low)
        return f"T{high}"

    def up(found: re.Match) -> str:
        lows.append(one(found["a"] or found["b"]))
        return f"T{max(HIGHEST, lows[-1])}"

    def down(found: re.Match) -> str:
        lows.append(1)
        return f"T{one(found['a'] or found['b'])}"

    def best(found: re.Match) -> str:
        lows.append(1)
        return f"T{HIGHEST}"

    for pattern, put in (
        (BETWEEN, between),
        (AT_LEAST, up),
        (AT_MOST, down),
        (BEST, best),
    ):
        text = re.sub(pattern, put, text)
    return text, lows[0] if len(lows) == 1 else -1 if lows else 0


def _hear(text: str) -> Order | None:
    plain, least = _several(re.sub(POLITE, " ", _chinese(map_names.kept(text))))
    plain = map_names.translated(plain, bool(re.search(MAP, plain)))
    if least < 0:
        return None
    best = least == 1 and re.search(BEST, _chinese(text))
    whole = re.sub(SPACE, "", plain)
    if re.fullmatch(AGAIN, whole):
        return Order(
            rolls="洗" in whole,
            aim=OPEN if "开" in whole else "",
            count=1 if re.search("[张个]", whole) else 0,
            again=True,
        )
    avoid, rest, spoken = _avoided(plain)
    if re.search(ELSE, rest, re.IGNORECASE):
        return None
    if re.fullmatch(ONLY_ENTERS, whole):
        return Order(enters=True)
    if re.search(f"{SHOWS}$", whole):
        return Order(aim=ATLAS)
    rest = _without(rest, progress.NOT_WANTED.pattern, NOT_ROLLED, NOT_ENTERED)
    rolls, tiers = bool(re.search(WHAT_ROLLS, rest)), progress.tiers(rest)
    if area := progress.area(rest):
        if not (re.search(CHINESE, text) or re.fullmatch(CAPITALS, area)):
            return None
        rest = rest.replace(area, " ")
    device = bool(re.search(DEVICE, rest, re.IGNORECASE))
    aim = progress.goal(rest)
    rest = _without(rest, SHOWS, DEVICE)
    if aim == ACTIVATE and not rolls:
        # That can be about anything, and only a few words say that it is about a map.
        alone = f"(?:{FILLERS}|按钮?|点|地图)*"
        return Order(aim=ACTIVATE) if re.fullmatch(alone, _bare(rest)) else None
    maps = bool(re.search(MAP, rest) or tiers or spoken)
    named = re.search(CHINESE, text) and re.search(NAMED, plain) or area and maps
    if re.search(OPENS, re.sub(ROLLS, " ", rest)) and (
        rolls or device or named or re.search(OPENED, rest)
    ):
        aim = OPEN
    rest, levels = re.subn(TIER, " 张 ", rest)
    if len(tiers) > 1 or levels and not tiers:
        return None
    counts = [wishes.count(found["count"]) for found in re.finditer(SOME, rest)]
    takes = re.search(f"{TAKES}|{STASHED}", rest) and not re.search(OUT_OF_BAG, rest)
    if best and not re.search("身上|背?包", text):
        # What the player has at hand may be lower.
        takes = True
    every, this = (bool(re.search(words, rest)) for words in (EVERY, THIS))
    rest, enters = re.subn(ENTERS, " ", rest)
    if rolls and (aim == ACTIVATE or enters) or takes and enters and not aim:
        aim = OPEN
    if not (aim or (rolls or takes) and maps):
        return None
    if len(counts) > 1 and not (rolls and aim == OPEN and counts[1:] == [1]):
        # "洗五张然后开一张" is the only one of these that is clear.
        return None
    rest = _without(
        rest, ROLLS, TAKES, STASHED, IN_BAG, SOME, THIS, EVERY, MAP, FILLERS
    )
    if _bare(rest):
        unknown = re.search(f"(?:{NEVER})([^,，。;；]+)", plain)
        return Order(unknown=unknown[1].strip()) if rolls and unknown else None
    return Order(
        rolls=rolls,
        aim=aim,
        enters=bool(enters) and aim == OPEN,
        count=counts[0] if counts else ALL if every else 0,
        takes=bool(takes),
        this=this,
        tier=int(tiers.pop()[1:]) if tiers else 0,
        least=least,
        area=area,
        avoid=avoid,
    )


def _bare(text: str) -> str:
    return re.sub(SPACE, "", text)


def _chinese(text: str) -> str:
    """An English request in the words of a Chinese one."""
    for english, chinese in ENGLISH:
        text = re.sub(english, chinese, text, flags=re.IGNORECASE)
    # Only the space between two English words says anything.
    return re.sub(r"(?<![A-Za-z])\s+|\s+(?![A-Za-z])", "", text)


def _without(text: str, *patterns: str) -> str:
    for pattern in patterns:
        text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
    return text


def _avoided(text: str) -> tuple[tuple[str, ...], str, bool]:
    """The properties that no map may have, the text without what was said about them, and whether something was."""
    avoid, liked = list(cards.USUAL), re.search(LIKED, text)
    if liked and re.search(PROPERTY, text):
        avoid = []
    before = text
    for name, (called, _) in cards.MODS.items():
        said = f"(?:{AVOIDS})*(?:{called})(?:{PROPERTY}|的|那种)*(?:{REFUSES})?"
        text, spoken = re.subn(said, " ", text, flags=re.IGNORECASE)
        if spoken and liked and name in avoid:
            avoid.remove(name)
        elif spoken and not liked and name not in avoid:
            avoid.append(name)
    text = _without(text, LIKED, f"(?:{AVOIDS})?(?:{PROPERTY})")
    return tuple(avoid), text, text != before


class Ready(NamedTuple):
    """A map that can be opened, and what it says."""

    # Its cell in the inventory. None if it is in the map device already.
    at: Point | None
    card: Card


def _was_taken(at: Point, taken_from: set[Point], cell: Point) -> bool:
    """Whether a cell of the map tab is one that maps were taken from. The grid is found afresh in every picture, so
    the same cell can stand a little differently each time."""
    return any(
        abs(at[0] - x) < cell[0] / 2 and abs(at[1] - y) < cell[1] / 2
        for x, y in taken_from
    )


def _rotated(
    cells: Sequence[Point], taken_from: set[Point], cell: Point
) -> list[Point]:
    """The cells of a page of the map tab, those that no map was taken from yet first."""
    fresh = [at for at in cells if not _was_taken(at, taken_from, cell)]
    return fresh + [at for at in cells if at not in fresh]


class NoOrb(Trouble):
    """Something that makes a map ready is used up."""


class Mapper:
    """Understands what is to be done with maps, and does it."""

    def __init__(
        self,
        trader: Trader,
        stower: Stower,
        show: Callable[[str], None],
        note: Callable[[str], None],
        last_tier: Callable[[], int] = lambda: 0,
    ) -> None:
        self.trader, self.stower, self.show, self.note = trader, stower, show, note
        # The tier of the map that the player has run last, which is the next one too if nobody says another. 0 if there
        # was none.
        self.last_tier = last_tier
        self.desk = Desk(trader)
        # The cells of the map tab that maps of each tier were taken from last, across requests, by page. Putting
        # maps back fills the same cells again, so without this a batch that does not fit in the inventory would
        # take the same maps every time and never reach the ones behind them. A tier has several pages, and
        # putting maps back refills the page they came from, so the page that is being worked through is kept
        # too: when every map on it was taken from once, the next batch goes to the next page instead of
        # starting the first page again.
        self.taken_from: dict[tuple[int, int], set[Point]] = {}
        self.page_of: dict[int, int] = {}
        # The page last shown for each tier, so its tab is only clicked when another page is wanted.
        self.shown_page: dict[int, int] = {}
        # How many maps each page held when it was fullest, so a page is only left once that many were taken.
        self.page_total: dict[tuple[int, int], int] = {}
        # What the page for currency shows that there is none of.
        self.used_up: set[str] = set()
        # The last request, and the place on the Atlas that was opened last.
        self.last: Order | None = None
        self.opened = ""
        # Whether something may stand in the search box of the Atlas, with the caret behind it.
        self.typed = False
        self.begin()

    def begin(self) -> None:
        """Forgets what belongs to a single request."""
        # What was spent, and which properties were taken off again how often.
        self.spent, self.removed = Counter[str](), Counter[str]()
        # How many maps were made ready, how many were so already, and why others are not. The tier that nobody has
        # said, and how many maps could not be taken out of the stash, because the inventory was full or because there
        # were not that many.
        self.done, self.fine, self.left = 0, 0, Counter[str]()
        self.assumed, self.missing, self.full, self.stuck = 0, 0, False, False
        # Where the orbs are: in the inventory, and in the open page of the stash. The tabs that were opened for them.
        self.carried: dict[str, Point] = {}
        self.stored: dict[str, Point] = {}
        self.tabs: list[Thing] = []
        # Where the player has pointed, and the tier of the maps that the stash has shown. Whether nothing can hang on
        # the pointer, and how much of the window's height the game's picture takes.
        self.pointed, self.looked_at = (0.0, 0.0), 0
        self.free, self.scale = False, 1.0
        # The small window of a place on the Atlas, as it was seen last.
        self.window: Window | None = None

    async def answer(
        self, words: str, process: int, begin: Callable[[], None]
    ) -> str | None:
        """Does what the words ask for, and gives what to say then. None if they are about something else, or if only
        the model can do it.

        `begin` is called before the first click.
        """
        order = hear(words)
        if order is None or not await asyncio.to_thread(ocr.ready):
            return None
        if order.unknown:
            return UNKNOWN.format(what=order.unknown, names="、".join(cards.MODS))
        if order.unclear:
            return order.unclear
        if order.again:
            order = self.repeated(order)
        if order is None:
            return None
        self.trader.attach(process)
        if order.enters and not (order.aim or self.opened):
            # The map can have been opened by the player, or before this program was started.
            self.opened = await self.gate()
            if not self.opened:
                return None
        self.begin()
        try:
            if order.aim == ACTIVATE and not await self.shown():
                # Many other things can be activated.
                return None
            begin()
            async with asyncio.timeout(MOST_SECONDS):
                said = await self.do(order)
        except (Trouble, TimeoutError) as trouble:
            said = self.told()
            said += str(trouble) if isinstance(trouble, Trouble) else TOO_LONG
            self.note(f"地图停下来了：{said} 最后的画面：{self.trader.keep()}")
            return said
        if order.rolls or order.takes or order.aim == OPEN:
            self.last = order
        return said

    def repeated(self, order: Order) -> Order | None:
        """The last request once more, or the part of it that the player speaks of now."""
        last = self.last
        if last is None:
            return Order(aim=OPEN) if order.aim else None
        more = last._replace(count=order.count or last.count, again=True)
        if order.rolls:
            return more._replace(rolls=True, aim="", enters=False)
        if (order.aim or last.aim == OPEN) and (last.aim != OPEN or last.count > 1):
            # The others are still in the inventory.
            return Order(
                aim=OPEN,
                tier=last.tier,
                least=last.least,
                area=last.area,
                avoid=last.avoid,
            )
        return last if last.aim else more

    async def arrive(self) -> None:
        """Notes what the player looks at, and closes the exchange."""
        trader = self.trader
        await trader.hands.look()
        self.pointed = trader.hands.pointer
        self.looked_at = await asyncio.to_thread(
            _shown, trader.hands.jpeg, trader.hands.frame[3], self.pointed
        )
        if await trader.is_open():
            # The exchange and its lists stand in front of everything else.
            if not await self.desk.leave():
                raise Trouble(IN_THE_WAY)
            trader.near, self.free = None, True

    async def do(self, order: Order) -> str:
        """Does what is asked for. Gives a report."""
        if order.enters and not order.aim:
            # The bag is tidied first, but the maps in it stay: one of them can be the next.
            self.note(await self.stower.clean(maps=False))
            warned = await self.supplies()
            await self.trader.hands.look()
            await self.close()
            return warned + await self.enter()
        await self.arrive()
        if order.aim == OPEN and not (order.rolls or order.takes):
            self.note(await self.stower.clean(maps=False))
        if order.aim == ATLAS:
            await self.device()
            return SHOWN
        # The map the player points at is taken first: fetching supplies can turn the stash to another page.
        this = [await self.meant()] if order.this else []
        # Before a map is opened or entered, and before it is used up: what is needed in there is fetched now, while
        # the stash can still be reached. Rolling or taking maps alone does not need it.
        warned = (
            await self.supplies()
            if order.aim in (OPEN, ACTIVATE) or order.enters
            else ""
        )
        if order.aim == ACTIVATE:
            await self.device()
            ready = await self.inside(order)
            if ready is None:
                raise Trouble(EMPTY)
            return warned + await self.activate(ready)
        if order.rolls or order.takes:
            await self.stash()
            maps = this or await self.gather(order)
            if order.rolls:
                ready = await self.roll(maps, order)
                if order.again and (missing := order.count - self.done) > 0:
                    tier = order.tier or (ready[0].card.tier if ready else self.usual())
                    await self.roll(await self.take(tier, missing, order.least), order)
                if not (order.aim and ready):
                    return self.told()
                ready = ready[0]
            elif order.aim:
                ready = await self.fit(maps, order, more=not this)
            else:
                return f"拿出来了 {len(maps)} 张地图。{self.told()}"
        else:
            ready, carried = None, []
            if order.aim == OPEN and not this:
                # What a map may need before it is opened lies in the stash, and that is open by now.
                await self.stash()
                carried = await self.at_hand(order)
                maps = carried or await self.fetch(order)
                ready = await self.fit(maps, order, more=True)
            elif not (this or await self.shown() or await self.carries(order)):
                # Without a map, the way to the device would be in vain.
                ready = await self.fit(await self.fetch(order), order, more=True)
            await self.device()
            if (ready is None or carried) and not this:
                # One that lies there already goes first. The other one stays in the inventory.
                ready = await self.inside(order) or ready
            if ready is None and (maps := this or await self.at_hand(order)):
                ready = await self.fit(maps, order)
            elif ready is None:
                ready = await self.fit(await self.fetch(order), order, more=True)
        await self.put(ready, order.area)
        if order.aim == PLACE:
            return self.told() + PLACED
        said = warned + self.told() + await self.activate(ready)
        if order.count > 1 or order.count == ALL:
            said += ONE_AT_A_TIME
        return said + (await self.enter() if order.enters else "")

    def told(self) -> str:
        """What was done with the maps, and what it has cost."""
        said = f"你没说几级，拿的是 T{self.assumed}。" if self.assumed else ""
        if self.missing < 0:
            said += MORE.format(count=-self.missing)
        elif self.missing:
            said += (FULL if self.full else FEWER).format(count=self.missing)
        if self.done:
            said += f"洗好了 {self.done} 张地图。"
        if self.fine:
            said += f"有 {self.fine} 张本来就能用，没有动。"
        if self.removed:
            names = "、".join(self.removed)
            said += f"碰到“{names}”，重洗了 {self.removed.total()} 次。"
        if self.spent:
            orbs = (f"{n} 个{wishes.spoken(orb)}" for orb, n in self.spent.items())
            said += f"用了 {'、'.join(orbs)}。"
        for why, count in self.left.items():
            said += f"有 {count} 张没洗：{why}。"
        return said

    # ---- What is open

    @property
    def aside(self) -> Point:
        """Where the pointer hides nothing: on the title of the inventory. Beside that there can be a node of the Atlas,
        and what the game says about it covers a lot."""
        wide = self.trader.hands.frame[2] / self.trader.hands.frame[3]
        return 1 - TITLE[0] / wide, TITLE[1]

    async def close(self) -> None:
        """Closes all windows of the game, except for the exchange."""
        await self.unsearch()
        await self.trader.hands.press("space")
        await asyncio.sleep(control.SETTLE_SECONDS)

    async def bag(self) -> Panels:
        """The open inventory, and the maps in the stash if that is open beside it. The Atlas can come without it if no
        place is chosen there, and then it is opened."""
        for opens in (None, self.unfold, self.pick):
            if opens and not (await self.shown() and await opens()):
                break
            deadline, tries = clock() + FOLLOWS, 0
            while tries < TRIES or clock() < deadline and await self.shown():
                if found := await self.trader.bag(self.aside):
                    self.scale = found.bag_cell[1] * panels.HEIGHT / panels.BAG.pitch
                    return found
                tries += 1
        raise Trouble(NO_BAG)

    async def unfold(self) -> bool:
        """Opens or closes the inventory beside the Atlas."""
        await self.unsearch()
        self.note("在星图上按 i，开关背包")
        await self.trader.hands.press(trade.INVENTORY_KEY)
        return True

    async def pick(self) -> bool:
        """Chooses any place on the Atlas, whose window comes with the inventory. Not if there is one already."""
        hands = self.trader.hands
        if await asyncio.to_thread(atlas.window, await hands.look()):
            return False
        nodes = await asyncio.to_thread(atlas.read, hands.jpeg)
        if not (node := atlas.choose(nodes or ())):
            return False
        self.note("按 i 没用，点一个节点")
        await hands.click(node.at)
        return True

    async def freed(self) -> Panels:
        """The open inventory. What hangs on the pointer is put there first."""
        bag = await self.bag()
        if not self.free and bag.bag_free and await self.trader.put_down(bag):
            bag = await self.bag()
        self.free = True
        return bag

    async def turned(self, fits: Callable[[Panels], object]) -> Panels:
        """What is open, once it is as it should be, or after the time that a page of the stash needs to load. A slow
        computer needs all of it for a single look, so there are always several."""
        deadline, looks = clock() + LOADS, 1
        while not fits(found := await self.bag()):
            if clock() > deadline and looks >= TRIES:
                break
            looks += 1
        return found

    async def stash(self) -> None:
        """Opens the stash, whatever is open now."""
        image = await self.trader.hands.look()
        if await asyncio.to_thread(exchange.stash_open, image):
            return
        self.show("去仓库……")
        await self.close()
        await self.stower.reach()
        self.free = True

    async def supplies(self) -> str:
        """Fetches Portal Scrolls and Vaal Orbs from the stash if the inventory holds fewer than `SUPPLY_LEAST`.

        Gives a warning if there are still too few Vaal Orbs. Too few Portal Scrolls after fetching raise `Trouble`,
        so no map is opened or entered without a way back out of it. If there is enough already, nothing is clicked
        and the stash is not even opened.
        """
        async with self.trader.unpacked() as bag:
            if bag is None:
                raise Trouble(NO_BAG)
            counts = await self.counted(bag)
        low = [name for name, least in SUPPLY_LEAST.items() if counts[name] < least]
        self.note(
            "开图前检查："
            + "、".join(
                f"{wishes.spoken(name)} {counts[name]} 个（至少 {least} 个）"
                for name, least in SUPPLY_LEAST.items()
            )
        )
        if not low:
            return ""
        self.show(f"补{'和'.join(wishes.spoken(name) for name in low)}……")
        await self.stash()
        # This also measures the inventory, which the places on the currency page are reckoned from.
        await self.freed()
        for name in low:
            # What lies in the inventory is not fetched: a click on it would put it into the stash.
            self.carried.pop(name, None)
            for _ in range(TRIES):
                try:
                    at = await self.find(name)
                except Trouble as trouble:
                    self.note(f"补{wishes.spoken(name)}没做成：{trouble}")
                    break
                # Ctrl and a click takes a whole stack out of the currency page, into the stack that is there
                # already or a free cell.
                await self.trader.hands.click(at, "ctrl")
                for _ in range(TRIES):
                    now = await self.counted(await self.freed(), name)
                    if now[name] > counts[name]:
                        break
                    # It can take a moment to arrive.
                    await asyncio.sleep(control.SETTLE_SECONDS)
                self.note(
                    f"补{wishes.spoken(name)}：背包里 {counts[name]} 个变成 {now[name]} 个"
                )
                if now[name] <= counts[name]:
                    # Nothing came: the inventory may be full, or the click did nothing.
                    counts[name] = now[name]
                    break
                counts[name] = now[name]
                if counts[name] >= SUPPLY_LEAST[name]:
                    break
        if counts[PORTAL] < SUPPLY_LEAST[PORTAL]:
            raise Trouble(
                NO_SUPPLY.format(count=counts[PORTAL], least=SUPPLY_LEAST[PORTAL])
            )
        if counts[VAAL] < SUPPLY_LEAST[VAAL]:
            self.note(f"瓦尔宝珠还是只有 {counts[VAAL]} 个，先继续开图")
            return FEW_VAAL.format(count=counts[VAAL])
        return ""

    async def counted(self, bag: Panels, only: str = "") -> dict[str, int]:
        """How many Portal Scrolls and Vaal Orbs lie in the open inventory, by what the game says about each cell
        that holds one. A cell whose description cannot be read counts as nothing, so more is fetched. With `only`,
        just that one is counted again, after fetching it."""
        image = Image.open(io.BytesIO(self.trader.hands.jpeg)).convert("RGB")
        kinds = await asyncio.to_thread(grouped, image, bag.bag, bag.bag_cell)
        icons = [kind.icon for kind in kinds]
        find = self.stower.icons.find
        known = await asyncio.to_thread(lambda: list(map(find, icons)))
        names = await self.stower.names(image, kinds, known)
        counts = dict.fromkeys(SUPPLY_LEAST, 0)
        for kind, name in zip(kinds, names, strict=True):
            if not name or name.name not in counts or only and name.name != only:
                continue
            for cell in kind.cells:
                said = await self.stower.described(cell)
                if said and said.stacks and same(said.name, name.name):
                    counts[name.name] += said.count
                else:
                    self.note(f"看不清背包里 {name.name} 有几个，先按没有算")
        return counts

    async def shown(self) -> bool:
        """Whether the Atlas is open."""
        image = await self.trader.hands.look()
        return await asyncio.to_thread(atlas.is_open, image)

    async def device(self) -> None:
        """Opens the Atlas at the map device, if it is not open."""
        trader = self.trader
        if await self.shown() and await trader.bag(self.aside):
            # Without the inventory beside it, it was opened in another way, and no map can be put in.
            return
        self.show("去开地图装置……")
        await self.close()
        if not self.free:
            # A click into the world would drop what hangs on the pointer.
            await trader.let_go()
            self.free = True
        for far in (False, True):
            if far and trader.walk_to:
                await trader.walk_to(landmarks.MAP_DEVICE)
            elif far:
                break
            async for at in self.desk.places(landmarks.MAP_DEVICE, device_in):
                await trader.hands.click(at)
                if await trader.until(atlas.is_open, trade.WALK):
                    return
        raise Trouble(NO_DEVICE)

    # ---- Finding maps

    async def maps_in(self, bag: Panels, order: Order, one: bool) -> dict[Point, int]:
        """The cells of the inventory with maps of the wanted tiers in them, and their tiers. If only `one` map is
        needed and any of them will do, not everything has to be known. Also finds out which orbs lie there.
        """
        one = one and not order.least
        image = Image.open(io.BytesIO(self.trader.hands.jpeg)).convert("RGB")
        kinds = await asyncio.to_thread(grouped, image, bag.bag, bag.bag_cell)
        icons = [kind.icon for kind in kinds]
        find = self.stower.icons.find
        known = await asyncio.to_thread(lambda: list(map(find, icons)))
        looks = itertools.count(1)

        def fits(name: Known | None) -> bool:
            return bool(_tier(name)) and order.allows(_tier(name))

        def enough(names: Sequence[Known | None]) -> bool:
            return one and (any(map(fits, names)) or next(looks) > MOST_READ)

        names = await self.stower.names(image, kinds, known, enough)
        found = {}
        for kind, name in zip(kinds, names, strict=True):
            if name and name.name in SPOTS:
                self.carried[name.name] = kind.cells[0]
            if fits(name):
                found |= dict.fromkeys(kind.cells, _tier(name))
        if order.least:
            return dict(sorted(found.items(), key=lambda one: (-one[1], one[0])))
        return dict(sorted(found.items()))

    async def meant(self) -> Point:
        """The cell of the inventory with the map that the player points at. One in the stash is taken out of it."""
        page = await self.trader.bag(self.aside)
        if page and not self.free:
            # The game says nothing about a map while something hangs on the pointer.
            page = await self.freed()
        if page and (at := page.item(self.pointed)):
            return at
        wide, high = page.cell if page else (0, 0)
        for x, y in (page.maps if page else None) or ():
            if (
                abs(self.pointed[0] - x) < wide / 2
                and abs(self.pointed[1] - y) < high / 2
            ):
                await self.trader.hands.click((x, y), "ctrl")
                if new := _new(await self.bag(), page.bag):
                    return new[0]
        raise Trouble(NOT_POINTED)

    async def gather(self, order: Order) -> list[Point]:
        """Gets the maps that are meant into the inventory, beside the open stash. Gives their cells."""
        bag = await self.freed()
        one = bool(order.aim) and order.count in (0, 1)
        maps = {} if order.takes else await self.maps_in(bag, order, one)
        if order.count == ALL and order.takes:
            count = len(bag.bag_free)
        elif order.count == ALL or not (order.count or order.aim or order.takes):
            if not maps:
                tier = f" {order.called} " if order.tier else ""
                raise Trouble(NONE_HERE.format(tier=tier))
            return list(maps)
        elif not order.count and order.rolls and order.takes and not order.aim:
            raise Trouble(HOW_MANY)
        else:
            count = order.count or 1
        missing = count - len(maps)
        if missing <= 0:
            return list(maps)
        common = Counter(maps.values()).most_common(1)
        tier = order.tier or (common[0][0] if common else self.usual())
        return [*maps, *await self.take(tier, missing, order.least)]

    async def carries(self, order: Order) -> bool:
        """Whether one of the wanted maps is in the inventory, wherever the character is."""
        async with self.trader.unpacked() as bag:
            return bool(bag and await self.maps_in(bag, order, one=True))

    async def at_hand(self, order: Order) -> list[Point]:
        """The maps in the inventory beside the open Atlas or stash."""
        return list(await self.maps_in(await self.freed(), order, one=True))

    async def fetch(self, order: Order) -> list[Point]:
        """Gets a map out of the stash."""
        tier = order.tier or self.usual()
        await self.stash()
        return await self.take(tier, 1, order.least)

    def usual(self) -> int:
        """The tier that is taken if nobody has said which: that of the maps that the player looks at in the stash, or
        else that of the last map."""
        self.assumed = self.looked_at or self.last_tier()
        if not self.assumed:
            raise Trouble(WHICH)
        return self.assumed

    async def take(self, tier: int, count: int, least: int = 0) -> list[Point]:
        """Takes maps out of the open stash: of a tier, or if there are not enough also of lower ones down to the
        `least`. Gives their cells in the inventory."""
        found = list[Point]()
        for lower in range(tier, (least or tier) - 1, -1):
            found += await self.take_tier(lower, count - len(found))
            if len(found) >= count or self.full:
                break
        if found:
            self.missing = count - len(found)
            return found
        tiers = Order(tier=tier, least=least).called
        raise Trouble(NOT_TAKEN if self.stuck else NONE_LEFT.format(tier=tiers))

    async def take_tier(self, tier: int, count: int) -> list[Point]:
        """The same for a single tier. Empty if there are none."""
        hands, name = self.trader.hands, f"T{tier}"
        self.show(f"从仓库拿 {count} 张 {name}……")
        page = await self.map_tab()
        self.stuck = False
        if name not in page.kinds:
            return []
        for _ in range(TRIES):
            if page.chosen == name:
                break
            await hands.click(page.kinds[name])
            page = await self.turned(lambda now: now.chosen == name and now.maps)
        if page.chosen not in (name, ""):
            # What lies there is of another tier.
            self.note(f"点了 {name}，选中的还是 {page.chosen}")
            self.stuck = True
            return []
        before, new, tries = page.bag, list[Point](), 0
        pages = list(page.pages)
        others = iter(enumerate(pages))
        # The page that is shown first is the one worked through first. Choosing the tier again can put the
        # first page back on show, so what is shown is read from the picture, not remembered: if it is not
        # the page being worked through, its tab is clicked below.
        if tier not in self.page_of and page.page >= 0:
            self.page_of[tier] = page.page
        at_page = self.page_of.setdefault(tier, 0)
        self.shown_page[tier] = page.page
        while len(new) < count and tries < TRIES and page.bag_free:
            if pages and self.shown_page.get(tier) != at_page:
                await hands.click(pages[at_page])
                self.shown_page[tier] = at_page
                page = await self.turned(
                    lambda now, at_page=at_page: now.page in (-1, at_page) and now.maps
                )
                continue
            if not page.maps:
                # There are several pages for each tier, and this one is empty.
                if not (other := next(others, None)):
                    break
                at_page = self.page_of[tier] = other[0]
                self.shown_page[tier] = at_page
                await hands.click(other[1])
                page = await self.turned(lambda now: now.maps)
                continue
            taken_from = self.taken_from.setdefault((tier, at_page), set())
            total = self.page_total[(tier, at_page)] = max(
                self.page_total.get((tier, at_page), 0), len(page.maps)
            )
            if len(taken_from) >= total and all(
                _was_taken(at, taken_from, page.cell) for at in page.maps
            ):
                # Every map on this page was taken from once. Putting them back refilled this page, so go on
                # to the next one; after the last page the round starts at the first page again.
                if at_page + 1 < len(pages):
                    at_page = self.page_of[tier] = at_page + 1
                    self.note(f"从仓库拿 {name}：这一页拿完了，去第 {at_page + 1} 页")
                    continue
                self.taken_from = {
                    key: cells
                    for key, cells in self.taken_from.items()
                    if key[0] != tier
                }
                at_page = self.page_of[tier] = 0
                self.note(f"从仓库拿 {name}：{len(pages)} 页都拿完了，回到第 1 页")
                continue
            ordered = _rotated(page.maps, taken_from, page.cell)
            if taken_from:
                fresh = len(page.maps) - sum(
                    _was_taken(at, taken_from, page.cell) for at in page.maps
                )
                self.note(
                    f"从仓库拿 {name} 第 {at_page + 1} 页：这一页 {len(page.maps)} 张，先拿没拿过的 {fresh} 张"
                )
            chosen = ordered[: count - len(new)]
            await hands.click_each(chosen, "ctrl")
            # They can take a moment to arrive. Whoever does not wait for them clicks again, and gets too many.
            coming = len(new) + len(chosen)
            page = await self.turned(
                lambda now, coming=coming: len(_new(now, before)) >= coming
                or not now.bag_free
            )
            now = _new(page, before)
            # Every cell that was clicked counts as taken from, even if fewer maps arrived than were clicked:
            # the ones that came need not be the first clicked, and a cell left unrecorded would keep this
            # page from ever counting as done, so batches would stay on it forever.
            taken_from.update(chosen)
            tries += len(now) == len(new)
            new = now
        self.note(f"从仓库拿 {name} 第 {at_page + 1} 页：要 {count} 张，拿到 {len(new)} 张")
        self.full, self.stuck = not page.bag_free, bool(page.maps) and not new
        if not new:
            return []
        # Now it is known what they look like in the inventory.
        image = Image.open(io.BytesIO(hands.jpeg)).convert("RGB")
        kinds = await asyncio.to_thread(grouped, image, new, page.bag_cell)
        for kind in kinds:
            known = Known(stow.MAP.format(tier=tier), stacks=False)
            await asyncio.to_thread(self.stower.icons.learn, kind.icon, known)
        return new

    async def map_tab(self) -> Panels:
        """Opens the page of the stash that the game has for maps."""
        seen = list[Thing]()
        page = await self.bag()
        while not page.kinds:
            if len(seen) == MOST_TABS or not await self.desk.turn_to(MAP_TABS, seen):
                raise Trouble(NO_MAP_TAB)
            page = await self.turned(lambda now: now.kinds)
        # The currency is no longer to be seen.
        self.stored, self.tabs = {}, []
        return page

    async def card(
        self,
        at: Point,
        fits: Callable[[Card], bool] = lambda card: True,
        seconds: float | None = None,
    ) -> Card | None:
        """What the game says about the map at a place, once it is as it should be. The pointer rests there then."""
        trader = self.trader
        for tries in range(TRIES):
            # The game can miss a single jump of the pointer.
            trader.hands.move(at, tries)
            await asyncio.sleep(control.SETTLE_SECONDS)
            read = partial(cards.read, at=at)
            if card := await trader.settled(read, fits, seconds or APPEARS):
                self.note(f"地图的说明：{card}")
                return card
        return None

    # ---- Making them ready

    async def roll(self, maps: Sequence[Point], order: Order) -> list[Ready]:
        """Makes maps ready one after the other, until there are as many as were asked for."""
        ready, enough = [], order.count or (1 if order.aim else ALL)
        for number, at in enumerate(maps, 1):
            if len(ready) == enough:
                break
            self.show(f"洗第 {number} 张地图……")
            if card := await self.make(at, order):
                ready.append(Ready(at, card))
        return ready

    async def make(self, at: Point, order: Order) -> Card | None:
        """Makes a map ready. None if that cannot be done, and then the reason is kept."""
        card, spent = await self.card(at), self.spent.total()
        if card is None:
            self.note(f"看不清地图的说明：{at[0]:.3f}, {at[1]:.3f}")
            self.left[UNCLEAR] += 1
            return None
        if card.rarity == UNIQUE and not order.this:
            self.left[LEGEND] += 1
            return None
        for _ in range(MOST_ROLLS):
            if card.unread:
                card = await self.use(WISDOM, at, card)
            bad = card.bad(order.avoid)
            if card.fixed or card.rarity == RARE and not bad:
                break
            if card.rarity != NORMAL:
                self.removed.update(bad)
                card = await self.use(SCOURING, at, card)
            card = await self.use(ALCHEMY, at, card)
        if card.bad(order.avoid):
            self.left[CORRUPT if card.fixed else STUBBORN] += 1
            return None
        if self.spent.total() > spent:
            self.done += 1
        else:
            self.fine += 1
        return card

    async def use(self, orb: str, at: Point, card: Card) -> Card:
        """Uses an orb on the map in a cell, which says this now. Gives what it says afterwards."""
        hands = self.trader.hands

        def changed(now: Card) -> bool:
            return (now.rarity, now.unread) != (card.rarity, card.unread)

        for _ in range(TRIES + 1):
            place = await self.find(orb)
            try:
                await self.apply(place, at)
                now = await self.card(at, changed, trade.SOON)
            except asyncio.CancelledError:
                with contextlib.suppress(Trouble):
                    await self.put_back(at)
                raise
            if now:
                self.spent[orb] += 1
                return now
            self.note(f"{orb} 点上去没有反应")
            await self.put_back(at)
        # The right button takes an orb off the pointer again.
        await hands.click(self.aside, right=True)
        raise Trouble(NO_USE.format(orb=wishes.spoken(orb)))

    async def put_back(self, at: Point) -> None:
        """Puts a map back into its cell. Without an orb on the pointer, a click has picked it up."""
        if not (await self.bag()).item(at):
            await self.trader.hands.click(at)
            if not (await self.bag()).item(at):
                raise Trouble(DROPPED)

    async def apply(self, orb: Point, at: Point) -> None:
        """Takes an orb onto the pointer, and uses it on what lies at a place.

        Whoever interrupts this waits for the second click. With an orb on the pointer, the next thing that the player
        clicks on would be changed.
        """

        async def both() -> None:
            await self.trader.hands.click(orb, right=True)
            await self.trader.hands.click(at)

        clicks = asyncio.create_task(both())
        try:
            await asyncio.shield(clicks)
        except asyncio.CancelledError:
            with contextlib.suppress(Trouble):
                await clicks
            raise

    async def find(self, orb: str) -> Point:
        """Where an orb lies: in the inventory, or on the page of the open stash for currency. The pointer rests on it
        then, and the game has said that this is what it is."""
        for places in (self.carried, self.stored):
            if orb in places:
                if await self.lies(orb, places[orb]):
                    return places[orb]
                # That was the last one.
                del places[orb]
        self.used_up.discard(orb)
        while True:
            if self.tabs:
                if at := await self.on_page(orb):
                    self.note(
                        f"{orb} 在仓库的「{self.tabs[-1].text}」：{at[0]:.3f}, {at[1]:.3f}"
                    )
                    self.stored[orb] = at
                    return at
            if len(self.tabs) == MOST_TABS or not await self.desk.turn_to(
                CURRENCY, self.tabs
            ):
                why = USED_UP if orb in self.used_up else NO_ORB
                raise NoOrb(why.format(orb=wishes.spoken(orb)))

    async def on_page(self, orb: str) -> Point | None:
        """Where an orb lies on the page of the stash that is open."""
        spots = [self.spot(at) for at in SPOTS[orb]]
        for general in (False, True):
            if general:
                image = await self.trader.hands.look()
                if not (at := await asyncio.to_thread(_general, image)):
                    break
                await self.trader.hands.click(at)
            deadline = clock() + LOADS
            while True:
                for at in spots:
                    if await self.lies(orb, at):
                        return at
                if clock() > deadline:
                    break
        return None

    def spot(self, at: Point) -> Point:
        """A place that is given in heights of the game's picture. A title bar can take something off its top."""
        wide = self.trader.hands.frame[2] / self.trader.hands.frame[3]
        return at[0] * self.scale / wide, 1 - (1 - at[1]) * self.scale

    async def lies(self, orb: str, at: Point) -> bool:
        """Whether the game says that there is such an orb at a place."""
        said = await self.stower.described(at)
        if said is None or not same(said.name, orb):
            return False
        if not said.count:
            self.used_up.add(orb)
        return said.count > 0

    # ---- Opening them

    async def fit(
        self, maps: Sequence[Point], order: Order, more: bool = False
    ) -> Ready:
        """The first of the maps that can be opened as it is. If there is `more` in the stash, others are tried too. A
        map that is about to be opened is made rare first, unless the player has pointed at it."""
        maps, why, makes = list(maps), "", order.aim == OPEN and not order.this
        for taken in range(MOST_TAKEN):
            tier, plain = 0, list[Point]()
            for at in maps:
                card = await self.card(at)
                if card is None:
                    why = why or NO_CARD
                    continue
                tier = card.tier
                if makes and card.rarity != UNIQUE:
                    if card.fixed and card.rarity != RARE:
                        why = why or IS_PLAIN.format(why=f"{CORRUPT}。")
                        continue
                    if not card.fixed and (card.unread or card.rarity != RARE):
                        plain.append(at)
                        continue
                if card.unread and WISDOM in self.carried:
                    card = await self.use(WISDOM, at, card)
                if card.unread:
                    why = IS_UNREAD
                elif bad := card.bad(order.avoid):
                    why = IS_BAD.format(names="、".join(bad))
                elif card.rarity == UNIQUE and not order.this:
                    why = why or IS_UNIQUE
                else:
                    return Ready(at, card)
            for at in plain:
                try:
                    if card := await self.make(at, order):
                        return Ready(at, card)
                    why = why or IS_PLAIN.format(why=f"{STUBBORN}。")
                except NoOrb as trouble:
                    # Another one can be rare already.
                    self.note(f"洗不了：{trouble}")
                    why = IS_PLAIN.format(why=str(trouble))
                    break
            if not (more and tier) or taken + 1 == MOST_TAKEN:
                break
            try:
                maps = await self.take(tier, 1)
            except Trouble as trouble:
                # What is wrong with the first ones tells the player more.
                self.note(f"没有别的图可以换：{trouble}")
                break
        raise Trouble(why)

    async def inside(self, order: Order) -> Ready | None:
        """The map that lies in the map device already, beside the open Atlas. None if there is none, or if it is not
        what was asked for."""
        if not self.free:
            await self.freed()
        self.window = await self.trader.until(atlas.window, FOLLOWS)
        if self.window is None or not self.window.lit:
            return None
        card = await self.card(self.window.slot)
        bad = card.bad(order.avoid) if card else []
        if order.aim == ACTIVATE:
            if card is None:
                raise Trouble(NO_CARD)
            if bad:
                raise Trouble(BAD_INSIDE.format(names="、".join(bad)))
            if card.unread:
                raise Trouble(UNREAD_INSIDE)
        elif (
            card is None
            or bad
            or card.unread
            or order.aim == OPEN
            and not (card.fixed or card.rarity == RARE)
            or not order.allows(card.tier)
            or order.area
            and not _called(self.window.name, order.area)
        ):
            return None
        return Ready(None, card)

    async def put(self, ready: Ready, area: str) -> None:
        """Puts a map into the map device, so that the button can be pressed."""
        trader = self.trader
        await self.device()
        if ready.at is None:
            return
        self.show("把地图放进地图装置……")
        window = await self.place(area, ready.card.tier)
        await self.bag()
        window = await trader.until(atlas.window, FOLLOWS) or window
        if window.lit:
            # Another map lies there.
            await trader.hands.click(window.slot, "ctrl")
            if not await trader.until(partial(_dark, near=window), FOLLOWS):
                raise Trouble(OCCUPIED)
        for other in (False, True):
            if other:
                if area:
                    break
                # The place asks for a higher tier than the map has.
                window = await self.node(ready.card.tier)
            for _ in range(TRIES):
                await trader.hands.click(ready.at, "ctrl")
                self.window = await trader.until(partial(_ready, near=window), FOLLOWS)
                if self.window:
                    return
                if not (await self.bag()).item(ready.at):
                    raise Trouble(NOT_LIT)
        raise Trouble(REFUSED)

    async def place(self, area: str, tier: int) -> Window:
        """The small window of the place that is to be opened. If nobody has said which, that is the last one, whose
        window comes up with the Atlas."""
        window = await self.trader.until(atlas.window, FOLLOWS)
        if area and not (window and _called(window.name, area)):
            return await self.search(area)
        return window or await self.node(tier)

    async def node(self, tier: int) -> Window:
        """Chooses a place on the Atlas that takes maps of a tier."""
        hands = self.trader.hands
        nodes = await asyncio.to_thread(atlas.read, hands.jpeg)
        if not (node := atlas.choose(nodes or (), tier)):
            raise Trouble(NO_WINDOW)
        await hands.click(node.at)
        hands.move(self.aside)
        await asyncio.sleep(control.SETTLE_SECONDS)
        window = await self.trader.until(atlas.window, FOLLOWS)
        self.note(f"星图上换了一个地方：{window}")
        if window is None:
            raise Trouble(NO_WINDOW)
        return window

    async def search(self, area: str) -> Window:
        """Looks for a place on the Atlas by its name, which only shows while the pointer is on its node. What is typed
        into the search box makes the game mark the places that fit, and these come first.
        """
        trader = self.trader
        self.show(f"在星图上找 {area}……")
        # Nothing that the game says may hide a node.
        await self.bag()
        nodes = await asyncio.to_thread(atlas.read, trader.hands.jpeg) or []
        nodes.sort(key=lambda node: math.dist(node.at, (0.5, 0.5)))
        marked = await self.marked(area, nodes)
        nodes = [*marked, *(node for node in nodes if node not in marked)]

        def opened(image: Image.Image) -> Window | None:
            found = atlas.window(image)
            return found if found and _called(found.name, area) else None

        async def looked(nodes: Sequence[Node]) -> Window | None:
            for node in nodes:
                trader.hands.move(node.at)
                await asyncio.sleep(control.SETTLE_SECONDS)
                image = await trader.hands.look()
                if await asyncio.to_thread(_about, image, node.at, area):
                    if self.typed:
                        # The next one is looked for among all of them again. The click on the node takes the caret
                        # away.
                        await trader.hands.click(_beside(image, CROSS))
                        self.typed = False
                    await trader.hands.click(node.at)
                    trader.hands.move(self.aside)
                    if window := await trader.until(opened, FOLLOWS):
                        return window
            return None

        if window := await looked(nodes[:MOST_NODES]):
            return window
        # The inventory hides the right side of the Atlas.
        await self.unfold()
        if await trader.bag(self.aside) is None and await self.shown():
            seen = await asyncio.to_thread(atlas.read, trader.hands.jpeg) or []
            hidden = [node for node in seen if not _among(node, nodes)]
            nodes += hidden
            if window := await looked(hidden):
                return window
        self.note(f"星图上看了 {len(nodes)} 个地方，没有 {area}")
        await self.unsearch()
        raise Trouble(NO_PLACE.format(area=area))

    async def unsearch(self) -> None:
        """Empties the search box and takes the caret out of it. Otherwise Space would only be a letter."""
        if self.typed and await self.shown():
            image = await self.trader.hands.look()
            await self.trader.hands.click(_beside(image, CROSS))
            await self.trader.hands.click(_beside(image))
        self.typed = False

    async def marked(self, area: str, nodes: Sequence[Node]) -> list[Node]:
        """Types a name into the search box of the Atlas. Gives the nodes that look different then, unlike most others.
        Nobody has to know whether the game lights up what fits or darkens the rest."""
        trader = self.trader
        before = await trader.hands.look()
        if not nodes or await asyncio.to_thread(_searched, before):
            # Something stands there already.
            await trader.hands.click(_beside(before, CROSS))
            before = await trader.until(
                lambda image: None if _searched(image) else image
            )
        if not nodes or before is None:
            return []
        # The game finds a name by a part of it, and some signs are keys that do something else.
        area = max(re.split("[^A-Za-z ]+", area), key=len).strip()
        await trader.hands.click(_beside(before, FIELD))
        self.typed = True
        # The keys mean something else to the game if the caret did not get there. Then nothing changes in the field,
        # and if something does, a single letter has to do first.
        there = await trader.until(partial(_touched, before), FOCUSES)
        if there:
            await trader.hands.write(area[0])
            there = await trader.until(_searched, FOCUSES)
        if not there:
            self.note("星图的搜索框打不进字，一个个指过去找")
            await self.unsearch()
            return []
        await trader.hands.write(area[1:])
        trader.hands.move(self.aside)
        if not await trader.until(partial(_searched, area=area)):
            self.note(f"星图的搜索框里没看到 {area}")
        await asyncio.sleep(MARKS)
        after = await trader.hands.look()
        found = await asyncio.to_thread(_changed, before, after, nodes)
        self.note(f"搜索 {area}：{len(nodes)} 个地方里有 {len(found)} 个不一样")
        return found

    async def activate(self, ready: Ready) -> str:
        """Presses the button, which uses up the map that lies there. Gives what to say then."""
        trader, window = self.trader, self.window
        self.show(f"开 {window.name}……")
        closed = partial(_closed, near=window)
        for _ in range(TRIES):
            await trader.hands.click(window.button)
            # A word can be overlooked once.
            if await trader.until(closed) and await trader.until(closed):
                break
        else:
            raise Trouble(NOT_ACTIVATED)
        self.opened = window.name
        self.note(f"激活了 {window.name}：{ready.card}")
        said = READY_TO_GO.format(name=window.name, tier=ready.card.tier)
        if names := ready.card.bad(cards.MODS):
            said += HAS.format(names="、".join(names))
        await asyncio.sleep(FADES)
        portals = await self.portals(FEWEST_PORTALS, OPENS_IN)
        if not portals and await self.shown():
            raise Trouble(NOT_ACTIVATED)
        return said if portals else said + UNSEEN

    async def portals(self, fewest: int, seconds: float) -> list[Point]:
        """Where the portals of the map that was opened last are, the nearest first."""
        trader, deadline = self.trader, clock() + seconds
        see = partial(portals_in, name=self.opened, fewest=fewest)
        while True:
            for look in (partial(trader.until, seconds=0), trader.labelled):
                if found := await look(see):
                    return found
            if clock() > deadline:
                return []

    async def gate(self) -> str:
        """The map whose portals can be seen, if nobody has said which one was opened. Empty if there is none."""
        if self.trader.in_the_wild():
            return ""
        for look in (partial(self.trader.until, seconds=0), self.trader.labelled):
            if found := await look(gate_in):
                return found
        return ""

    async def enter(self) -> str:
        """Goes through a portal. Gives what to say then."""
        trader = self.trader
        portals = [] if trader.in_the_wild() else await self.portals(1, trade.SOON)
        if not portals and (other := await self.gate()):
            # The player has opened another one since.
            self.opened = other
            portals = await self.portals(1, trade.SOON)
        if not portals:
            raise Trouble(NO_PORTAL.format(name=self.opened))
        self.show("进图……")
        await trader.hands.click(portals[0])
        deadline = clock() + ENTERS_IN
        while not trader.in_the_wild():
            if clock() > deadline:
                raise Trouble(NOT_ENTERED_YET)
            await asyncio.sleep(trade.PAUSE)
        return ENTERED


def device_in(image: Image.Image) -> Point | None:
    """Where the name of the map device stands."""
    return next(iter(_named(image, scene.words_of(image), DEVICE_NAME)), None)


def portals_in(image: Image.Image, name: str, fewest: int = 1) -> list[Point]:
    """Where the name of a place stands in the world, the nearest first, if it does so often enough. Portals of a map
    that is done do not count."""
    words = scene.words_of(image)
    found = _named(image, words, name) if name else []
    return found if len(found) >= fewest else []


def gate_in(image: Image.Image) -> str:
    """The name of the map that the nearest portal leads to. Empty if there is no portal."""
    names = (line.partition(":")[0] for line in map_names.NAMES.split("\n"))
    known = {ocr.letters(name): name for name in names if name}
    seen = {known.get(ocr.letters(word.text), "") for word in scene.words_of(image)}
    found = [
        (math.dist(at, (0.5, 0.5)), name)
        for name in seen - {""}
        for at in portals_in(image, name)[:1]
    ]
    return min(found)[1] if found else ""


def _named(image: Image.Image, words: Sequence[Word], name: str) -> list[Point]:
    """Where a name stands in the world, the nearest to the character first. Nothing more may stand on its line."""
    wide, high = image.size

    def alone(word: Word) -> bool:
        return not any(
            COMPLETED in ocr.letters(other.text)
            and abs(other.centre[1] - word.centre[1]) < SAME_LINE * high
            and 0 < other.left - word.left < (word.right - word.left) + NEXT_TO * high
            for other in words
        )

    found = [
        (word.centre[0] / wide, word.centre[1] / high)
        for word in words
        if scene.capital(word.text) and alike(word.text, name) >= ALIKE and alone(word)
    ]
    return sorted(found, key=lambda at: math.dist(at, (0.5, 0.5)))


def _about(image: Image.Image, at: Point, area: str) -> bool:
    """Whether the game says that the node at a point is this place."""
    x, y, high = at[0] * image.width, at[1] * image.height, image.height
    left, top, right, bottom = (side * high for side in NODE_AROUND)
    words = scan(image, (x + left, y + top, x + right, y + bottom), high)
    return any(_called(word.text, area) for word in words)


def _among(node: Node, nodes: Sequence[Node]) -> bool:
    """Whether a node is one of these. It is not measured the same every time."""
    return any(math.dist(node.at, other.at) < SAME_NODE for other in nodes)


def _beside(image: Image.Image, at: Point = (0.0, 0.0)) -> Point:
    """A place that is given from the title of the Atlas, in shares of the window."""
    found, high = atlas.title(image), image.height
    x, y = found.centre if found else (image.width / 2, TITLE_DOWN * high)
    return (x + at[0] * high) / image.width, y / high + at[1]


def _searched(image: Image.Image, area: str = "") -> bool:
    """Whether something stands in the search box of the Atlas, or this name."""
    (x, y), high = _beside(image), image.height
    left, top, right, bottom = (side * high for side in BOX)
    x, y = x * image.width, y * high
    words = scan(image, (x + left, y + top, x + right, y + bottom), high)
    words.sort(key=lambda word: word.left)
    text = ocr.letters("".join(word.text for word in words))
    if area:
        return ocr.letters(area) in text
    # Without a name there is the hint "Type keywords here..." or nothing.
    name = text.partition("maps")[2]
    return bool(name) and "keyword" not in name and "type" not in name


def _touched(before: Image.Image, image: Image.Image) -> bool:
    """Whether the search box of the Atlas looks different than before, as with a caret in it."""
    import numpy as np

    x, y = _beside(before, FIELD)
    x, y, high = x * before.width, y * before.height, before.height
    across, down = (reach * high for reach in FIELD_REACH)
    box = tuple(map(round, (x - across, y - down, x + across, y + down)))
    one, two = (
        np.asarray(one.crop(box).convert("L"), np.int16) for one in (before, image)
    )
    return bool((np.abs(one - two) > CARET_LEVELS).sum() >= 4)


def _changed(
    before: Image.Image, after: Image.Image, nodes: Sequence[Node]
) -> list[Node]:
    """The nodes that have changed by another amount than most, those with the greatest difference first."""
    import numpy as np

    one, two = (
        np.asarray(image.convert("RGB"), dtype=np.float32) for image in (before, after)
    )
    high, wide = one.shape[:2]
    reach, amounts = round(MARKED_AROUND * high), []
    for node in nodes:
        x, y = round(node.at[0] * wide), round(node.at[1] * high)
        part = np.s_[max(0, y - reach) : y + reach, max(0, x - reach) : x + reach]
        # Something bright changes more than something dark if both become half as bright.
        amounts.append(
            float(np.abs(two[part] - one[part]).mean() / (one[part].mean() + 1))
        )
    usual = float(np.median(amounts))
    order = sorted(range(len(nodes)), key=lambda at: -abs(amounts[at] - usual))
    return [nodes[at] for at in order[:MOST_MARKED]]


def _called(name: str, area: str) -> bool:
    """Whether a place has the name that the player says, or one that begins like it."""
    whole = ocr.letters(name)
    return alike(name, area) >= ALIKE or whole.startswith(ocr.letters(area))


def _general(image: Image.Image) -> Point | None:
    """Where the name of the first page of the tab for currency stands."""
    box = [side * image.height for side in GENERAL_IN]
    for word in scan(image, box, image.height):
        if alike(word.text, GENERAL) >= ALIKE:
            return word.centre[0] / image.width, word.centre[1] / image.height
    return None


def _ready(image: Image.Image, near: Window) -> Window | None:
    """The small window, if its button can be pressed."""
    window = atlas.window(image, near)
    return window if window and window.lit else None


def _dark(image: Image.Image, near: Window) -> bool:
    window = atlas.window(image, near)
    return window is not None and not window.lit


def _closed(image: Image.Image, near: Window) -> bool:
    return atlas.window(image, near) is None


def _shown(jpeg: bytes, height: float, pointer: Point) -> int:
    """The tier of the maps that the open stash shows. 0 if there is no such page, or if it shows another kind."""
    chosen = panels.read(jpeg, height, pointer).chosen
    return int(chosen[1:]) if re.fullmatch(r"T\d+", chosen) else 0


def _tier(known: Known | None) -> int:
    """The tier of a map. 0 if it is something else."""
    found = scene.MAP_TIER.search(known.name) if known else None
    return int(found[1]) if found else 0


def _new(bag: Panels, before: Sequence[Point]) -> list[Point]:
    """The filled cells of the inventory that were not filled before."""
    return _new_in(bag.bag, before)


def _new_in(cells: Sequence[Point], before: Sequence[Point]) -> list[Point]:
    return [
        cell
        for cell in cells
        if not any(math.dist(cell, other) < SAME_CELL for other in before)
    ]
