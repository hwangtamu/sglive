"""Walks to what the player needs and cannot see: the personal stash, or Faustus, who exchanges currency.

Both stand in the player's hideout. From elsewhere the character goes home first, on the cheapest way that the game
allows. There it follows the small map, and what is known from an earlier visit.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping

from PIL import Image

from companion import control, landmarks, places, scene
from companion.control import Action
from companion.journal import TOWN
from companion.landmarks import FAUSTUS, KNOWN, MAP_DEVICE, STASH
from companion.ocr import letters
from companion.panels import Point
from companion.play import Player, Stopped

# What the character can walk to by the names that the game writes over them.
WAYPOINT = "waypoint"
NAMES = scene.WORLD_NAMES | {"仓库": STASH, "waypoint": WAYPOINT}
SPOKEN = {name: KNOWN[name][0] for name in (STASH, FAUSTUS, MAP_DEVICE)} | {
    WAYPOINT: "传送点"
}

# Only direct requests can spend a scroll or move the character.
SAYS_STASH = re.compile(r"仓库|储物箱|\bstash\b", re.IGNORECASE)
GO = re.compile(
    r"打开|开仓库|走到|去|找到?|前往|换到|切到|存入|放进|取出|从仓库.*[拿取]|"
    r"\b(?:open|go to|walk to|reach|find|navigate to|switch to|head to)\b",
    re.IGNORECASE,
)
EXCLUDE = re.compile(
    r"公会|工会|行会|帮会|别|不要|不用|不想|怎么|在哪|为什么|关闭|有没有|是否|了吗|"
    r"\b(?:guild|don't|not|never|how|where|why|close|without|is|was|did|when)\b",
    re.IGNORECASE,
)
ONLY_STASH = re.compile(
    r"(?:(?:打开|走到|去|找到?|前往)(?:我的)?(?:仓库|储物箱)|"
    r"(?:open|go to|walk to|reach|find|navigate to|head to) (?:the |my )?stash)[。.!！]?",
    re.IGNORECASE,
)
DESTINATIONS = {
    letters(place)
    for place in (
        "Lioneye's Watch",
        "The Forest Encampment",
        "The Sarn Encampment",
        "Highgate",
        "Overseer's Tower",
        "The Bridge Encampment",
        "Oriath Docks",
        "Oriath",
        "Karui Shores",
        "Kingsmarch",
        "The Rogue Harbour",
    )
}
# "回藏身处", "take me back to my hideout".
HOME = re.compile(
    r"(?:(?:请|帮我|我要|我想|带我|先|快|传送)*(?:返?回|去|到)+(?:我的?|自己的?)*(?:藏身处|家)(?:里|去|吧)*|"
    r"(?:please )?(?:go|return|travel|(?:take|bring) me)(?: back)?(?: to)?(?: my| the)? (?:home|hideout))[。.!！]?",
    re.IGNORECASE,
)
# How long the game has to open a portal, to take a command, to leave an area, and to load the next one.
PORTAL_WAIT, COMMAND_WAIT, LEAVE_WAIT, LOAD_WAIT = 4.0, 6.0, 15.0, 45.0
# So long the character has to get into a portal before that is clicked again, and so often it is clicked. How often the
# scroll is looked for: what flies around in a fight can hide what the game says about it.
ENTERS, PORTAL_CLICKS, SCROLL_LOOKS = 7.0, 3, 2
# So long after it has begun to load an area it surely shows it, if its log does not say so. That is the case if the
# game speaks another language.
SURELY = 8.0
# So often a command is typed. The game can miss it, and one try can be spent on finding out that the chat was
# already open, or that a menu stood in the way.
MOST_TYPED = 3
# How long names take to appear, and how long after a step a window can still open. A window takes a while to go away.
# If it is there after so many more looks, the key is pressed once more. So often it is pressed and looked in all.
LABEL_DELAY, STEP_DELAY = 0.25, 0.55
# What the button says that brings a dead character back in a town, and how long that has to begin.
IN_TOWN, RISES = "resurrectintown", 8.0
# So many of the names that were read are written into the log when a portal was not among them.
MOST_TOLD = 25
CLOSING, CLOSES = 2, 8
# So many clicks on a waypoint may miss it.
MOST_MISSED = 3

# A waypoint opens a map of the world. The places of the player are icons on it, so far to the right of its title and
# below that, in heights of the window. What the game says about the one below the pointer tells which one it is. The
# one of the hideout is tried first, and then its neighbours, because there is one more for every place that was found.
WORLD, OWN_HIDEOUT = "world", "yourhideout"
ICONS = 0.265, (0.427, 0.389, 0.465, 0.351, 0.312, 0.274, 0.235, 0.197, 0.16)
EXPLAINED = 1.0
# So often a click on the ground can hit somebody and open a window, before the player has to clear the way.
MOST_WINDOWS = 2
# So close to the character its name should be readable. If it is not so often, the map or the memory must be wrong.
IN_VIEW, MOST_DOUBTS = 0.3, 2
# From so far away the character takes longer steps. All ways are in heights of the window.
FAR_AWAY = 1.0


class NoPortal(Stopped):
    """There is no way back from here but on foot."""


def requested(text: str) -> bool:
    return bool(
        SAYS_STASH.search(text) and GO.search(text) and not EXCLUDE.search(text)
    )


def is_scroll(name: str) -> bool:
    return letters(name).startswith("portalscroll")


def find(goal: str, seen: scene.Scene) -> scene.Thing | None:
    """What has the name of the goal in the world. If there are several, the one closest to the character."""
    return min(
        (t for t in seen.things if t.in_world and NAMES.get(letters(t.text)) == goal),
        key=far,
        default=None,
    )


def far(thing: scene.Thing) -> float:
    """How far something is from the character, for telling which of several is the closest."""
    return math.dist(thing.at, (0.5, 0.5))


def heading(seen: scene.Scene, goal: str = STASH) -> str:
    return next((way for name, way in seen.around if letters(name) == goal), "")


def minimap(jpeg: bytes):
    """The inset map occupies a square at the upper right, scaled with HUD height."""
    import numpy as np

    with Image.open(io.BytesIO(jpeg)) as image:
        side = round(image.height * scene.MAP_WIDTH)
        return np.asarray(
            image.crop((image.width - side, 0, image.width, side)).resize((390, 390))
        )


def chest_direction(inset) -> str:
    """Prefer the brown chest with a silver rim to gold markers at the edge."""
    import cv2
    import numpy as np

    # Coarse brightness profile of the slanted lid, sampled in Lioneye's Watch.
    lid = np.array(
        [
            [int(c) for c in row]
            for row in (
                "1000000111",
                "0025420111",
                "0232234311",
                "0432323442",
                "1244333251",
                "1124444230",
                "1114333111",
                "1102112101",
                "1000011011",
                "1000000111",
            )
        ],
        dtype=np.float32,
    )
    gray = cv2.cvtColor(inset, cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 1).astype(np.float32)
    scores = cv2.matchTemplate(blurred, cv2.resize(lid, (20, 20)), cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    hsv = cv2.cvtColor(inset, cv2.COLOR_RGB2HSV)
    silver = cv2.inRange(hsv[y : y + 20, x : x + 20], (0, 0, 140), (179, 80, 255))
    if score > 0.78 and cv2.countNonZero(silver) >= 15:
        return scene.DIRECTIONS[round(math.atan2(y - 180, x - 190) * 4 / math.pi) % 8]
    gold = cv2.inRange(hsv, (15, 85, 155), (35, 255, 255))
    # At the edge of the map icons stack on top of one another. Follow the
    # densest group towards the vendors, not a lone arrow pointing back.
    gold[:10] = gold[372:] = 0
    gold[:, :18] = gold[:, 382:] = 0
    density = cv2.boxFilter(
        gold // 255,
        cv2.CV_32F,
        (76, 76),
        normalize=False,
        borderType=cv2.BORDER_CONSTANT,
    )
    _, count, _, (x, y) = cv2.minMaxLoc(density)
    if count >= 175:
        top, left = max(0, y - 38), max(0, x - 38)
        rows, cols = np.nonzero(gold[top : y + 38, left : x + 38])
        dx, dy = left + cols.mean() - 200, top + rows.mean() - 190
        if math.hypot(dx, dy) > 18:
            return scene.DIRECTIONS[round(math.atan2(dy, dx) * 4 / math.pi) % 8]
    return ""


def map_shifted(one, two) -> bool:
    """Fixed quest headings can mask movement when there are no nearby world labels."""
    import cv2

    delta = cv2.absdiff(one, two)
    return cv2.countNonZero(cv2.inRange(delta, (26, 26, 26), (255, 255, 255))) > 1800


def in_town(area: str, seen: scene.Scene) -> bool:
    if area:
        return bool(TOWN.match(area))
    return bool(heading(seen)) or any(
        thing.in_world and letters(thing.text) in {"guildstash", "mapdevice"}
        for thing in seen.things
    )


def ready(seen: scene.Scene) -> bool:
    """A loading screen may have no names. An empty street still has the HUD."""
    return bool(seen.things or seen.state or seen.around)


def portal(seen: scene.Scene) -> scene.Thing | None:
    for thing in seen.things:
        if not thing.in_world:
            continue
        name = letters(thing.text).removeprefix("portalto")
        if name in DESTINATIONS or name.endswith("hideout"):
            return thing
    return None


class Search:
    """Follow the minimap, otherwise sweep expanding squares. Turn away from blocked paths."""

    def __init__(self) -> None:
        self.side = self.steps = 0
        self.blocked: set[str] = set()

    def next_way(self, hint: str) -> str:
        # Left, up, right twice, down twice, left three times, ...
        index, turns = (4 + self.side * 2) % 8, (0, 2, -2, 1, -1, 3, -3, 4)
        if hint:
            # What stands in the way there is passed on one side.
            index, turns = scene.DIRECTIONS.index(hint), (0, 1, -1, 2, -2, 3, -3, 4)
        for offset in turns:
            way = scene.DIRECTIONS[(index + offset) % 8]
            if way not in self.blocked:
                return way
        raise Stopped("周围没有能走的路，已停止。")

    def update(self, way: str, moved: bool) -> None:
        if not moved:
            self.blocked.add(way)
            return
        self.blocked.clear()
        self.steps += 1
        if self.steps >= 1 + self.side // 2:
            self.side += 1
            self.steps = 0


class Navigator:
    def __init__(self, player: Player) -> None:
        self.p, self.places = player, player.companion.places
        # How often the goal was said to be where its name cannot be read.
        self.doubts = 0
        # What the game had refused before the last try to go home. It can be read for a while.
        self.refused: Counter[str] = Counter()

    @property
    def area(self) -> str:
        return self.p.companion.journal.state.area_id

    @property
    def seen(self) -> scene.Scene:
        return self.p.view.scene

    @property
    def at_home(self) -> bool:
        return self.area.startswith("Hideout")

    async def answer(self, words: str) -> str | None:
        """Does what the words ask for, and gives what to say then. None if there is more to do than to go there."""
        if HOME.fullmatch(words.strip()) and self.area:
            return "到藏身处了。" if await self.go_home() else "已经在藏身处了。"
        if requested(words) and await self.reach():
            if ONLY_STASH.fullmatch(words.strip()):
                return "个人仓库已打开。"
        return None

    async def go(self, place: str) -> str:
        """Goes to a place that the large model names. Gives what the player calls it."""
        called = letters(place)
        if any(name in called for name in ("藏身处", "家", "hideout", "home")):
            if not self.area:
                raise ValueError(
                    "读不到游戏日志，不知道人在哪里。改用 key enter，type /hideout，key enter"
                )
            if not await self.go_home():
                raise ValueError(
                    "人已经在藏身处了。看不见的仓库和浮士德用 goto 仓库、goto 浮士德去找"
                )
            return "藏身处"
        spoken = sorted(landmarks.NAMES, key=len, reverse=True)
        goal = next((landmarks.NAMES[name] for name in spoken if name in called), "")
        if goal not in (STASH, FAUSTUS):
            raise ValueError(
                f"goto 去不了「{place}」，只能去藏身处、仓库、浮士德、城镇、传送点、出口和写英文名的剧情区域。别的地方用 walk"
            )
        await self.reach(goal, force=True)
        return SPOKEN[goal]

    async def reach(self, goal: str = STASH, *, force: bool = False) -> bool:
        """Goes to where the goal can be seen, and opens the stash. False leaves a goal that can be seen already to the
        ordinary model-driven loop."""
        p = self.p
        p.in_front()
        p.view = await p.look()
        if goal == STASH and letters(self.seen.left) == "stash":
            return force
        here = find(goal, self.seen)
        if here and not self.places.knows(self.area, goal):
            self.learn(await self.names())
        if not force and (here or not self.area and not in_town("", self.seen)):
            return False
        control.letters_only()
        p.companion.show(f"正在找{SPOKEN[goal]}……")
        try:
            await self.clear()
            if not find(goal, self.seen) and self.area and not self.stands_in(goal):
                await self.go_home()
            with self.names_shown():
                target = await self.search(goal)
                if goal == STASH and target:
                    await self.open(target)
            if goal == STASH:
                p.changed = True
                p.history.append("已走到个人仓库并确认仓库窗口打开。")
            return True
        except (ValueError, OSError) as error:
            raise Stopped(f"去找{SPOKEN[goal]}时停下来了：{error}") from error

    def stands_in(self, goal: str) -> bool:
        """Whether the goal is somewhere in this area. A town of the campaign has a stash too, but it is full of people
        who would be in the way, and Faustus is only sure to be at home."""
        town = TOWN.match(self.area) and not self.area.lower().endswith("town")
        return self.at_home or goal == STASH and bool(town)

    async def clear(self) -> None:
        """Closes the windows that hide the world, and ends a conversation. That can come back when the window is gone
        that was opened from it."""
        p, last, looks = self.p, None, 0
        for _ in range(CLOSES):
            if at := scene.chat_button(p.view.words, p.view.size):
                # It keeps the space bar for itself. What stands in it must not be sent with the next command.
                p.in_front()
                p.note("聊天框开着，清空输入框，把它关掉")
                for key in control.EMPTIES:
                    await control.press_key(key)
                await p.press_button(Action("click", "", "close the chat"), at)
                await p.settle(p.view)
                p.chatting = False
                continue
            if button := scene.menu(self.seen):
                # The menu that Escape opens has no title and covers nothing that `covered` counts, and the space
                # bar does not close it. Its own CONTINUE does, without the forbidden key.
                p.in_front()
                p.note("关掉 Esc 菜单：点 CONTINUE")
                await p.press_button(Action("click", "", "click CONTINUE"), button.at)
                await p.settle(p.view)
                last, looks = None, 0
                continue
            if not scene.covered(self.seen):
                return
            titled = scene.titled(self.seen)
            p.in_front()
            if titled == last and looks < CLOSING:
                await asyncio.sleep(LABEL_DELAY)
                p.view, looks = await p.look(), looks + 1
            elif titled or titled != last:
                # A game that has just come to the front can miss the key.
                await p.press("space")
                last, looks = titled, 0
            else:
                # Loose words can be anywhere in the world.
                return
        if scene.titled(self.seen) or scene.menu(self.seen):
            raise Stopped("窗口挡住了路，没法走。")

    @contextlib.contextmanager
    def names_shown(self) -> Iterator[None]:
        """Shows the names of everything, also through a click on one of them."""
        self.p.in_front()
        self.p.hold("alt")
        try:
            yield
        finally:
            self.p.release("alt")

    # ---- The way home

    async def go_home(self) -> bool:
        """Goes to the hideout from wherever the character is. False if that is here."""
        p = self.p
        if self.at_home:
            return False
        control.letters_only()
        p.companion.show("先回藏身处……")
        # The request can be old, and another window can have the keyboard by now. What is pressed from here on is
        # meant for the game.
        await p.to_front()
        p.view = await p.look()
        if await self.rise() and self.at_home:
            return True
        await self.clear()
        if not await self.by_command() and not await self.by_name():
            # What costs nothing does not work here.
            if TOWN.match(self.area):
                raise Stopped("游戏不让从这里回藏身处。")
            await self.by_scroll()
        if not self.at_home and not await self.by_command():
            raise Stopped("到城镇了，但是游戏不让从这里回藏身处。")
        return True

    def grave(self) -> Point | None:
        """Where the button is that brings a dead character back in a town. The other one leaves it where it died."""
        width, height = self.p.view.size
        for word in self.p.view.words:
            x, y = word.centre[0] / width, word.centre[1] / height
            # The chat is not in the middle.
            if 0.35 < x < 0.65 and letters(word.text) == IN_TOWN:
                return x, y
        return None

    async def rise(self) -> bool:
        """Brings a dead character back. False if it is not dead."""
        p = self.p
        if self.grave() is None:
            return False
        for _ in range(MOST_TYPED):
            if at := self.grave():
                p.note("角色死了，点 RESURRECT IN TOWN")
                self.refused = scene.refusals(p.view.words)
                await p.to_front()
                await p.press_button(Action("click", "", "click RESURRECT IN TOWN"), at)
            if await self.arrive(
                lambda: self.at_home or bool(TOWN.match(self.area)), RISES
            ):
                return True
        raise Stopped("角色死了，点了复活，但是没能回到城镇。")

    async def by_command(self) -> bool:
        """Types the command for the hideout, which only works in towns. False if the game does not take it.

        Nothing is taken for typed before the chat's input line shows it. Enter only opens the chat if it is shut,
        and shuts it if it is open; a menu or another window in front takes the keys instead, and the letters then
        open windows of their own. Sending blindly in any of those states leaves the next try in the same state.
        """
        p = self.p
        if not TOWN.match(self.area):
            return False
        for _ in range(MOST_TYPED):
            await p.to_front()
            p.view = await p.look()
            await self.clear()
            if scene.titled(self.seen) or self.seen.found.bag is not None:
                raise Stopped("还有窗口开着，没法回藏身处。")
            p.note("从城镇回藏身处：/hideout")
            if not scene.draft(p.view.words, p.view.size, "/hideout"):
                # It does not stand there from an earlier try, with the chat still open.
                await p.to_front()
                await p.press("enter")
                await p.to_front()
                await p.write("/hideout")
                if not scene.draft(p.view.words, p.view.size, "/hideout"):
                    p.note("聊天框里没看到 /hideout，不发送，清掉挡路的再来")
                    continue
            await p.to_front()
            self.refused = scene.refusals(p.view.words)
            await p.press("enter")
            p.chatting = False
            if await self.arrive(lambda: self.at_home, COMMAND_WAIT):
                return True
            if self.refusal():
                return False
            if self.at_home:
                break
            # What was typed can have opened windows instead.
            await self.clear()
        raise Stopped("没能确认进入藏身处，已停止。")

    async def by_scroll(self) -> None:
        """Opens a portal with a scroll, and takes it."""
        await self.use_scroll(self.area)
        if not await self.by_name(PORTAL_WAIT):
            # The picture that is kept can be from before that. This tells what there was to choose from.
            names = [f"{one.text}（{one.part}）" for one in self.seen.things]
            self.p.note(
                f"等传送门时读到的：{'、'.join(names[:MOST_TOLD]) or '什么都没有'}"
            )
            raise Stopped("没认出回城传送门，不再使用卷轴。")

    async def by_name(self, seconds: float = 0) -> bool:
        """Takes a waypoint or a portal whose name can be read. False if there is none. `seconds` is how long a portal
        that was just opened has to appear."""
        p, origin, until = self.p, self.area, time.monotonic() + seconds
        if not seconds:
            self.refused = scene.refusals(p.view.words)
        with self.names_shown():
            while True:
                await asyncio.sleep(LABEL_DELAY)
                p.in_front()
                p.view = await p.look()
                ways = filter(None, (find(WAYPOINT, self.seen), portal(self.seen)))
                target = min(ways, key=far, default=None)
                why = self.refusal()
                if target or why or time.monotonic() >= until:
                    break
            if not target:
                if why:
                    p.note(f"游戏不让走：{why}")
                    raise NoPortal(
                        "这里不能开回城传送门。走到看得见传送点（WAYPOINT）的地方再叫我。"
                    )
                return False
            p.in_front()
            if self.area != origin or scene.titled(self.seen):
                raise Stopped("区域或窗口变了，已停止回城。")
            p.note(f"回城：{target.text}")
            on_foot = NAMES.get(letters(target.text)) == WAYPOINT
            if on_foot:
                await self.open_world(target)
            else:
                await p.press_button(Action("click", "", "click portal"), target.at)
        if not on_foot and await self.enters(origin):
            return True
        await self.leave(origin, on_foot)
        return True

    async def enters(self, origin: str) -> bool:
        """Whether the character gets into the portal that was clicked. Somebody in the way or a window can keep it from
        that, so it is clicked again. The last click is left to who waits longer."""

        def left() -> bool:
            return self.area != origin and bool(TOWN.match(self.area))

        p = self.p
        for _ in range(PORTAL_CLICKS - 1):
            if await self.arrive(left, ENTERS):
                return True
            if self.area != origin or self.refusal():
                return False
            await self.clear()
            with self.names_shown():
                await asyncio.sleep(LABEL_DELAY)
                p.in_front()
                p.view = await p.look()
                target = portal(self.seen)
                if self.area != origin or scene.titled(self.seen):
                    return False
                if target is None:
                    continue
                p.note(f"还没走进传送门，再点一次：{target.text}")
                await p.press_button(Action("click", "", "click portal"), target.at)
        return False

    async def open_world(self, waypoint: scene.Thing) -> None:
        """Clicks a waypoint while the names are shown. Without them nobody could tell that the character is still on
        the way. A click can miss it if somebody walks."""
        p, target = self.p, waypoint
        for _ in range(MOST_MISSED):
            if not target:
                break
            p.in_front()
            await p.press_button(Action("click", "", "click waypoint"), target.at)
            await p.settle(p.view, aim=target)
            if self.world_open():
                return
            target = find(WAYPOINT, self.seen)
        raise Stopped("点了传送点，世界地图没有打开。")

    def world_open(self) -> bool:
        return letters(self.seen.left) == WORLD

    async def leave(self, origin: str, by_waypoint: bool) -> None:
        """What comes after the click on a portal, or on a waypoint that has opened the map of the world."""
        if by_waypoint:
            await self.travel()
        if not await self.arrive(
            lambda: self.area != origin and bool(TOWN.match(self.area))
        ):
            raise Stopped("还没确认到达城镇或藏身处，已停止。")

    async def travel(self) -> None:
        """Chooses the own hideout on the map that the waypoint has opened."""
        p = self.p
        (across, downs), (width, height) = ICONS, p.view.size
        title = next(w for w in p.view.words if letters(w.text) == WORLD)
        left, top = title.centre
        for down in downs:
            at = (left + across * height) / width, top / height + down
            p.in_front()
            control.move_pointer(*p.on_screen(at))
            until = time.monotonic() + EXPLAINED
            while time.monotonic() < until:
                await asyncio.sleep(LABEL_DELAY / 2)
                p.view = await p.look()
                if any(OWN_HIDEOUT in letters(word.text) for word in p.view.words):
                    p.in_front()
                    p.note(f"世界地图上的藏身处：{at}")
                    await p.press_button(Action("click", "", "click hideout"), at)
                    return
        raise Stopped("世界地图上没找到自己的藏身处。")

    async def arrive(
        self, there: Callable[[], bool], seconds: float | None = None
    ) -> bool:
        """Waits until the log says that the character is there and the game shows it. False if it does not let the
        character go, or takes too long. `seconds` is how long it has to begin."""
        p, begun, loads = self.p, time.monotonic(), 0.0
        until = begun + (seconds or LEAVE_WAIT)
        while time.monotonic() < until:
            await asyncio.sleep(LABEL_DELAY)
            # The way home is already taken. Another window coming to the front while the area loads is no reason
            # to give up on confirming it.
            await p.to_front()
            now = time.monotonic()
            if there() and not loads:
                loads, until = now, now + LOAD_WAIT
            # The log names the next area at once, but the old one is still to be seen for a while, where nothing can be
            # done any more. Only when the character is there it says that it has entered.
            entered = self.p.companion.journal.state.area_name or now - loads > SURELY
            arrived = there() and entered
            p.view = await p.look()
            if arrived and ready(self.seen):
                return True
            if not there() and self.refusal():
                return False
        return False

    def refusal(self) -> str:
        """Why the game does not let the character go, if it has said so since the last try."""
        return next(iter(scene.refusals(self.p.view.words) - self.refused), "")

    async def use_scroll(self, origin: str) -> None:
        """Only right-clicks a cell of which the game says that a Portal Scroll lies there."""
        p = self.p
        p.in_front()
        if self.area != origin or scene.titled(self.seen):
            raise Stopped("区域或窗口变了，已停止回城。")
        if scene.covered(self.seen):
            # A window without a title lies over the inventory.
            p.note("先关掉挡着的窗口")
            await p.press("space")
        await p.press("i")
        if letters(self.seen.right) != "inventory":
            raise Stopped("没能打开背包检查回城卷轴。")
        for looks in range(SCROLL_LOOKS):
            if looks:
                p.note("没认出回城卷轴，再看一遍背包")
                p.in_front()
                await p.park()
            if cell := await self.lies_at(is_scroll, origin):
                break
        p.in_front()
        if cell is None:
            await p.press("i")
            raise NoPortal("没看到回城传送门，也没在背包里认出回城卷轴。")
        p.note("使用一张回城卷轴")
        self.refused = scene.refusals(p.view.words)
        await p.press_button(Action("rclick", "", "rclick Portal Scroll"), cell.at)
        p.in_front()
        await p.press("i")

    async def lies_at(
        self, wanted: Callable[[str], bool], origin: str
    ) -> scene.Thing | None:
        """The cell of the open inventory with something that has such a name, once the game has said so. The pointer is
        on it then."""
        p = self.p
        before, told = p.view, self.seen.told
        # Most things are known by their icons. If one of them is what is wanted it comes first, and what is something
        # else is not looked at.
        known = await asyncio.to_thread(p.lying, self.seen)
        cells = [
            thing
            for thing in self.seen.things
            if thing.part == scene.BAG
            and (thing.text not in known or wanted(known[thing.text]))
        ]
        for cell in sorted(cells, key=lambda cell: cell.text not in known):
            told = await self.told_about(cell, origin, told)
            if wanted(scene.item_name(told)) != (cell.text in known):
                # What was said about the last cell can linger, so it is read once more in isolation.
                p.in_front()
                await p.park()
                told = () if self.seen.told else await self.told_about(cell, origin)
            if name := scene.item_name(told):
                await asyncio.to_thread(p.remember, before, cell, name)
            if wanted(name):
                return cell
        return None

    async def told_about(
        self, cell: scene.Thing, origin: str, last: tuple[str, ...] = ()
    ) -> tuple[str, ...]:
        """What the game says about the item in a cell of the inventory."""
        self.p.in_front()
        told = await self.p.told_about(cell.at, last)
        if self.area != origin or letters(self.seen.right) != "inventory":
            raise Stopped("区域或背包变了，已停止回城。")
        return told

    # ---- The way to the goal

    async def search(self, goal: str) -> scene.Thing | None:
        """Walks until the name of the goal can be read. The names of everything have to be shown. None if a click on
        the ground has opened the stash that is looked for."""
        p, route, way, advanced, closed = self.p, Search(), "", False, 0
        most = p.companion.settings.companion_max_steps
        for step in range(most + 1):
            # An interaction can open its window after movement seems to stop.
            await asyncio.sleep(STEP_DELAY if step else LABEL_DELAY)
            p.in_front()
            p.view = await p.look()
            if goal == STASH and letters(self.seen.left) == "stash":
                return None
            if scene.covered(self.seen) or self.seen.found.bag is not None:
                if not way or closed == MOST_WINDOWS or self.only_inventory():
                    raise Stopped(f"出现了别的窗口，已停止找{SPOKEN[goal]}。")
                # The button went down on somebody who has something to say. With Alt the key opens a menu of Windows.
                p.note(f"点到人了，关掉窗口：{scene.summary(self.seen)}")
                p.answered.append(p.trod)
                p.release("alt")
                await self.clear()
                p.hold("alt")
                way, closed = "", closed + 1
                continue
            if way:
                route.update(way, advanced)
                if advanced:
                    p.answered.clear()
            target = find(goal, self.seen)
            if target and not step and self.places.knows(self.area, goal):
                return target
            names = await self.names()
            self.learn(names)
            if target:
                return target
            if step == most:
                break
            if not in_town(self.area, self.seen) or not ready(self.seen):
                raise Stopped(f"无法确认角色在城镇或藏身处，已停止找{SPOKEN[goal]}。")
            inset = minimap(p.view.picture.jpeg)
            hint, long = self.hint(goal, names, inset)
            way = route.next_way(hint)
            before = p.view
            p.in_front()
            try:
                await p.walk(way, avoid_targets=True, long=long and way == hint)
            except ValueError:
                route.update(way, False)
                way = ""
                continue
            await p.settle(before)
            moved = scene.moved(before.scene, self.seen)
            advanced = scene.walked(before.scene, self.seen) or map_shifted(
                inset, minimap(p.view.picture.jpeg)
            )
            p.note(
                f"找{SPOKEN[goal]}：{way}，小地图方向 {hint or '未知'}，画面位移 {moved}"
            )
        raise Stopped(f"在附近走了一圈，没找到{SPOKEN[goal]}，已停止。")

    def only_inventory(self) -> bool:
        """Whether nothing but the inventory is open. The player has opened that, and wants to do something else."""
        others = self.seen._replace(right="")
        return bool(self.seen.right) and not scene.covered(others)

    async def names(self) -> dict[str, Point]:
        return await asyncio.to_thread(places.on_map, self.p.view.picture.jpeg)

    def learn(self, names: Mapping[str, Point]) -> None:
        """Remembers where the goals are that can be seen now."""
        width, height = self.p.view.size
        for goal in SPOKEN:
            if thing := find(goal, self.seen):
                way = places.ground(thing.at, width / height)
                self.places.learn(self.area, goal, way, names)

    def hint(self, goal: str, names: Mapping[str, Point], inset) -> tuple[str, bool]:
        """In which direction the goal is, and whether it is far away. The direction is empty if nobody can tell."""
        if way := names.get(goal) or self.places.find(self.area, goal, names):
            distance = math.hypot(*way)
            self.doubts += distance < IN_VIEW
            if self.doubts > MOST_DOUBTS:
                return "", False
            return places.direction(way), distance > FAR_AWAY
        chest = chest_direction(inset) if goal == STASH else ""
        return heading(self.seen, goal) or chest, False

    async def open(self, stash: scene.Thing) -> None:
        p = self.p
        p.in_front()
        await p.press_button(Action("click", "", "click STASH"), stash.at)
        await p.settle(p.view, aim=stash)
        if letters(self.seen.left) != "stash":
            raise Stopped("看到了仓库，但没能确认个人仓库已打开。")
