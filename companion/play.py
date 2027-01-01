"""The closed loop for what no rule knows: small models look, the large one decides, the program acts and looks again.

One round goes like this:

1. The small models on this computer turn the window into a numbered list (scene.py), in a fraction of a second. 2. The
large model gets the list as text with what was done so far, and answers with a few actions on those numbers. It gets a
screenshot only if it asks for one, because it needs many times longer for that. 3. The program finds each thing again
where it is now, clicks it, and looks until the game stands still. A character that has to walk to a chest gets the time
for that. What has changed goes into the next round.

So the large model decides what is to be done, and never where something is or whether a click has worked.
"""

from __future__ import annotations

import asyncio
import io
import itertools
import json
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from companion import areas, control, icons, landmarks, looks, panels, places, scene
from companion.answer import Exchange, uses_pixels
from companion.control import Action
from companion.guide import PLAY_MAPS, PLAY_PROMPT
from companion.journal import readable
from companion.local import Asleep
from companion.ocr import Word, letters
from companion.panels import Point
from companion.pictures import WHOLE_SIDE, panel_unchanged, prepare
from companion.progress import Progress
from companion.scene import (
    BAG,
    DIRECTIONS,
    KINDS,
    LEFT,
    MAPS,
    MIDDLE,
    RIGHT,
    TABS,
    TAUGHT,
    Scene,
    Thing,
)
from companion.tabs import Tab
from PIL import Image

# What was decided and done, round by round, for finding out later what went wrong. The older half goes if it gets
# large.
ROUNDS = Path(__file__).resolve().parents[1] / "results/companion/rounds.jsonl"
LARGEST_FILE = 4_000_000

# The large model has thought for some time. What it chose is looked for again if the last look is older than this.
STALE = 0.7
# How long a click may show no effect until it is taken for one that has none, and how long the game has to stand still
# after a walk until nothing opens any more.
PATIENCE, ARRIVED = 1.2, 0.9
# What only moves the pointer or types shows its effect at once. A click needs the server's answer at times.
QUICK, SOON = 0.4, 0.2
# How long the companion waits for the game to stand still, and how long while the character walks or an area loads.
LONGEST_CHANGE, LONGEST_WALK = 3.0, 12.0
BETWEEN_LOOKS = 0.05
# How long it waits for words that are to come up on the screen. The English client writes none in another language,
# only the player does so in the names of the stash's tabs, and all of those come up at once.
LONGEST_WAIT, ALL_AT_ONCE = 6.0, 1.0
# Many clicks in the cells of one grid need no look after each of them.
BETWEEN_CLICKS = 0.05
# How long the description of an item takes to come up at most once the pointer has reached it, and how often to look.
DESCRIBED, LOOK_FOR_IT = 1.2, 0.15
MOST_ACTIONS, MOST_TARGETS = 6, 60
# So many rounds in a row without any effect, and the companion gives up. From the second one the model gets a picture.
MOST_MISSES = 3
# The same steps with the same result so many times, and nothing else is to be expected. Walking and waiting is
# different.
MOST_REPEATS = 3
# How long until a request that has failed is sent once more.
ONCE_MORE = 1.0
# What to try after an action that had no effect.
HINTS = {
    "type": "，可能还没点输入框",
    "scroll": "，可能到头了，或者鼠标没停在要滚的地方",
}
# One notch of the wheel, as `scroll_by` counts it.
NOTCH = 100
# The top of the window can be its title bar.
SAFE_TOP = 0.015
# Between a window on the left and one on the right the pointer hides nothing.
ASIDE = 0.56, 0.5
# From a name in the world to the thing below it, and how far one walk goes, in heights of the window.
BODY, STEP = 0.07, 0.3
# If somebody stands there, the character walks so many times as far, or so many degrees beside it. Where the window
# ends at the top, the ground is too far away for a click.
STEPS, LONG_STEPS, ASIDES = (1, 0.8, 1.2, 0.6), (1.6, 1.3, 1, 0.8), (0, 20, -20)
GROUND_FROM = 0.1
# The button goes down beside the character, so far away and in one of these directions, in degrees from where it is to
# go. Farther away somebody stands there more often. Then the pointer can go anywhere, and the character follows it:
# only what the button goes down on is meant. One step takes the button so many seconds.
PRESSED, TURNED = (0.1, 0.17, 0.24, 0.32), (0, 40, -40, 80, -80, 130, -130, 180)
LED = 0.2
# What has answered when the button went down on it is this large.
SOMEBODY = 0.3
# Around a name a click on the ground hits somebody: so far to both sides, above, and below it.
ASTRIDE, ABOVE, BELOW = 0.05, 0.02, 0.17
# The name of a player or a mercenary is not written in capitals. The rank or the guild follows, and only then somebody.
BELOW_NAME = 0.22
# A waypoint is a wide disc on the ground, and its name is over the middle of it.
DISC = 0.16, 0.06, 0.11
# Where a window on one side is compared with itself, for what cannot be read in it.
SIDES = {LEFT: 0.1, KINDS: 0.1, MAPS: 0.1, TABS: 0.1, RIGHT: 0.9, BAG: 0.9}
# So few cells are told with all that their descriptions say, and so much of each.
FEW_ITEMS, LONGEST_ITEM = 4, 300

# The player speaks of what only a picture shows.
SHOW = re.compile("截图|画面|长什么样|图标|颜色|screenshot|picture", re.IGNORECASE)
NUMBERS = re.compile(r"#\s*(\d+)(?:\s*(?:-|–|—|~|～|到|至)\s*#?\s*(\d+))?")
# "#41, 43 和 45" has a sign only before the first one.
MORE_NUMBERS = re.compile(r"(?<=\d)\s*[,，、和]\s*(?=\d)")
PLACE = re.compile(r"[(（]\s*-?\d+\s*[,，]\s*-?\d+\s*[)）]")
QUOTED = re.compile(r"[\"“「『]([^\"”」』]+)[\"”」』]")
AROUND_NAMES = " \t\"'“”「」『』:：,，()（）"
ENGLISH_WAYS = {"left": "左", "right": "右", "up": "上", "down": "下", "-": "", " ": ""}
# These cannot be taken back. The player has to do them.
RISKY = re.compile(
    r"destroy|delete|reclaim|log ?out|exit to|quit|abandon|disband|dismiss|kick|^/(?:leave|exit|reset)",
    re.IGNORECASE,
)
# These only if the player has asked for something like it.
ACCEPT = re.compile("^accept", re.IGNORECASE)
ACCEPTING = re.compile("接受|同意|确认|交易|组队|进队|accept|trade", re.IGNORECASE)
# What the player says who wants something to be written in the chat. A command that begins with / is none.
CHATTING = re.compile(
    "说|发|聊|告诉|回复|喊|私|密|chat|say|tell|whisper", re.IGNORECASE
)
ENTER = {"enter", "return"}
# Something in the world is not there any more, after a click on it.
GONE = "」不见了"
# What the player says who wants another tab of the stash.
TURNING = re.compile(r"页|标签|[换切翻]到|\btabs?\b", re.IGNORECASE)
# The player does not see the numbers of the list.
TOLD_NUMBER = re.compile(r"#\s*\d+\s*(?=\S)|\s*[(（]?#\s*\d+[)）]?")
# What goes into the inventory or out of it, and what is only a question.
MOVING = re.compile(
    "[存放搬塞扔丢拿取捡拾卖]|挑出|清空|收起|put|store|move|take|pick|sell|drop|dump",
    re.IGNORECASE,
)
# What the player says who wants to be in the own hideout. "去找商家" and "公会的藏身处" are something else.
HOMEWARD = re.compile(
    r"[回去到][到了我的自己一下趟]{0,4}(?:藏身处|家)|(?<!guild )\b(?:hideout|home)\b",
    re.IGNORECASE,
)
# So few signs say nothing without what was said before, and these words speak of that too.
SHORT = 3
REFERS = re.compile(
    "刚才|刚刚|继续|接着|再|还|也|那|它|他|她|这|上次|之前|前面|一样|同样|第.个|"
    r"\b(?:again|also|too|that|those|it|them|more|continue|before|last|same)\b",
    re.IGNORECASE,
)
# What the player says who wants no window to be open, which can be so already.
SHUTTING = re.compile("关|收起|close", re.IGNORECASE)
ASKING = re.compile(
    r"[吗么呢几哪谁?？]|多少|有没有|是不是|是什么|怎|为什么|看看|看一下|告诉|说说|what|how|where|which",
    re.IGNORECASE,
)


class View(NamedTuple):
    """One look at the game."""

    # What the desktop gives: the picture, where the pointer is in it, and where the window is on the screen.
    picture: object
    words: Sequence[Word]
    # The tabs of the stash, if it is open.
    column: Sequence[Tab]
    size: tuple[int, int]
    scene: Scene
    taken: float


class Aim(NamedTuple):
    """What an action is meant for: a thing of the list, words on the screen, or a point of the window."""

    name: str
    thing: Thing | None = None
    # A part of the thing's text, or what to look for without a thing.
    words: str = ""
    at: Point | None = None


class Stopped(Exception):
    """The request ends here. The text is for the player."""


class Player:
    """One request of the player, from the first look to the answer."""

    def __init__(
        self,
        companion,
        question: str,
        picture,
        process: int,
        note: Callable[[str], None],
    ) -> None:
        self.companion, self.desktop = companion, companion.desktop
        self.wish, self.process, self.note = question, process, note
        # The picture from the moment of the request, which says what "this" is.
        self.first = picture
        self.pixels = uses_pixels(companion.adviser.model)
        self.progress = Progress(question, picture.pointer)
        # One line for each round: what the model meant to do, what was done, and what came of it.
        self.history: list[str] = []
        self.held: list[str] = []
        self.misses = 0
        # How often each round came to the same.
        self.repeated: Counter[tuple[str, ...]] = Counter()
        # Whether anything has changed since the request, and whether the end was doubted already.
        self.changed = self.doubted = False
        # Whether the game's chat may be open, where strangers read what is typed.
        self.chatting = False
        # Where in the window the button went down for the last walk, and where somebody has answered that, for as long
        # as the character stays there.
        self.trod: Point = 0.5, 0.5
        self.answered: list[Point] = []
        self.view: View | None = None
        # What lies in the cells of the inventory, as far as it was read, and how those cells looked.
        self.items: dict[str, tuple[str, Image.Image]] = {}

    async def play(self, now: datetime) -> str:
        """Goes on until the model answers. Gives the answer."""
        try:
            control.letters_only()
            self.view = self.view or await self.look()
            this = control.THIS_ONE.search(self.wish)
            if this and not self.view.scene.told:
                self.view = await self.see(self.first)
            showing = bool(SHOW.search(self.wish)) or bool(this) and self.puzzling()
            for turn in range(1, self.companion.settings.companion_max_steps + 1):
                begin = time.perf_counter()
                await self.recognize()
                showing |= not self.view.scene.things or self.misses > 1
                seen = time.perf_counter()
                listed, asked, reply = await self.decide(turn, now, showing)
                decided = time.perf_counter()
                self.note(f"模型：{reply.strip()[:300]!r}")
                actions, plain = control.parse(reply)
                record, worked, shown, showing = [], None, showing, False
                if thought := control.thought(reply):
                    self.companion.show(thought)
                    if not self.progress.goal:
                        # Where the program knows the way, an old thought only leads a model back to it.
                        record.append(thought)
                said = self.answer(actions, plain, thought)
                if said is not None and turn > 1 and (doubt := self.doubt()):
                    self.doubted, said = True, None
                    record.append(
                        f"你说办完了，程序核对：{doubt}。没办到就接着做；办不到就告诉玩家为什么；"
                        "真的办到了就再写一次 done，只说结果，不要提这次核对"
                    )
                elif said is None and any(action.name == "look" for action in actions):
                    record.append("要看截图")
                    # Nothing new is to be seen in a second one.
                    worked, showing = False if shown else None, True
                elif said is None:
                    before, was_at = len(record), self.whereabouts()
                    refused = scene.refusals(self.view.words)
                    worked = await self.act(actions[:MOST_ACTIONS], listed, record)
                    if (now_at := self.whereabouts()) != was_at:
                        record.append(f"换了地方，现在在 {now_at}")
                    for why in scene.refusals(self.view.words) - refused:
                        record.append(f"游戏说：{why}")
                    if again := self.again(actions, record[before:]):
                        record.append(again)
                done = time.perf_counter()
                times = seen - begin, decided - seen, done - decided
                self.keep(turn, asked, reply, record, times)
                if said is not None:
                    return TOLD_NUMBER.sub("", said).strip() or said
                self.history.append(f"第 {turn} 轮：" + "；".join(record))
                if worked is not None:
                    self.misses = 0 if worked else self.misses + 1
                    self.changed |= worked
                if self.misses == MOST_MISSES:
                    raise Stopped("试了几次画面都没有变化，我先停下来。")
                if MOST_REPEATS in self.repeated.values():
                    raise Stopped("同样的几步做了几次，结果都一样，我先停下来。")
            return "这一轮操作先到这里。"
        except Stopped as stopped:
            self.note(f"停下来：{stopped}")
            return str(stopped)
        finally:
            # No key stays down, however the request ends.
            for key in self.held:
                try:
                    control.key_up(key)
                except Exception as error:
                    self.note(f"没能松开 {key}：{error}")

    def answer(self, actions: Sequence[Action], plain: str, thought: str) -> str | None:
        """What the model has to say to the player, if it is done."""
        if not actions:
            # Notes without an action are no answer, but better than nothing.
            return plain or thought or self.progress.result
        if all(action.name == "done" for action in actions):
            return actions[0].args or plain or self.progress.result
        return None

    def doubt(self) -> str:
        """What speaks against the end of the request, as far as the program can count it. A model tells at times of a
        success that there was none. It is asked only once, because it can be right."""
        if self.doubted or self.progress.goal:
            return ""
        tab, named = self.view.scene.tab, self.tabs_named()
        if named and tab and tab.text not in named and TURNING.search(self.wish):
            return f"仓库开着的是「{tab.text}」页，不是「{named[0]}」页"
        area = self.companion.journal.state.area_id
        if HOMEWARD.search(self.wish) and area and not area.startswith("Hideout"):
            return f"人还在 {self.whereabouts()}，不在藏身处"
        counted, now = self.progress.first, self.progress.last
        if self.moving() and counted is not None and counted == now:
            return "背包和开始时一样多，看不出搬过东西"
        shut = SHUTTING.search(self.wish) and not scene.covered(self.view.scene)
        if not (self.changed or shut or ASKING.search(self.wish)):
            return "到现在画面还没有因为你的动作变过"
        return ""

    def whereabouts(self) -> str:
        """The area that the character is in, as the log of the game says. The name comes a little later than the id."""
        state = self.companion.journal.state
        if state.area_name or not state.area_id:
            return state.area_name
        known = areas.known().get(state.area_id)
        return known.name if known else readable(state.area_id)

    def surroundings(self) -> str:
        """Where the exits of an area of the campaign lead to. The player calls it something else, and in Chinese."""
        area = self.companion.journal.state.area_id
        if not (beside := areas.beside(area)):
            return ""
        near, ahead = (
            "、".join(one.name for one in found)
            for found in (beside, areas.onward(area))
        )
        return f"从这里走得到的区域：{near}。" + (
            f"剧情往前是 {ahead}。" if ahead else ""
        )

    def earlier(self, now: datetime) -> list[Exchange]:
        """What was talked about just now, if this can be about it. Else a small model goes on with an old wish."""
        recent = self.companion.lately(now)
        asked = bool(recent) and recent[-1].answer.rstrip().endswith(("？", "?"))
        short = len(letters(self.wish)) <= SHORT
        return recent if asked or short or REFERS.search(self.wish) else []

    def tabs_named(self) -> list[str]:
        """The tabs of the stash that the player speaks of. One letter or digit can be in any wish."""
        tabs = [t.text for t in self.view.scene.things if t.part == TABS]
        wish = letters(self.wish)
        return [
            name for name in tabs if len(letters(name)) > 1 and letters(name) in wish
        ]

    def moving(self) -> bool:
        """Whether the player speaks of putting something somewhere. "Dump" can be the name of a tab."""
        wish = self.wish
        for name in self.tabs_named():
            wish = re.sub(re.escape(name), "", wish, flags=re.IGNORECASE)
        return MOVING.search(wish) is not None

    def again(self, actions: Sequence[Action], record: Sequence[str]) -> str:
        """Counts what was done and what came of it. Gives what the model is told if it has been the same before."""
        if not record or any(a.name in ("walk", "wait", "scroll") for a in actions):
            return ""
        if any(GONE in told for told in record):
            # There can be many drops with the same name.
            return ""
        # To take out one item after the other is no repetition either: each time there is one more.
        bag = self.view.scene.found.bag
        steps = *record, "" if bag is None else str(len(bag))
        self.repeated[steps] += 1
        if self.repeated[steps] < 2:
            return ""
        return "这几步和结果前面都有过，再来一遍也一样：换个办法，或者告诉玩家卡在哪里"

    # ---- Looking

    async def look(self) -> View:
        """Takes a picture of the window and reads it."""
        # The pointer would hide a part of what is to be read.
        picture = await self.capture(False)
        if self.companion.captions is not None:
            self.companion.captions.place(picture.frame)
        return await self.see(picture)

    async def capture(self, cursor: bool):
        try:
            return await asyncio.to_thread(self.desktop.capture, self.process, cursor)
        except Exception as error:
            self.note(f"截图出错：{error!r}")
            raise Stopped("找不到游戏窗口，已停止操作。") from error

    async def see(self, picture) -> View:
        taken = time.perf_counter()
        image = await asyncio.to_thread(_open, picture.jpeg)
        words, found = await asyncio.gather(
            asyncio.to_thread(scene.words_of, image),
            asyncio.to_thread(
                panels.read, picture.jpeg, picture.frame[3], picture.pointer
            ),
        )
        column = await asyncio.to_thread(scene.column_of, image, words)
        seen = scene.arrange(words, image.size, found, column=column)
        return View(picture, words, column, image.size, seen, taken)

    async def recognize(self) -> None:
        """Adds what is no text to the last look: what the player has taught, the nodes of the Atlas, and items."""
        view, progress = self.view, self.progress
        found, taught, nodes, inside = await self.companion.identify(
            view.picture, view.picture.frame[3], progress
        )
        known = view.scene.known()
        if nodes or progress.entered or view.scene.wide:
            known += [
                landmarks.named(landmarks.ACTIVATE, thing.at)
                for thing in view.scene.find("ACTIVATE")[:1]
            ]
        names = {match.landmark.name for match in known}
        matches = known + [m for m in taught if m.landmark.name not in names]
        news = progress.see(found, matches, nodes, inside)
        for change in filter(None, news.split("，")):
            if self.history and change not in self.history[-1]:
                self.history[-1] += f"；{change}"
        if progress.placed and progress.in_world:
            # The map was used up.
            self.companion.moved = None
        seen = scene.arrange(view.words, view.size, found, matches, view.column)
        lying = await asyncio.to_thread(self.lying, seen)
        self.view = view._replace(scene=scene.with_items(seen, lying))
        self.note(f"清单：{scene.summary(self.view.scene)}")

    def lying(self, seen: Scene) -> dict[str, str]:
        """What lies in the cells of the inventory: in those that still look as they did when they were read, and in
        those with an icon that was read before, whenever that was."""
        cells = [thing for thing in seen.things if thing.part == BAG]
        if not cells:
            return {}
        jpeg, spots = self.view.picture.jpeg, [thing.at for thing in cells]
        now = dict(zip((c.text for c in cells), looks.cells(jpeg, spots, seen.found)))
        known = {
            cell: name
            for cell, (name, look) in self.items.items()
            if cell in now and looks.same(look, now[cell])
        }
        fresh = {thing.at: thing.text for thing in cells if thing.text not in known}
        for icon, spots in icons.grouped(_open(jpeg), list(fresh), seen.found.bag_cell):
            found = self.companion.icons.find(icon)
            for cell in map(fresh.__getitem__, spots):
                known[cell] = found.name if found else ""
                self.items[cell] = known[cell], now[cell]
        return {cell: name for cell, name in known.items() if name}

    async def settle(
        self,
        before: View,
        patience: float | None = None,
        aim: Thing | None = None,
        part: str = "",
    ) -> list[str]:
        """Looks until the game has changed and stands still, or until it is clear that nothing happens. Gives what has
        changed since `before`.

        `aim` is what was clicked in the world: the character walks there first, and only then a window opens. `part` is
        where the click was, if that was in a window.
        """
        begin = time.perf_counter()
        patience = PATIENCE if patience is None else patience
        until = begin + max(LONGEST_CHANGE, patience)
        last, since = before, None
        while True:
            await asyncio.sleep(BETWEEN_LOOKS)
            view = await self.look()
            now = time.perf_counter()
            loading = before.scene.things and not (
                view.scene.things or view.scene.state
            )
            if scene.still(last.scene, view.scene) and not loading:
                since = since or last.taken
            else:
                since = None
            if loading or scene.walked(last.scene, view.scene):
                until = min(max(until, now + PATIENCE), begin + LONGEST_WALK)
            last = self.view = view
            if since is not None:
                rest = now - max(since, begin)
                changes = self.changes(before, view, part)
                opened = scene.opened(before.scene, view.scene)
                gone = aim and scene.again(aim, before.scene, view.scene) is None
                if opened or gone or changes and rest > (ARRIVED if aim else SOON):
                    return changes
                # What was seen right after the key says nothing yet, however long it has taken to read that.
                late = view.taken - begin > patience / 2
                if late and now - begin > patience and not changes:
                    return []
            if now > until:
                return self.changes(before, view, part)

    def changes(self, before: View, after: View, part: str = "") -> list[str]:
        """What has changed between two looks. In a window that also counts if it is nothing that can be read."""
        found = scene.news(before.scene, after.scene)
        if found or part not in SIDES or after.scene.told:
            return found
        pictures = before.picture, after.picture
        if before.picture.frame != after.picture.frame or panel_unchanged(
            *(picture.jpeg for picture in pictures),
            (SIDES[part], 0.4),
            [picture.pointer for picture in pictures],
        ):
            return []
        return ["窗口里的图变了"]

    # ---- Deciding

    async def decide(
        self, turn: int, now: datetime, showing: bool
    ) -> tuple[Scene, str, str]:
        """Asks the large model for the next actions. Gives the list it chose from, the question, and the reply."""
        companion, progress, seen = self.companion, self.progress, self.view.scene
        size = self.size
        step = progress.next_step(size, self.numbered)
        if progress.repeated == MOST_MISSES:
            raise Stopped(self.stuck())
        parts = []
        if turn == 1:
            parts.append(f"战绩：\n{companion.journal.situation(now)}")
            parts.append(self.surroundings())
        if self.history:
            done = "\n".join(self.history[-control.LONGEST_HISTORY :])
            parts.append(f"前面几轮已经做完的：\n{done}")
        parts.append(f"最新画面的清单：\n{scene.describe(seen, size)}")
        shot = ()
        if showing:
            picture = await self.capture(True)
            shot = await asyncio.to_thread(prepare, picture.jpeg, picture.pointer)
            parts.append(
                "附上了两张截图：整个窗口，和鼠标指针周围的放大画面。清单里没有的，按第一张图里的位置点。"
            )
        if turn == 1 and control.THIS_ONE.search(self.wish):
            parts.append(self.pointed())
        parts.append(step.strip())
        if turn == 1:
            parts.append(f"玩家说：{self.wish}")
        else:
            told = progress.goal or progress.taking or progress.first != progress.last
            counted = str(progress) if told or self.moving() else ""
            parts.append(control.next_round(self.wish, counted).strip())
        text = "\n\n".join(filter(None, parts))
        system = PLAY_PROMPT.format(
            most=MOST_ACTIONS, right=size[0] - 1, bottom=size[1] - 1
        )
        if progress.goal or progress.activating or progress.taking:
            system += PLAY_MAPS
        for again in (False, True):
            pieces = companion.adviser.ask(text, shot, self.earlier(now), system=system)
            try:
                return seen, text, "".join([piece async for piece in pieces])
            except Exception as error:
                # The way to a server far away breaks at times. Half of a task is worse than a second more.
                if again or isinstance(error, Asleep):
                    raise
                self.note(f"模型没有答上来，再问一次：{error!r}")
                await asyncio.sleep(ONCE_MORE)
        raise AssertionError("one of the two has returned or raised")

    @property
    def size(self) -> tuple[int, int]:
        """What the coordinates for the model run to: the picture that it gets, if it gives the pixels of that."""
        if not self.pixels:
            return control.GRID
        width, height = self.view.size
        smaller = min(1, WHOLE_SIDE / max(width, height))
        return round(width * smaller), round(height * smaller)

    def numbered(self, at: Point) -> str:
        """The number of what is at a place, for the steps that the program knows."""
        number = self.view.scene.number(at)
        return f"#{number}" if number else ""

    def puzzling(self) -> bool:
        """Whether nothing can be read of what the player points at."""
        seen = self.view.scene
        return not seen.told and seen.number(self.first.pointer) is None

    def pointed(self) -> str:
        """What "this one" means: what the pointer was on when the player spoke."""
        (x, y), number = self.first.pointer, self.view.scene.number(self.first.pointer)
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return ""
        there = f"({round(x * self.size[0])},{round(y * self.size[1])})"
        if number:
            there = f"#{number} {self.view.scene.things[number - 1].name}"
        return f"玩家说话时鼠标指着 {there}，玩家说“这个”“它”就是指那里的东西。"

    def stuck(self) -> str:
        """What the player is told if the program knows the next step, and it does not work."""
        progress = self.progress
        if progress.placed:
            # All is done, and the model only waits for the portals. Or the button does nothing.
            return progress.result
        if progress.unknown:
            thing = landmarks.KNOWN[progress.unknown][0]
            return f"画面里没找到{thing}，走到看得见它的地方再叫我。"
        return "同一步试了几次都没成，我先停下来。"

    # ---- Acting

    async def act(
        self, actions: Sequence[Action], listed: Scene, record: list[str]
    ) -> bool | None:
        """Does one action after the other, until one does not work. Gives whether anything has changed, or None if
        nothing was tried that should change something."""
        worked = None
        for place, action in enumerate(actions, 1):
            if action.name == "done":
                # The model has not seen yet what came of the other actions.
                continue
            self.in_front()
            if time.perf_counter() - self.view.taken > STALE:
                self.view = await self.look()
                await self.uncover(listed)
            try:
                told, changes = await self.do(action, listed)
            except (ValueError, OSError) as error:
                self.note(f"动作没做成：{action.line}：{error}")
                record.append(f"没做 {control.brief(action)}：{error}")
                return worked or False
            self.note(f"动作：{action.line} → {told}")
            record.append(told)
            if changes is None:
                continue
            worked = worked or bool(changes)
            shown = self.view.scene
            if (
                action.name == "click"
                and [coming.name for coming in actions[place : place + 1]] == ["type"]
                and (shown.left or shown.wide or shown.right)
            ):
                # A field for text hardly looks different after a click.
                continue
            if not changes and action.name in (*control.CLICKS, "key", "drag"):
                # What comes next counts on this one.
                break
        return worked

    def in_front(self) -> None:
        current, front = self.desktop.front_app()
        if current != self.process:
            self.note(f"前台已切换：{front!r}（{current}），游戏是 {self.process}")
            raise Stopped("游戏不在前台或窗口已关闭，已停止操作。")

    async def to_front(self) -> None:
        """Brings the game to the front, where it gets the keyboard, and checks that it is there. What is typed or
        clicked before that goes to whatever window is in front instead. Only the module for Windows knows how to
        bring it back; elsewhere the game has to be in front already, as `in_front` insists."""
        bring = getattr(self.desktop, "bring_to_front", None)
        if bring is not None and self.desktop.front_app()[0] != self.process:
            self.note("把游戏窗口带到前台")
            await asyncio.to_thread(bring, self.process)
        self.in_front()

    async def uncover(self, listed: Scene) -> None:
        """Takes the pointer away if it hides cells that were in the list."""
        cells = {BAG, MAPS} & {thing.part for thing in listed.things}
        if not cells <= {thing.part for thing in self.view.scene.things}:
            await self.park()

    async def park(self) -> None:
        """Puts the pointer where it brings up no description."""
        control.move_pointer(*self.on_screen(ASIDE))
        await asyncio.sleep(LOOK_FOR_IT)
        self.view = await self.look()

    async def do(self, action: Action, listed: Scene) -> tuple[str, list[str] | None]:
        """Does an action, and looks at what came of it.

        Gives both in words, by the names of the things, because their numbers change. There is no list of changes if
        the action is not meant to change anything.
        """
        name, args, before = action.name, action.args, self.view
        if name == "click" and (place := self.out_of_sight(action, listed)):
            # The program knows the way there, and the model has only missed the word for it.
            name, args = "goto", place
        verb = "+".join((*action.modifiers, name))
        if name == "read":
            return await self.read(self.aims(args, listed)), None
        if name == "wait":
            return await self.wait(args), None
        if name in ("hold", "release"):
            (self.hold if name == "hold" else self.release)(args.strip().lower())
            await asyncio.sleep(QUICK)
            self.view = await self.look()
            return f"{verb} {args}", None
        if name in control.CLICKS:
            told, changes = await self.click(action, listed)
        elif name == "move":
            told, at = await self.find(self.aims(args, listed)[0], listed)
            control.move_pointer(*self.on_screen(at))
            changes = await self.settle(before, QUICK)
        elif name == "drag":
            told, changes = await self.drag(args, listed)
        elif name == "scroll":
            told, changes = await self.scroll(args, listed)
        elif name == "walk":
            told = await self.walk(args)
            changes = await self.settle(before)
        elif name == "goto":
            told = await self.go(args)
            changes = scene.news(before.scene, self.view.scene) or ["已经到了"]
        elif name == "key":
            told, changes = args, await self.press(args)
        elif name == "type":
            told, changes = args[: control.LONGEST_REMINDER], await self.write(args)
        else:
            raise ValueError(f"不认识的动作：{name}")
        if changes is None:
            return f"{verb} {told}", None
        nothing = f"没看出变化{HINTS.get(name, '')}"
        return f"{verb} {told}（{'；'.join(changes) or nothing}）", changes

    async def click(self, action: Action, listed: Scene) -> tuple[str, list[str]]:
        """Clicks one thing, or several one after the other. Gives their names, and what has changed."""
        aims, names, changes = self.aims(action.args, listed), [], []
        for count, aim in enumerate(aims, 1):
            name, at = await self.find(aim, listed)
            if RISKY.search(name) or (
                ACCEPT.search(name) and not ACCEPTING.search(self.wish)
            ):
                raise ValueError(f"「{name}」点了可能收不回来，要请玩家自己点")
            before, number = self.view, self.view.scene.number(at)
            thing = before.scene.things[number - 1] if number else aim.thing
            names.append(name)
            await self.press_button(action, at)
            self.took(action, aim.thing.at if aim.thing else at)
            if thing and thing.part in (BAG, MAPS):
                if count < len(aims):
                    # Nothing else moves when an item leaves its cell.
                    await asyncio.sleep(BETWEEN_CLICKS)
                    self.in_front()
                    continue
                # The description of what comes next into the cell would hide others.
                control.move_pointer(*self.on_screen(ASIDE))
            elif thing and thing.part == TABS:
                # What the game says about a tab would hide the names of others.
                control.move_pointer(*self.on_screen(ASIDE))
            in_world = thing and thing.in_world and not before.scene.wide
            world = thing if in_world else None
            changes = await self.settle(before, aim=world, part=self.side(at))
            covered = scene.covered(before.scene) or scene.covered(self.view.scene)
            now = world and scene.again(world, before.scene, self.view.scene)
            if world and not covered and now is None:
                # That is how it looks when something was picked up.
                changes.append(f"「{world.text}{GONE}")
            elif world and not covered:
                # Not every name can be clicked. The thing itself is below it.
                below = now.at[0], now.at[1] + BODY
                if self.view.scene.number(below) is None:
                    self.in_front()
                    await self.press_button(action, below)
                    changes = await self.settle(before, aim=world)
        several = f" 等 {len(names)} 个" if len(names) > 4 else ""
        return "、".join(names[:4]) + several, changes

    def side(self, at: Point) -> str:
        """The part of the window on one side that a point is in, if there is one."""
        seen, wide = self.view.scene, self.view.size[0] / self.view.size[1]
        number = seen.number(at)
        tab = number and seen.things[number - 1].part == TABS
        if seen.left and (tab or at[0] * wide < scene.TABS_TO):
            return LEFT
        beside = seen.right and (1 - at[0]) * wide < scene.PANEL_WIDTH
        return RIGHT if beside or at[0] > seen.found.edge else ""

    async def press_button(self, action: Action, at: Point) -> None:
        await control.click_at(
            *self.on_screen(at),
            right=action.name == "rclick",
            double=action.name == "double",
            modifiers=action.modifiers,
            flags=control.flags_of(self.held),
        )

    def took(self, action: Action, at: Point) -> None:
        """Takes note of a click, for the way of a map from the stash into the map device."""
        progress = self.progress
        if progress.in_atlas and progress.found.item(at):
            look = looks.item(self.view.picture.jpeg, at, progress.found)
            self.companion.moved = look, progress.node
        progress.clicked(at, control.moves_items((*action.modifiers, *self.held)))

    async def read(self, aims: Sequence[Aim]) -> str:
        """Puts the pointer on one cell after the other, and reads what the game says about it. If many are asked for,
        those that the list has a name for are left out."""
        told, before, last = [], self.view, self.view.scene.told
        for aim in aims:
            thing = aim.thing
            if thing is None or thing.part not in (BAG, MAPS):
                raise ValueError("read 只能用在格子上，例如 read #41-#46")
            if thing.item and len(aims) > FEW_ITEMS:
                told.append(f"{thing.text} 是 {thing.item}{scene.meaning(thing.item)}")
                continue
            self.in_front()
            last = lines = await self.told_about(thing.at, last)
            name = scene.item_name(lines)
            if name and thing.part == BAG:
                await asyncio.to_thread(self.remember, before, thing, name)
            said = f"{name}{scene.meaning(name)}"
            if said == name and len(aims) <= FEW_ITEMS:
                # The rules do not know it, so the model gets all that can be read.
                said = " / ".join(lines)[:LONGEST_ITEM]
            told.append(f"{thing.text} 是 {said or '没读出来'}")
        await self.park()
        return "read 读到：" + "，".join(told)

    async def told_about(self, at: Point, last: Sequence[str] = ()) -> tuple[str, ...]:
        """Puts the pointer on a cell, and gives what the game says about the item in it. `last` is what it has said
        before, which can still stand there."""
        (x, y), begin = self.on_screen(at), time.perf_counter()
        for tries in itertools.count():
            # The game can miss a single jump of the pointer.
            control.move_pointer(x + tries % 2, y)
            await asyncio.sleep(LOOK_FOR_IT)
            self.view = await self.look()
            lines = self.view.scene.told
            if not lines:
                # What it said before is gone, so the next item can be told the same.
                last = ()
            if lines != last or tries and time.perf_counter() - begin > DESCRIBED:
                break
        return lines

    def remember(self, before: View, cell: Thing, name: str) -> None:
        """Keeps what lies in a cell of the inventory, and what everything with this icon is, beyond this one
        request."""
        jpeg, found = before.picture.jpeg, before.scene.found
        self.items[cell.text] = name, looks.item(jpeg, cell.at, found)
        if known := scene.by_icon(name):
            for kind in icons.grouped(_open(jpeg), [cell.at], found.bag_cell):
                self.companion.icons.learn(kind.icon, known)
            # Other cells can hold the same.
            self.items = {cell: one for cell, one in self.items.items() if one[0]}

    async def drag(self, args: str, listed: Scene) -> tuple[str, list[str]]:
        # "#3 到 #8" is no range here.
        before, aims = self.view, self.aims(re.sub("[到至→]|-+>", " ", args), listed)
        if len(aims) != 2:
            raise ValueError("拖动要写从哪里到哪里，例如 drag #3 #8")
        (first, start), (second, end) = [await self.find(aim, listed) for aim in aims]
        await control.drag_to(*self.on_screen(start), *self.on_screen(end))
        return f"{first} 到 {second}", await self.settle(before, part=self.side(end))

    async def scroll(self, args: str, listed: Scene) -> tuple[str, list[str]]:
        before, where, at = self.view, "", self.view.picture.pointer
        amount = control.NUMBER.search(QUOTED.sub("", NUMBERS.sub("", args)))
        notches = round(float(amount[0])) if amount else 3
        if target := NUMBERS.search(args) or QUOTED.search(args):
            where, at = await self.find(self.aims(target[0], listed)[0], listed)
            control.move_pointer(*self.on_screen(at))
            await asyncio.sleep(control.HOVER_S)
        control.scroll_by(notches * NOTCH)
        changes = await self.settle(before, QUICK, part=self.side(at))
        return f"{notches} {where}".strip(), changes

    async def walk(
        self, args: str, *, avoid_targets: bool = False, long: bool = False
    ) -> str:
        """Leads the character over the ground in one of eight directions, and to nothing that has a name.

        If something stands there, a place beside it or at another distance will do. With `avoid_targets` it does not
        walk if there is none. A `long` step goes as far as the window shows ground.
        """
        # A small model writes "walk right", also after it was told the Chinese words.
        said = args.lower()
        for english, chinese in ENGLISH_WAYS.items():
            said = said.replace(english, chinese)
        way = max(
            (way for way in DIRECTIONS if way in said or way[::-1] in said),
            key=len,
            default="",
        )
        if not way:
            raise ValueError("方向只能是上、下、左、右、左上、右上、左下、右下")
        if scene.covered(self.view.scene):
            raise ValueError("窗口开着，点到的是窗口。先 key space 关掉")

        def free(at: Point) -> bool:
            return GROUND_FROM < at[1] < scene.BAR_TOP and not self.taken(at)

        width, height = self.view.size
        spots, angle = [], DIRECTIONS.index(way) * math.pi / 4
        for share in LONG_STEPS if long else STEPS:
            for aside in ASIDES:
                turned = angle + math.radians(aside)
                across, down = (f(turned) * STEP * share for f in (math.cos, math.sin))
                spots.append((0.5 + across * height / width, 0.5 + down))
        at = next(filter(free, spots), None if avoid_targets else spots[0])
        if at is None:
            raise ValueError("这个方向没有能安全点击的空地")

        def alone(at: Point) -> bool:
            return free(at) and all(
                math.hypot((at[0] - x) * width / height, at[1] - y) > SOMEBODY
                for x, y in self.answered
            )

        self.trod = self.beside(angle, alone)
        begin, end = self.on_screen(self.trod), self.on_screen(at)
        await control.hold_button(*begin)
        try:
            await asyncio.sleep(control.HOLD_S)
            control.lead_to(*end)
            await asyncio.sleep(LED)
        finally:
            control.let_go(*end)
        return way

    def beside(self, angle: float, free: Callable[[Point], bool]) -> Point:
        """Where the button goes down for a walk in this direction."""
        wide, spots = self.view.size[0] / self.view.size[1], []
        for far, turn in itertools.product(PRESSED, TURNED):
            turned = angle + math.radians(turn)
            way = far * math.cos(turned), far * math.sin(turned)
            spots.append(places.window(way, wide))
        return next(filter(free, spots), spots[0])

    def out_of_sight(self, action: Action, listed: Scene) -> str:
        """The stash or Faustus, if the model wants to click on one of them and it is not in the list."""
        from companion.navigation import NAMES, SPOKEN, find
        from companion.wander import Wanderer

        goal = NAMES.get(letters(NUMBERS.sub("", action.args)), "")
        if goal not in (landmarks.STASH, landmarks.FAUSTUS) or action.modifiers:
            return ""
        if find(goal, listed) or find(goal, self.view.scene):
            return ""
        if not Wanderer(self).at_home:
            # The way can cost a portal, so the model has to say it.
            raise ValueError(
                f"清单里没有{SPOKEN[goal]}。要走过去就写 goto {SPOKEN[goal]}"
            )
        return SPOKEN[goal]

    async def go(self, place: str) -> str:
        """Goes to one of the places that the program finds by itself. Gives its name."""
        # The wanderer is built on this module.
        from companion.wander import Wanderer

        return await Wanderer(self).go(place)

    def taken(self, at: Point) -> bool:
        """Whether something with a name stands at a place in the world."""
        wide = self.view.size[0] / self.view.size[1]

        def hit(thing: Thing) -> bool:
            below = BELOW if thing.in_world else BELOW_NAME
            astride, above = ASTRIDE, ABOVE
            if thing.in_world and letters(thing.text) == "waypoint":
                astride, above, below = DISC
            aside, down = abs(thing.at[0] - at[0]) * wide, at[1] - thing.at[1]
            return aside < astride and -above < down < below

        return any(
            thing.covers(at) or thing.part in (MIDDLE, TAUGHT) and hit(thing)
            for thing in self.view.scene.things
        )

    async def press(self, key: str) -> list[str] | None:
        before, name = self.view, key.strip().lower()
        await control.press_key(key)
        self.progress.pressed(key)
        if name in ENTER:
            self.chatting = not self.chatting
            # An area that is entered with a command has to load. The chat itself is left out of the list.
            patience = QUICK if self.chatting else PATIENCE
            return await self.settle(before, patience) or None
        return await self.settle(before)

    async def write(self, text: str) -> list[str]:
        before = self.view
        if RISKY.search(text) and text.startswith("/"):
            raise ValueError("这个命令收不回来，要请玩家自己输入")
        if (
            self.chatting
            and not text.startswith("/")
            and not CHATTING.search(self.wish)
        ):
            raise ValueError("聊天框开着，玩家没有让你给别人发消息")
        control.letters_only()
        control.type_text(text)
        changes = await self.settle(before, QUICK)
        # What is typed into the chat is left out of the list.
        return changes or ["字打进去了"] if self.chatting else changes

    def hold(self, key: str) -> None:
        control.key_down(key)
        self.held.append(key)

    def release(self, key: str) -> None:
        control.key_up(key)
        if key in self.held:
            self.held.remove(key)

    async def wait(self, args: str) -> str:
        """Waits for some seconds, or until some words can be read."""
        if quoted := QUOTED.search(args):
            words = quoted[1]
            found = await self.appear(words) or self.view.scene.titled(words)
            return f"wait「{words}」：" + ("出现了" if found else "等不到")
        number = control.NUMBER.search(args)
        seconds = min(max(float(number[0]) if number else 0.5, 0), LONGEST_WAIT)
        await asyncio.sleep(seconds)
        self.view = await self.look()
        return f"wait {seconds:g}"

    async def appear(self, words: str) -> list[Thing]:
        """What some words are written on, as soon as they can be read. Empty if they do not come up, or if they are
        only the title of a window."""
        english = re.search("[A-Za-z]", words)
        until = time.perf_counter() + (LONGEST_WAIT if english else ALL_AT_ONCE)
        while not (found := self.view.scene.find(words)):
            before, now = self.view, time.perf_counter()
            if now > until or before.scene.titled(words):
                break
            await asyncio.sleep(BETWEEN_LOOKS)
            self.view = await self.look()
            if scene.walked(before.scene, self.view.scene):
                until = max(until, now + LONGEST_WAIT / 2)
        return found

    def on_screen(self, at: Point) -> Point:
        """A place in the window, on the screen."""
        if at[1] < SAFE_TOP or not (0 <= at[0] <= 1 and at[1] <= 1):
            raise ValueError("这个位置在窗口的边上，不能点")
        left, top, width, height = self.view.picture.frame
        return left + at[0] * width, top + at[1] * height

    # ---- What an action is meant for

    def aims(self, args: str, listed: Scene) -> list[Aim]:
        """The things that the model has chosen, by their numbers, their names, or their places."""
        args = args.strip()
        places = [float(number) for number in control.NUMBER.findall(args)]
        if "#" in args:
            args = MORE_NUMBERS.sub(" #", PLACE.sub("", args))
        elif re.match(r"\d", args) and len(places) == 1:
            # The sign before the number was forgotten.
            args = f"#{args}"
        if spans := NUMBERS.findall(args):
            numbers = [
                number
                for first, last in spans
                for number in range(int(first), int(last or first) + 1)
            ]
            if not 0 < len(numbers) <= MOST_TARGETS:
                raise ValueError(f"编号要从小到大写，一次最多 {MOST_TARGETS} 个")
            for number in numbers:
                if not 1 <= number <= len(listed.things):
                    last = len(listed.things)
                    raise ValueError(f"清单里没有 #{number}，最后一个是 #{last}")
            things = [listed.things[number - 1] for number in numbers]
            if len(things) > 1:
                return [Aim(thing.name, thing) for thing in things]
            rest = NUMBERS.sub("", args).strip(AROUND_NAMES)
            thing = self.meant(things[0], numbers[0], rest, listed)
            return [Aim(thing.name, thing, rest)]
        if words := QUOTED.findall(args):
            return [Aim(text, None, text) for text in words]
        if len(places) >= 2 and re.match(r"[(（\d]", args):
            points = zip(places[::2], places[1::2])
            return [self.place(x, y) for x, y in points][:2]
        if letters(args):
            # The number was left out.
            return [Aim(args, None, args)]
        raise ValueError("没有写要点什么")

    def place(self, x: float, y: float) -> Aim:
        width, height = self.size
        if not (0 <= x <= width and 0 <= y <= height):
            raise ValueError(f"坐标超出范围：{x:g} {y:g}")
        if y * 1000 < control.SAFE_TOP * height:
            raise ValueError(f"窗口顶部不能按坐标点：{x:g} {y:g}")
        return Aim(f"{x:g} {y:g}", at=(x / width, y / height))

    def meant(self, thing: Thing, number: int, name: str, listed: Scene) -> Thing:
        """The thing with a number. If the name behind the number is that of another one, the model has miscounted."""
        here, there = letters(thing.text), letters(name)
        if thing.part == TABS and here != there:
            # Their names can be as short as one digit, and in any language.
            tabs = [
                t for t in listed.things if t.part == TABS and letters(t.text) == there
            ]
            if len(tabs) == 1:
                return tabs[0]
        both = all(re.search("[A-Za-z]{3}", text) for text in (thing.text, name))
        if not both or thing.part in (BAG, MAPS, KINDS):
            return thing
        if here in there or there in here or scene.alike(here, there) >= scene.UNLIKE:
            return thing
        others = listed.find(name)
        if len(others) == 1:
            return others[0]
        raise ValueError(f"#{number} 是「{thing.text}」，不是「{name}」")

    async def find(self, aim: Aim, listed: Scene) -> tuple[str, Point]:
        """The name of something, and where it is now. It can have moved since the model has seen the list, and words
        can still have to come up."""
        if aim.at is not None:
            return aim.name, aim.at
        if aim.thing is not None:
            now = scene.again(aim.thing, listed, self.view.scene)
            if now is None:
                raise ValueError(f"「{aim.name}」已经不在画面上了")
            return aim.name, now.within(aim.words)
        found = await self.appear(aim.words)
        if not found:
            raise ValueError(f"画面上没有「{aim.words}」")
        if len({letters(thing.text) for thing in found}) > 1:
            names = "、".join(thing.text for thing in found[:5])
            raise ValueError(f"有好几个「{aim.words}」：{names}。要按编号选")
        # Of several tabs with one name the first is meant, and else the one that is closest to the character.
        nearest = min(found, key=lambda thing: math.dist(thing.at, (0.5, 0.5)))
        thing = next((thing for thing in found if thing.part == TABS), nearest)
        return thing.name, thing.within(aim.words)

    # ---- Remembering

    def keep(
        self,
        turn: int,
        asked: str,
        reply: str,
        record: Sequence[str],
        times: Sequence[float],
    ) -> None:
        """Writes a round down. The log only tells how long it took."""
        looking, thinking, doing = times
        self.note(
            f"第 {turn} 轮：看 {looking:.1f} 秒，想 {thinking:.1f} 秒，做 {doing:.1f} 秒"
        )
        line = {
            "at": f"{datetime.now():%Y-%m-%d %H:%M:%S}",
            "wish": self.wish,
            "turn": turn,
            "asked": asked,
            "reply": reply,
            "done": list(record),
            "seconds": [round(seconds, 2) for seconds in times],
        }
        try:
            ROUNDS.parent.mkdir(parents=True, exist_ok=True)
            if ROUNDS.exists() and ROUNDS.stat().st_size > LARGEST_FILE:
                lines = ROUNDS.read_text(encoding="utf-8").splitlines(keepends=True)
                ROUNDS.write_text("".join(lines[len(lines) // 2 :]), encoding="utf-8")
            with ROUNDS.open("a", encoding="utf-8") as file:
                file.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError as error:
            self.note(f"没能记下这一轮：{error}")


def _open(jpeg: bytes) -> Image.Image:
    return Image.open(io.BytesIO(jpeg)).convert("RGB")
