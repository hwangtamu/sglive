"""Reach the personal stash before handing the open window to the normal action loop."""

from __future__ import annotations

import asyncio
import io
import math
import re
import time

from PIL import Image

from companion import control, scene
from companion.control import Action
from companion.journal import TOWN
from companion.ocr import letters
from companion.play import Player, Stopped

# Only direct requests can spend a scroll or move the character.
STASH = re.compile(r"仓库|储物箱|\bstash\b", re.IGNORECASE)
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
PORTAL_WAIT, LOAD_WAIT = 4.0, 15.0
LABEL_DELAY = 0.25


def requested(text: str) -> bool:
    return bool(STASH.search(text) and GO.search(text) and not EXCLUDE.search(text))


def stash(seen: scene.Scene) -> scene.Thing | None:
    return next(
        (t for t in seen.things if t.in_world and letters(t.text) in {"stash", "仓库"}),
        None,
    )


def heading(seen: scene.Scene) -> str:
    return next((way for name, way in seen.around if letters(name) == "stash"), "")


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
        if hint and hint not in self.blocked:
            return hint
        # Left, up, right twice, down twice, left three times, ...
        index = (4 + self.side * 2) % 8
        for offset in (0, 2, -2, 1, -1, 3, -3, 4):
            way = scene.DIRECTIONS[(index + offset) % 8]
            if way not in self.blocked:
                return way
        raise Stopped("周围没有能走的路，没找到仓库。")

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
        self.p = player

    @property
    def area(self) -> str:
        return self.p.companion.journal.state.area_id

    @property
    def seen(self) -> scene.Scene:
        return self.p.view.scene

    async def reach(self, *, force: bool = False) -> bool:
        """False leaves an already visible target to the ordinary model-driven loop."""
        p = self.p
        p.in_front()
        p.view = await p.look()
        if letters(self.seen.left) == "stash":
            return force
        if not force and (
            stash(self.seen) or not self.area and not in_town("", self.seen)
        ):
            return False
        control.letters_only()
        p.companion.show("正在找仓库……")
        try:
            if scene.covered(self.seen):
                p.in_front()
                await p.press("space")
                if scene.covered(self.seen):
                    raise Stopped("窗口挡住了路，没法去仓库。")
            if not stash(self.seen) and self.area and not TOWN.match(self.area):
                await self.return_to_town()
            if not stash(self.seen) and self.area.lower().endswith("town"):
                await self.from_town()
            await self.search()
            p.changed = True
            p.history.append("已走到个人仓库并确认仓库窗口打开。")
            return True
        except (ValueError, OSError) as error:
            raise Stopped(f"去仓库时停下来了：{error}") from error

    async def from_town(self) -> None:
        """Avoid walking through other players and interactable NPCs in public towns."""
        p = self.p
        if scene.covered(self.seen) or self.seen.found.bag is not None:
            raise Stopped("还有窗口开着，没法回藏身处。")
        p.note("从城镇回藏身处：/hideout")
        p.in_front()
        await p.press("enter")
        p.in_front()
        await p.write("/hideout")
        p.in_front()
        await p.press("enter")
        until = time.monotonic() + LOAD_WAIT
        while time.monotonic() < until:
            await asyncio.sleep(LABEL_DELAY)
            p.in_front()
            p.view = await p.look()
            if self.area.startswith("Hideout") and ready(self.seen):
                return
        raise Stopped("没能确认进入藏身处，已停止。")

    async def search(self) -> None:
        p, route = self.p, Search()
        p.in_front()
        p.hold("alt")
        try:
            for step in range(p.companion.settings.companion_max_steps + 1):
                # An interaction can open its window after movement seems to stop.
                await asyncio.sleep(0.55 if step else LABEL_DELAY)
                p.in_front()
                p.view = await p.look()
                if scene.covered(self.seen) or self.seen.found.bag is not None:
                    raise Stopped("出现了别的窗口，已停止找仓库。")
                if target := stash(self.seen):
                    p.in_front()
                    await p.press_button(Action("click", "", "click STASH"), target.at)
                    await p.settle(p.view, aim=target)
                    if letters(self.seen.left) != "stash":
                        raise Stopped("看到了仓库，但没能确认个人仓库已打开。")
                    return
                if step == p.companion.settings.companion_max_steps:
                    break
                inset = minimap(p.view.picture.jpeg)
                hint = heading(self.seen) or chest_direction(inset)
                if not in_town(self.area, self.seen) or not ready(self.seen):
                    raise Stopped("无法确认角色在城镇或藏身处，已停止找仓库。")
                way = route.next_way(hint)
                before = p.view
                p.in_front()
                try:
                    await p.walk(way, avoid_targets=True)
                except ValueError:
                    route.update(way, False)
                    continue
                await p.settle(before)
                moved = scene.moved(before.scene, self.seen)
                advanced = scene.walked(before.scene, self.seen) or map_shifted(
                    inset, minimap(p.view.picture.jpeg)
                )
                p.note(f"找仓库：{way}，小地图方向 {hint or '未知'}，画面位移 {moved}")
                route.update(way, advanced)
        finally:
            p.release("alt")
        raise Stopped("在附近走了一圈，没找到个人仓库，已停止。")

    async def return_to_town(self) -> None:
        p = self.p
        origin = self.area
        if not await self.enter_portal(origin, wait=False):
            await self.use_scroll(origin)
            if not await self.enter_portal(origin, wait=True):
                raise Stopped("没认出回城传送门，不再使用卷轴。")
        until = time.monotonic() + LOAD_WAIT
        while time.monotonic() < until:
            await asyncio.sleep(0.2)
            p.in_front()
            p.view = await p.look()
            if stash(self.seen) or TOWN.match(self.area) and ready(self.seen):
                return
        raise Stopped("还没确认到达城镇或藏身处，已停止。")

    async def enter_portal(self, origin: str, *, wait: bool) -> bool:
        """Keep hidden labels visible through the click, including on a newly cast portal."""
        p = self.p
        target = portal(self.seen)
        reveal = not target
        if reveal:
            p.in_front()
            p.hold("alt")
        try:
            until = time.monotonic() + PORTAL_WAIT
            while not target:
                await asyncio.sleep(LABEL_DELAY)
                p.in_front()
                p.view = await p.look()
                target = portal(self.seen)
                if not wait or time.monotonic() >= until:
                    break
            if not target:
                return False
            p.in_front()
            if self.area != origin or scene.covered(self.seen):
                raise Stopped("区域或窗口变了，已停止回城。")
            p.note(f"回城：{target.text}")
            await p.press_button(Action("click", "", "click portal"), target.at)
            return True
        finally:
            if reveal:
                p.release("alt")

    async def use_scroll(self, origin: str) -> None:
        """Only right-click a cell whose current tooltip identifies a Portal Scroll."""
        p = self.p
        p.in_front()
        if self.area != origin or scene.covered(self.seen):
            raise Stopped("区域或窗口变了，已停止回城。")
        await p.press("i")
        if letters(self.seen.right) != "inventory":
            raise Stopped("没能打开背包检查回城卷轴。")
        for cell in self.seen.things:
            if cell.part != scene.BAG or not await self.scroll_at(cell, origin):
                continue
            # A tooltip can linger from the preceding cell. Verify it in isolation.
            p.in_front()
            await p.park()
            if self.seen.told or not await self.scroll_at(cell, origin):
                continue
            p.in_front()
            p.note("使用一张回城卷轴")
            await p.press_button(Action("rclick", "", "rclick Portal Scroll"), cell.at)
            break
        else:
            p.in_front()
            await p.press("i")
            raise Stopped("没看到回城传送门，也没在背包里认出回城卷轴。")
        p.in_front()
        await p.press("i")

    async def scroll_at(self, cell: scene.Thing, origin: str) -> bool:
        p = self.p
        p.in_front()
        control.move_pointer(*p.on_screen(cell.at))
        await asyncio.sleep(LABEL_DELAY)
        p.view = await p.look()
        if self.area != origin or letters(self.seen.right) != "inventory":
            raise Stopped("区域或背包变了，已停止回城。")
        return bool(self.seen.told and letters(self.seen.told[0]) == "portalscroll")
