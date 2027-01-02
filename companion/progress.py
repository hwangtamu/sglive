"""What the player wants done with maps, how far that has come, and what comes next.

From the stash to six portals it is a long way through several windows, and a small model loses it. What can be counted
or found in the pictures is followed here, so that the model only has to check the next step against the screenshot.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence

from companion import atlas, map_names
from companion.control import THIS_ONE
from companion.landmarks import ACTIVATE, ATLAS_NODE, MAP_DEVICE, STASH, Match
from companion.panels import BAG, Panels, Point, by, change

# "拿三张 T14" asks for three maps, "拿这张" and "取出地图" for one. "第三张", "下一张" and "三四张" are no numbers of maps.
DIGITS = "一二两三四五六七八九十"
COUNT = re.compile(rf"(?<![第上下{DIGITS}])([{DIGITS}]+|(?<!\d)\d+)[张个]")
TAKE = re.compile(rf"拿|取(?!消)|掏|抽|给我|[来要](?=[{DIGITS}\d张个])")
SEVERAL = re.compile("全|都|所有|每|几|些|多")
# "T16" and "T十六", "16 级" and "十六阶". T17 is the highest there is.
TIER = re.compile(rf"[Tt](?:[Ii][Ee][Rr])?(\d+|[{DIGITS}]+)|(\d+|[{DIGITS}]+)[级阶]")
HIGHEST_TIER = 17
# English words name an area of the Atlas, except for these.
WORDS = re.compile("[A-Za-z][A-Za-z' ]+[A-Za-z]")
NO_AREAS = frozenset(
    "map maps device atlas activate stash boss portal open node thread threads maven eater exarch uber".split()
)
# The search box of the Atlas is in this part of the window: so far from the middle, and from the top.
SEARCH_BOX = 0.14, 0.125
# "先别激活" and "不用帮我开图" take the verb back. "能不能开图" and "要不要开图" do not.
NOT_WANTED = re.compile(
    "(?:别|不|没|不用|不必|不需要|(?<!要)不要)(?:急着|着急|急|再|先|去|给我|帮我|现在|马上)*(?:激活|启动|activate|开)",
    re.IGNORECASE,
)
# These use a map up: "开图", "开一张 T16", "打开地图传送门" and "放进装置，开门". These do not: "打开地图页", "打开星图",
# "打开地图装置", "离开这张图", "开过的图" and "开传送门回城". "打开地图" can also be the map over the world.
SHORT = "[^，。,.仓库拿取背]{0,8}?"
OPEN = re.compile(
    rf"(?<![离打])开(?!过){SHORT}(?<!星)图(?![页标装设仪节])"
    rf"|(?<!离)开[这那个启下{DIGITS}\d]*(?:张|T\d)"
    rf"|开{SHORT}图{SHORT}门(?![回离])"
    rf"|[放拿取塞插].*(?:开{SHORT}门(?![回离])|激活(?!我)|启动|activate)",
    re.IGNORECASE,
)
# This alone can be about anything, unless a map is in the device already.
ACTIVATING = re.compile("激活(?!我)|启动|activate", re.IGNORECASE)
# "把地图放进装置" and "放一张 T14 进去" leave it there. "放进仓库" is about something else, and "把这个放进去" can be.
PLACE = re.compile(
    r"(?=.*(?:图|装置|T\d)).*(?:[放塞插]|装(?!置))[^，。,.]{0,10}?(?:[进入到在]|装置)(?!.{0,3}(?:仓库|背包))",
    re.IGNORECASE,
)


def wanted(question: str) -> int | None:
    """How many maps the player asks for. None if that is not clear, or if it is all of them."""
    question = "".join(question.split())
    if SEVERAL.search(question) or not TAKE.search(question):
        return None
    found = [_number(words) for words in COUNT.findall(question)] or [1]
    if None in found or sum(found) > BAG.columns * BAG.rows:
        return None
    return sum(found)


def tiers(question: str) -> set[str]:
    """The tiers of maps that the player speaks of."""
    found = TIER.findall("".join(question.split()))
    numbers = [_number(after or before) for after, before in found]
    return {f"T{n}" for n in numbers if n and n <= HIGHEST_TIER}


def area(question: str) -> str:
    """The English name of the area that the player wants to go to, who may have said the Chinese one. Empty if there is
    none."""
    found = WORDS.findall(map_names.translated(question))
    return next((w for w in found if set(w.casefold().split()) - NO_AREAS), "")


def _number(words: str) -> int | None:
    if words.isdigit():
        return int(words)
    units = {"": 0, "两": 2} | {
        digit: n for n, digit in enumerate("一二三四五六七八九", 1)
    }
    tens, ten, ones = words.rpartition("十")
    if tens not in units or ones not in units:
        return None
    return (units[tens] or 1) * 10 + units[ones] if ten else units[ones]


def goal(question: str) -> str:
    """What is to become of a map: "open" if it is to be used up in the map device, "place" if only put there,
    "activate" if that can be about one that is there already, or ""."""
    question = NOT_WANTED.sub("", "".join(question.split()))
    if OPEN.search(question):
        return "open"
    if PLACE.match(question):
        return "place"
    return "activate" if ACTIVATING.search(question) else ""


class Progress:
    """How far a request has come, by what is seen in each round and what was clicked."""

    def __init__(self, question: str, pointer: Point = (-1, -1)) -> None:
        self.goal = goal(question)
        self.activating = self.goal == "activate"
        if self.activating:
            self.goal = ""
        # "开这张" is about what the player points at: a map in the inventory, a node, or what only the model can see.
        self.pointer = pointer if self.goal and THIS_ONE.search(question) else None
        self.this, self.unclear = "", False
        # So many maps still have to come out of the stash.
        self.missing = wanted(question)
        self.taking = self.missing is not None
        if self.goal and not self.taking:
            self.missing = 1
        self.tiers, self.area = tiers(question), area(question)
        # What the last screenshot shows, as far as the program can tell.
        self.found, self.nodes, self.matches = Panels(), None, []
        self.seen = False
        # The number of filled cells at the start and when they were last counted, how the inventory was then, and the
        # cells that were filled in the meantime.
        self.first = self.last = None
        self.counted, self.taken = Panels(), []
        # How many maps have left the inventory beside the Atlas, and the place of one that hangs on the pointer.
        self.gone, self.held = 0, None
        # Whether the map was seen in the small window of a node.
        self.inside = False
        # The node that was clicked since the last try to put a map in, which opens the small window for it.
        self.node: Point | None = None
        # Whether the inventory beside the Atlas had no map in it that can be used.
        self.lacking = False
        # Whether Space was just pressed, and whether it leaves the windows open.
        self.closing = self.stuck = False
        # Whether the map device was just clicked, and whether that opened the Atlas. In a new league it has too few
        # nodes with a golden ring to be known by them.
        self.entering = self.entered = False
        # How often each step was told in each state, how often the last one had been told before, and what it needs in
        # the world but was not found.
        self.told: Counter[tuple[str, str]] = Counter()
        self.repeated, self.unknown = 0, ""

    @property
    def placed(self) -> bool:
        """Whether the map has gone into the map device."""
        return self.inside or self.gone > 0 and self.held is None and not self.unsure

    @property
    def unsure(self) -> bool:
        """Whether the inventory is open and its things cannot be counted, because the pointer is on one of them."""
        return self.found.bag is None and any(self.found.bag_cell)

    @property
    def in_atlas(self) -> bool:
        names = {match.landmark.name for match in self.matches}
        return bool(self.nodes or self.entered or names & {ATLAS_NODE, ACTIVATE})

    @property
    def in_world(self) -> bool:
        """Whether no window that is known covers the world."""
        return not (self.found.kinds or any(self.found.bag_cell) or self.in_atlas)

    def opened(self, name: str) -> bool:
        """Whether the window of a thing in the world is open: the Atlas, or the map tab."""
        return bool(self.nodes if name == MAP_DEVICE else self.found.kinds)

    def see(
        self,
        found: Panels,
        matches: Sequence[Match] = (),
        nodes: Sequence[atlas.Node] | None = None,
        inside: bool = False,
    ) -> str:
        """Takes in a screenshot. Gives what has changed since the one before, as far as that can be measured."""
        news = [change(self.found, found)]
        if bool(nodes) != bool(self.nodes):
            news.append("星图打开了" if nodes else "星图关上了")
        if inside and not self.inside:
            news.append("地图进了小窗")
        self._count(found, matches, nodes, inside)
        first, self.seen = not self.seen, True
        return "" if first else "，".join(filter(None, news))

    def _count(self, found, matches, nodes, inside) -> None:
        self.found, self.nodes, self.matches = found, nodes, matches
        if found.kinds or MAP_DEVICE in {match.landmark.name for match in matches}:
            self.entered = False
        elif self.entering or self.closing:
            self.entered = self.entering
        self.entering = False
        self.stuck |= self.closing and not self.in_world
        self.closing, self.inside = False, inside
        if inside and self.activating:
            self.goal = "open"
        if self.pointer and not self.seen:
            # The description of an item can hide so much of the inventory that it is not found beside the stash.
            hidden = found.kinds and not any(found.bag_cell) and self.pointer[0] > 0.5
            if found.bag_pointed or hidden:
                # "拿这张开图" does not ask for one from the stash then.
                self.this, self.taking, self.missing = "map", False, 0
            elif self.in_atlas and self.pointer[0] < found.edge:
                self.this = "node"
        self.unclear = bool(self.pointer) and not (self.seen or self.this)
        if found.bag is None:
            return
        count = len(found.bag)
        if self.last is None:
            self.first = count
        elif self.missing and count > self.last:
            # Nothing is missing again when a map goes on into the map device.
            self.missing = max(0, self.missing - (count - self.last))
            self.taken += [at for at in found.bag if not self.counted.item(at)]
        elif self.goal and not found.kinds:
            # It can also be taken back.
            self.gone = max(0, self.gone + self.last - count)
        self.last, self.counted = count, found
        usable = bool(self._fitting())
        if self.goal and not self.taking and usable:
            self.missing = 0
        self.lacking = self.in_atlas and not (usable or self._unclear())

    def clicked(self, at: Point, ctrl: bool) -> None:
        """Takes note of a click at a point of the window that was seen last."""
        names = {match.landmark.name for match in self.matches if match.covers(at)}
        self.entering = MAP_DEVICE in names
        if self.inside and ACTIVATE in names:
            # An earlier request can have put the map there, and now it is used up.
            self.gone = max(1, self.gone)
        if self.found.item(at):
            # With Ctrl the map moves into the small window, if there is one. Without, it is picked up.
            self.node, self.held = None, None if ctrl else at
        else:
            self.held = None
            aside, down = SEARCH_BOX
            searching = abs(at[0] - 0.5) < aside and at[1] < down
            if self.in_atlas and at[0] < self.found.edge and not searching:
                self.node = at

    def pressed(self, key: str) -> None:
        self.closing = key.strip().lower() == "space"

    def _fitting(self) -> list[tuple[Point, str]]:
        """The maps in the inventory that can be used for the request, first what was just taken out of the stash, and
        then those whose kind is known. Only one if the player has pointed at it."""
        kinds = dict(self.found.bag_maps or ())
        at = self.pointer and self.found.item(self.pointer)
        if at and (self.this == "map" or not self.this and at in kinds):
            return [(at, kinds.get(at, ""))]
        # What comes out of the map tab is a map, even if it looks like none that is known.
        taken = [at for spot in self.taken if (at := self.found.item(spot))]
        others = [at for at in kinds if at not in taken]
        maps = [(at, kinds.get(at, "")) for at in taken]
        maps += sorted(((at, kinds[at]) for at in others), key=lambda cell: not cell[1])
        return [
            (at, kind)
            for at, kind in maps
            if not self.tiers or kind in self.tiers or not kind and at in taken
        ]

    def _unclear(self) -> list[Point]:
        """The filled cells of the inventory of which only the eye can tell whether they hold such a map."""
        if self.found.bag_maps is None:
            return list(self.found.bag or ())
        return [at for at, kind in self.found.bag_maps if not kind]

    def needed(self) -> list[Match]:
        """The finds that are still of use. A small model clicks whatever it is offered."""
        done: set[str] = set()
        if self.goal and self._favourite() is None:
            done.add(ATLAS_NODE)
        if self.goal == "place":
            # This would use the map up.
            done.add(ACTIVATE)
        if self.placed:
            # A click on a node could take the map out again.
            done |= {MAP_DEVICE, ATLAS_NODE}
        return [match for match in self.matches if match.landmark.name not in done]

    def __str__(self) -> str:
        if self.placed:
            return "地图已经放进装置"
        if self.goal and self.held:
            return "地图拿在鼠标上，还没放进装置"
        if self.goal and self.missing == 0:
            return "要用的地图在背包里，还没放进装置"
        if self.goal and not self.taking:
            return "地图还没放进装置"
        if self.last is None:
            return ""
        more = self.last - self.first
        text = f"背包比开始时{by(more)}" if more else "背包和开始时一样多"
        if self.missing == 0:
            return f"{text}，要的张数已经取够"
        return f"{text}，还差 {self.missing} 张" if self.missing and more >= 0 else text

    @property
    def result(self) -> str:
        """What the player is told if the model ends without a word. It ends too early at times."""
        if self.goal and self.placed:
            opened = self.goal == "open" and self.in_world
            return "传送门开了。" if opened else "地图放进去了，还没激活。"
        # Without the places of the windows nobody has counted.
        counted = self.nodes is not None if self.goal else self.last is not None
        if counted and (self.goal or self.missing):
            return f"我先停在这里：{self}。"
        return "好了。"

    def next_step(
        self, size: tuple[int, int], number: Callable[[Point], str] = lambda at: ""
    ) -> str:
        """What comes next on the way of a map. Empty if there is no such way.

        Places are given in the coordinates of the model or, if it has a list, by the `number` of what is there.
        """

        def place(at: Point) -> str:
            return number(at) or f"{round(at[0] * size[0])} {round(at[1] * size[1])}"

        self.unknown = ""
        # Without the places of the windows the program knows less than the model, and at first also about what the
        # player points at.
        known = self.goal and self.nodes is not None and not self.unclear
        step = self._step(place) if known else ""
        # The same place is not measured the same every time.
        reached = re.sub(r"\d+ \d+|#\d+", "", step), str(self)
        self.repeated = self.told[reached] if step else 0
        self.told[reached] += 1
        return f"\n\n程序看下来，{step}。和截图对不上就按截图来。" if step else ""

    def _step(self, place: Callable[[Point], str]) -> str:
        found = self.found
        clicks = {
            match.landmark.name: f"click {place(match.at)}（{match.landmark.label}）"
            for match in self.matches
        }
        if self.placed and self.goal == "place":
            return "地图已经在装置里，玩家只要放进去，不要激活，写 done"
        if self.placed and self.in_world:
            return "放地图的窗口已经关上，看到传送门就办到了，写 done"
        if self.placed:
            return f"下一步是 {clicks.get(ACTIVATE, '点小窗最下面的 ACTIVATE')}"
        if self.held:
            return f"地图粘在鼠标上了，下一步是 click {place(self.held)} 放回背包，再用 ctrl+click 搬"
        if self.in_atlas and self.unsure:
            # Its title is a place where the pointer hides nothing.
            free = (self.found.edge + 1) / 2, self.found.crosses[-1][1]
            return f"鼠标挡住了背包，下一步是 move {place(free)}"
        if self.in_atlas and self.lacking:
            return (
                f"背包里没有能用的地图，下一步是 {self._close(place)}，再去仓库取一张"
            )
        if self.in_atlas and self.node is None and ACTIVATE not in clicks:
            return (
                f"星图开着，点了节点会打开放地图的小窗，下一步是 {self._choose(place)}"
            )
        if self.in_atlas:
            return self._put(place)
        if found.kinds and self.missing:
            return self._take(place)
        if self.missing and (self.taking or self.lacking or self.last == 0):
            if STASH not in clicks and self.in_world:
                self.unknown = STASH
            step = clicks.get(STASH, "打开仓库的地图页")
            return f"要用的地图还没拿，下一步是 {step}"
        if MAP_DEVICE in clicks:
            return f"下一步是 {clicks[MAP_DEVICE]}"
        if not self.in_world:
            return f"下一步是 {self._close(place)}，新截图里再找地图装置"
        self.unknown = MAP_DEVICE
        return (
            "没认出地图装置，也没认出星图。看得准哪个是地图装置，就先 move 过去，指针旁边写着 Map Device 再点；"
            "看不准就写 done，请玩家把鼠标停在装置上说“记住这个是地图装置”"
        )

    def _close(self, place: Callable[[Point], str]) -> str:
        """How the windows are closed. The player can have given Space to something else."""
        if self.stuck and self.found.crosses:
            crosses = "，".join(f"click {place(at)}" for at in self.found.crosses)
            return f"{crosses}（窗口右上角的叉）"
        return "key space 关掉窗口"

    def _take(self, place: Callable[[Point], str]) -> str:
        """The next click in the map tab. It is empty if the model has to see for itself."""
        found = self.found
        if found.pointed:
            return ""
        kinds = [kind for kind in found.kinds if kind in self.tiers]
        if self.tiers and not kinds:
            # The program does not know where these are.
            return ""
        if kinds and found.chosen not in kinds:
            return f"下一步是 click {place(found.kinds[kinds[0]])}（换到 {kinds[0]}），等新截图再取"
        if found.maps:
            kind = found.chosen or "地图"
            return f"下一步是 ctrl+click {place(found.maps[0])}（取一张 {kind}）"
        return ""

    def _choose(self, place: Callable[[Point], str]) -> str:
        """The click on a node that is not above the map, if possible on the one that the player has taught."""
        if self.this == "node":
            return f"click {place(self.pointer)}（玩家指着的节点）"
        if self.area:
            # The program cannot read the names.
            return (
                f"点 {self.area} 的节点。看不出是哪个，就先点顶上的搜索框（Highlight Maps），type {self.area}，"
                f"等新截图再点亮起来的那个；{self.area} 不是区域名，就点一个等级不高于这张地图的节点"
            )
        if node := self._favourite():
            return f"click {place(node.at)}（{node.landmark.label}）"
        if node := atlas.choose(self.nodes or (), self._tier()):
            return f"click {place(node.at)}（等级合适的节点）"
        return "点一个等级不高于这张地图的节点"

    def _tier(self) -> int:
        """The tier of the map that is used next. 0 if it is not known."""
        maps = self._fitting()
        kinds = {maps[0][1]} if maps else self.tiers
        return min((int(kind[1:]) for kind in kinds if kind[1:].isdigit()), default=0)

    def _favourite(self) -> Match | None:
        """The node that the player has taught, unless another area is wanted or the map is too low for it."""
        for match in self.matches:
            if match.landmark.name == ATLAS_NODE and not self.area:
                if not atlas.above(self.nodes or (), match.at, self._tier()):
                    return match
        return None

    def _put(self, place: Callable[[Point], str]) -> str:
        """How the map gets from the inventory into the small window."""
        if maps := self._fitting():
            at, kind = maps[0]
            return f"节点点过了，下一步是 ctrl+click {place(at)}（把背包里的{kind}地图放进小窗）"
        if self.found.bag is None:
            return "节点点过了，下一步是 ctrl+click 背包里要用的地图；看不到背包就先 key i 打开"
        cells = "；".join(place(at) for at in self._unclear())
        return (
            f"节点点过了，下一步是 ctrl+click 背包里要用的地图。可能是地图的格子有 {cells}，哪个是要看图认，"
            "拿不准就先 move 过去看说明"
        )
