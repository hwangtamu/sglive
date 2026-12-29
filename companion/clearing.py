"""Clears a map with a character that helps somebody else to fight.

The mercenary does the damage. The character keeps the link to them, stays close to the monsters, and hits one now and
then, because its skill has an aura that only a hit brings up. Everything else is the walk through an area where nobody
has been (wander.py), until there is no place left to go to.

All that has to be known in time is read from the bars over the heads (bars.py) and from the signs of the effects in the
corner, several times a second and without a model: a large one takes ten seconds to answer. The character would be dead
by then.
"""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Coroutine
from typing import NamedTuple

from companion import bars, control, loot, places
from companion.bars import Bar
from companion.chart import UNIT, Goal, Place, Ways
from companion.journal import MAP
from companion.play import Stopped
from companion.trade import Hands, Trouble
from companion.wander import (
    HIGHEST,
    LONGEST,
    LOWEST,
    TICK,
    Explored,
    Walk,
    Wanderer,
    clock,
)
from PIL import Image


class Skills(NamedTuple):
    """The keys of the skills. The one that hits is on the right button."""

    link: str = "w"
    dash: str = "q"


# The slots of the skills on keys: so far from the right edge of the window and from its top is the middle of each, in
# heights of the window. The sign of an effect has the picture of its skill, in this size. It is in this part of the
# window, and so well it fits at least. Other signs come to 0.8 at most.
SLOTS = {"q": 0.447, "w": 0.395, "e": 0.343, "r": 0.291, "t": 0.241}
SLOT_DOWN, SLOT_HALF = 0.9675, 0.017
SIGN_SIZES, SIGNS_WIDE, SIGNS_HIGH, SAME_SIGN = (0.83, 0.85, 0.87), 0.98, 0.2, 0.9
# How often it is looked for, and for how many looks it has to be gone.
SIGN_EVERY, UNLINKED = 0.5, 2
# How long it takes until the sign is there, how long until the next try, after how many tries it is given up, and after
# how long without anybody to link to. So long the character waits for the mercenary at the beginning.
LINKS, LINK_AGAIN, MOST_LINKS, ALONE, ARRIVES = 1.2, 1.0, 8, 8.0, 3.0

# All of these are in heights of the window. The bar of the character is here. So close a monster is hit, so far away
# somebody can be linked to, and so high the bar is above the ground.
OWN_BAR, REACH, LINK_REACH, ABOVE = 0.33, 0.5, 0.65, 0.17
# How much longer something is up or down than it looks.
SLANT = 1.2
# So long a fight goes on after the last bar was seen, and a fight in which nothing changes is given up after this. The
# monster is then behind a wall, or it cannot be hurt. It is left alone for so long, and all within this distance.
QUIET, STUBBORN, LEFT_ALONE, BESIDE = 0.4, 6.0, 30.0, 0.4
# So long the character goes to where a monster was seen that is too far away to be hit, and so long it does nothing but
# that. After that it leaves such monsters alone for so long.
CHASED, CHASES, NO_CHASES = 4.0, 12.0, 15.0

# With less of its life or shield than this the character gets away from the monsters, along the way that it came, so
# far and for so long. With this much it goes on. After so many retreats in so many seconds the player has to do it.
WEAK, STRONG, BACK, RETREATS = 0.5, 0.8, 1.8, 8.0
MOST_RETREATS, LATELY = 3, 60.0
# How often the character jumps ahead, and how far ahead there has to be free ground. Nobody else jumps with it, so
# somebody has to be this close.
DASHES, FREE_AHEAD, COMPANY = 3.5, 0.29, 0.6
# How often it is looked for things on the ground, how far away they may be, and how often the same thing is tried.
LOOTS, LOOT_REACH, MOST_TRIES = 2.5, 0.8, 2

LEFT_OVER = re.compile(r"(more than )?(\d+) monsters? remain", re.IGNORECASE)
NOBODY = "没看到佣兵，W 没有人可以链接，我先停下来。"
NOT_LINKED = "按了几次 W 都没链接上佣兵，看看魔力够不够、佣兵在不在，处理好再叫我。"
IN_TROUBLE = "护盾掉得太厉害，退开了也没回上来，我先停手，你来处理。"
TOO_HARD = "一会儿工夫退了好几次，这张图我打不动，你来接手。"
SET_OUT = "好，我来清图：W 链接佣兵，右键 Smite，路上捡通货和暗金。先别动鼠标，轻按一下键我就停。"
NOT_HERE = "先进到地图里再说“清图”，我只在异界地图里打。"


async def clear(guide: Wanderer) -> str:
    """Clears the map that the character is in. Gives what the player is told then."""
    p = guide.p
    if not MAP.match(guide.area):
        return NOT_HERE
    control.letters_only()
    p.in_front()
    p.view = await p.look()
    await guide.clear()
    p.companion.begin_trade(SET_OUT)
    begin, work = clock(), Clearing(guide)
    try:
        await work.go()
    except Explored:
        pass
    p.changed = True
    minutes = max(1, round((clock() - begin) / 60))
    left = await work.remaining()
    return f"能走到的地方都走过了，用了大约 {minutes} 分钟。{left}"


class Clearing(Walk):
    """The way through a map, with everybody on it who has to be fought."""

    longest = 2 * LONGEST

    def __init__(self, guide: Wanderer, skills: Skills = Skills()) -> None:
        # No sign on the small map ends this walk.
        super().__init__(guide, ())
        self.skills = skills
        # When there is nowhere left to go to, the map is done. Nobody has to look for an exit everywhere once more.
        self.again = True
        self.hands = Hands(self.p.desktop, self.p.process)
        # What the bars have shown at last, and whether the right button is held.
        self.seen = bars.Seen([], [], None)
        self.striking = False
        # When a monster was in reach at last, and when something has changed in the fight, with what it was like.
        self.last_prey = self.last_change = 0.0
        self.state: tuple[int, float, Place] = 0, 0.0, (0.0, 0.0)
        # The places of monsters that are left alone, and since when.
        self.ignored: list[tuple[float, Place]] = []
        # Where a monster was seen that is too far away, and since when the character goes after such ones.
        self.far_prey: tuple[float, Place] | None = None
        self.chasing: float | None = None
        self.no_chase = 0.0
        # The picture of the skill that links, how many looks in a row have not found its sign, and when it was looked
        # for. Then when the next try may be, how many there were, and since when nobody is there.
        self.sign = None
        self.unlinked, self.sign_at = 0, 0.0
        self.linked = False
        self.link_at, self.tries = 0.0, 0
        self.alone: float | None = None
        self.began = clock()
        # The largest share of its life or shield that the character had, how many looks in a row have shown too little,
        # and when it got away.
        self.best = bars.Own(0.0, 0.0)
        self.low = 0
        self.fled: list[float] = []
        self.dashed = 0.0
        # The search for things on the ground, when it began, and how often each of them was tried.
        self.search: asyncio.Task[list[loot.Drop]] | None = None
        self.searched = 0.0
        self.tried: dict[str, int] = {}

    # ---- What there is to do

    async def busy(self) -> bool:
        if not await self.glance():
            return False
        if self.low > 1:
            await self.flee()
            return True
        prey = self.prey()
        if self.unlinked >= UNLINKED and await self.link():
            return True
        if prey:
            await self.strike(prey)
            return True
        if self.striking:
            if clock() - self.last_prey > QUIET:
                self.halt()
                # What they have dropped lies there now.
                self.searched = 0.0
            return True
        return await self.collect()

    @property
    def holding(self) -> bool:
        return self.down or self.striking

    def halt(self) -> None:
        if self.striking:
            self.striking = False
            control.let_go(*self.spot, right=True)
        super().halt()

    # ---- Looking

    async def glance(self) -> bool:
        """Reads the bars, and now and then the signs of the effects. False if the window cannot be seen."""
        p = self.p
        try:
            image = (await asyncio.to_thread(p.desktop.view, p.process)).image
        except Exception as error:
            p.note(f"截图出错：{error!r}")
            return False
        self.seen = await asyncio.to_thread(bars.read, image)
        self.feel(self.seen.own)
        self.note_far()
        if clock() - self.sign_at > SIGN_EVERY:
            self.sign_at = clock()
            self.linked = await asyncio.to_thread(self.signed, image)
            self.unlinked = 0 if self.linked else self.unlinked + 1
            if self.linked:
                self.tries, self.alone = 0, None
        return True

    def feel(self, own: bars.Own | None) -> None:
        """Takes in how the character does."""
        if own is None:
            return
        self.best = bars.Own(*map(max, self.best, own))
        self.low = self.low + 1 if self.health(own) < WEAK else 0

    def health(self, own: bars.Own) -> float:
        """What is left of the life or of the shield, whichever has lost more, compared with the most there was."""
        shares = [own.life / (self.best.life or 1)]
        if self.best.shield > 0.3:
            shares.append(own.shield / self.best.shield)
        return min(shares)

    def signed(self, image: Image.Image) -> bool:
        """Whether the sign of the link is among those of the effects."""
        import cv2
        import numpy as np

        pixels = np.asarray(image.convert("RGB"))
        height, wide = pixels.shape[:2]
        x, y = wide - SLOTS[self.skills.link] * height, SLOT_DOWN * height
        half = SLOT_HALF * height
        # The letter of the key is in the lower left corner of the slot.
        rows = slice(round(y - half), round(y + half / 2))
        slot = pixels[rows, round(x - half / 2) : round(x + half)]
        signs = pixels[: round(SIGNS_HIGH * height), : round(SIGNS_WIDE * height)]
        for size in SIGN_SIZES:
            part = cv2.resize(
                slot, None, fx=size, fy=size, interpolation=cv2.INTER_AREA
            )
            if part.std() < 1:
                return False
            found = cv2.matchTemplate(signs, part, cv2.TM_CCOEFF_NORMED)
            if found.max() > SAME_SIGN:
                return True
        return False

    def away(self, bar: Bar) -> float:
        """How far somebody is from the character, in heights of the window."""
        wide = self.p.view.size[0] / self.p.view.size[1]
        across, down = (bar.at[0] - 0.5) * wide, (bar.at[1] - OWN_BAR) * SLANT
        return math.hypot(across, down)

    def stands_at(self, bar: Bar) -> Place:
        """The place of somebody on the chart."""
        wide = self.p.view.size[0] / self.p.view.size[1]
        across, down = places.ground(bar.at, wide, ABOVE)
        return self.chart.at[0] + across * UNIT, self.chart.at[1] + down * UNIT

    def wanted(self) -> list[Bar]:
        """The monsters that are not left alone, the nearest first."""
        self.ignored = [one for one in self.ignored if clock() - one[0] < LEFT_ALONE]
        those = [
            bar
            for bar in self.seen.monsters
            if all(
                math.dist(place, self.stands_at(bar)) > BESIDE * UNIT
                for _, place in self.ignored
            )
        ]
        return sorted(those, key=self.away)

    # ---- Fighting

    def prey(self) -> Bar | None:
        """The monster that is hit next, if one is close enough."""
        for bar in self.wanted():
            if self.away(bar) < REACH and HIGHEST / 2 < bar.body[1] < LOWEST:
                return bar
        return None

    async def strike(self, prey: Bar) -> None:
        """Holds the right button on a monster. The character goes to it and hits it for as long as that is so."""
        p, now = self.p, clock()
        if self.no_change(now):
            p.note("打了一会儿没有变化，先不管这几只")
            self.ignored += [
                (now, self.stands_at(bar))
                for bar in self.seen.monsters
                if self.away(bar) < REACH
            ]
            self.halt()
            return
        self.last_prey, self.chasing, self.far_prey = now, None, None
        at = prey.body
        spot = p.on_screen(at)
        if self.striking:
            control.lead_to(*spot, right=True)
        else:
            self.halt()
            p.companion.show("打怪……")
            self.shown = ""
            p.in_front()
            # It has to be let go even if the player stops it right now.
            self.spot, self.striking = spot, True
            await control.hold_button(*spot, right=True)
        self.spot, self.pointed = spot, at

    def no_change(self, now: float) -> bool:
        """Whether nothing has changed for too long, although the character fights."""
        bars_, here = self.seen.monsters, self.chart.at
        state = len(bars_), sum(bar.left for bar in bars_), here
        many, left, place = self.state
        same = (
            many == state[0]
            and abs(left - state[1]) < 0.02
            and math.dist(place, here) < 4
        )
        if not (self.striking and same):
            self.state, self.last_change = state, now
        return now - self.last_change > STUBBORN

    def note_far(self) -> None:
        """Notes where the nearest monster is that is too far away to be hit."""
        now = clock()
        if those := self.wanted():
            if self.away(those[0]) >= REACH and now > self.no_chase:
                self.far_prey = now, self.stands_at(those[0])

    def choose(self, ways: Ways) -> Goal | None:
        if self.far_prey:
            when, place = self.far_prey
            now, near = clock(), math.dist(place, self.chart.at) < BESIDE * UNIT
            self.chasing = self.chasing or now
            if now - self.chasing > CHASES:
                self.no_chase, self.chasing = now + NO_CHASES, None
            elif now - when < CHASED and not near:
                if goal := ways.to(place, BESIDE):
                    return goal
            self.far_prey = None
        else:
            self.chasing = None
        return super().choose(ways)

    # ---- The link

    async def link(self) -> bool:
        """Links to somebody. False if there is nobody now, or if it is too early for another try."""
        p, now = self.p, clock()
        if self.tries >= MOST_LINKS:
            raise Stopped(NOT_LINKED)
        if now < self.link_at:
            return False
        those = [
            bar
            for bar in self.seen.allies
            if self.away(bar) < LINK_REACH and HIGHEST / 2 < bar.body[1] < LOWEST
        ]
        if not those:
            self.alone = self.alone or now
            if now - self.alone > ALONE:
                raise Stopped(NOBODY)
            if now - self.began < ARRIVES:
                self.halt()
                return True
            return False
        self.halt()
        # Not everybody can be linked to, so the next try is with somebody else.
        those.sort(key=self.away)
        ally = those[self.tries % len(those)]
        self.tries += 1
        p.companion.show("链接佣兵……")
        self.shown = ""
        p.in_front()
        self.pointed = ally.body
        control.move_pointer(*p.on_screen(ally.body))
        await asyncio.sleep(control.HOVER_S)
        await control.press_key(self.skills.link)
        until = clock() + LINKS
        while clock() < until:
            await asyncio.sleep(TICK)
            self.sign_at = 0.0
            await self.look()
            if await self.glance() and self.linked:
                p.note("链接上了")
                return True
            if self.low > 1:
                break
        self.unlinked, self.link_at = UNLINKED, clock() + LINK_AGAIN
        p.note(f"第 {self.tries} 次按 W 没链接上")
        return True

    # ---- Walking

    async def steer(self) -> None:
        await super().steer()
        now = clock()
        if not self.down or now - self.dashed < DASHES:
            return
        width, height = self.p.view.size
        across, down = places.ground(self.pointed, width / height, above=0)
        company = any(self.away(bar) < COMPANY for bar in self.seen.allies)
        if math.hypot(across, down) > FREE_AHEAD and (company or self.low > 1):
            self.dashed = now
            await control.press_key(self.skills.dash)

    def check(self, state: str) -> None:
        try:
            super().check(state)
        except Stopped:
            # The bar was hidden. The character gets away first.
            self.low, self.weak = 2, 0

    async def flee(self) -> None:
        """Gets away along the way that the character came, until it is well again."""
        p, now = self.p, clock()
        self.halt()
        self.fled = [when for when in self.fled if now - when < LATELY] + [now]
        if len(self.fled) > MOST_RETREATS:
            raise Stopped(TOO_HARD)
        p.companion.show("护盾不到一半，先退开……")
        self.shown = ""
        p.note("护盾低，退开")
        here, until = self.chart.at, now + RETREATS
        far = (
            at for at in reversed(self.chart.trail) if math.dist(at, here) > BACK * UNIT
        )
        back = next(far, self.chart.trail[0])
        self.ways = self.chart.ways()
        self.goal = self.ways.to(back, BESIDE)
        self.way = self.ways.way(self.goal.cell) if self.goal else [back]
        while clock() < until:
            self.check_area()
            if self.goal and math.dist(self.chart.at, back) > BESIDE * UNIT:
                # Nothing else is chosen in the meantime.
                self.planned = clock()
                await self.steer()
            elif self.down:
                self.halt()
            await asyncio.sleep(TICK)
            self.planned = clock()
            await self.look()
            await self.glance()
            if self.seen.own and self.health(self.seen.own) > STRONG:
                break
        self.halt()
        self.planned = 0.0
        if self.low:
            raise Stopped(IN_TROUBLE)

    # ---- What lies on the ground

    async def collect(self) -> bool:
        """Picks up what lies there, if there is something. It is looked for while the character walks on."""
        looter = self.p.companion.looter
        if self.search is None:
            if clock() - self.searched > LOOTS:
                self.searched = clock()
                look = looter.look(self.hands, looter.taste or loot.Taste())
                self.search = asyncio.create_task(look)
            return False
        if not self.search.done():
            return False
        done, self.search = self.search, None
        if error := done.exception():
            if not isinstance(error, Trouble):
                self.p.note(f"找地上的东西出错：{error!r}")
                self.searched = clock() + LEFT_ALONE
            return False
        drops = [
            drop
            for drop in done.result()
            if self.tried.get(drop.name, 0) < MOST_TRIES
            and loot.far(drop.at, self.hands) < LOOT_REACH
        ]
        if not drops:
            return False
        self.halt()
        looter.trader.attach(self.p.process)
        said = await self.alongside(looter.clear(looter.taste or loot.Taste()))
        self.p.note(f"拾取：{said}")
        picked = said.startswith(loot.PICKED.split("{")[0])
        failed = said.partition("。")[2] if picked else said
        for drop in drops:
            # What could be picked up can lie there again. Of the rest nobody knows why it stays.
            if not picked or loot.called(drop.kind, drop.name) in failed:
                self.tried[drop.name] = self.tried.get(drop.name, 0) + 1
        self.shown, self.planned, self.searched = "", 0.0, clock()
        return True

    async def alongside(self, work: Coroutine[None, None, str]) -> str:
        """Lets something be done, and follows on the small map where the character goes. If monsters come, that is more
        important."""
        task = asyncio.ensure_future(work)
        try:
            while not task.done():
                self.check_area()
                await self.look()
                if await self.glance() and (self.low > 1 or self.prey()):
                    return "有怪来了，先不捡"
                await asyncio.sleep(TICK)
            return task.result()
        except Trouble as trouble:
            return str(trouble)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def stop_reading(self) -> None:
        super().stop_reading()
        if self.search:
            self.search.cancel()
            self.search.add_done_callback(
                lambda done: done.cancelled() or done.exception()
            )
            self.search = None

    # ---- At the end

    async def remaining(self) -> str:
        """Asks the game how many monsters are left. Nothing if it does not say so."""
        p = self.p
        try:
            p.in_front()
            await p.press("enter")
            p.in_front()
            await p.write("/remaining")
            p.in_front()
            await p.press("enter")
            await asyncio.sleep(0.3)
            p.view = await p.look()
        except (Stopped, ValueError) as error:
            p.note(f"没能问还剩多少怪：{error}")
            return ""
        for word in reversed(p.view.words):
            if found := LEFT_OVER.search(word.text):
                many = f"{'超过 ' if found[1] else ''}{found[2]}"
                return (
                    f"游戏说还剩 {many} 只怪。" if found[2] != "0" else "一只怪也没剩。"
                )
        return "没读到还剩多少怪。"
