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
import io
import math
import re
from collections.abc import AsyncIterator, Coroutine, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple


from companion import bars, control, essences, loot, ocr, places, profiling, scene, wander
from companion.bars import Bar
from companion.chart import (
    ESSENCE,
    EXIT,
    FATE,
    MERCENARY,
    MIDDLE,
    SHRINE,
    UNIT,
    Goal,
    Place,
    Sign,
    Ways,
)
from companion.duels import Duels
from companion.essences import Essence
from companion.journal import MAP
from companion.lair import NEAR, PAUSE
from companion.play import Stopped
from companion.trade import Hands, Trouble
from companion.wander import (
    HIGHEST,
    LONGEST,
    LOWEST,
    SMALL,
    TICK,
    Explored,
    Wanderer,
    clock,
)
from PIL import Image


@dataclass
class Prize:
    """The essences of a monster that is free by now."""

    # Where it was, how many it had, and since when it is free.
    was: Place
    many: int
    since: float
    # Where it was seen last, and when.
    at: Place
    seen: float
    # How many were picked up, and how many looks at the ground have found nothing.
    picked: int = 0
    empty: int = 0
    # Whether the monster is looked for, and where nobody has to look any more.
    searching: bool = False
    looked: list[Place] = field(default_factory=list)
    # When the last of them was picked up.
    took: float = 0.0


class Skills(NamedTuple):
    """The keys of the skills. The one that hits is on the right button."""

    link: str = "w"
    dash: str = "q"


# The slots of the skills on keys: so far from the right edge of the window and from its top is the middle of each, in
# heights of the window. The sign of an effect has the picture of its skill, in this size. It is in this part of the
# window, and so well it fits at least. Other signs come to 0.8 at most.
SLOTS = {"q": 0.447, "w": 0.395, "e": 0.343, "r": 0.291, "t": 0.241}
SLOT_DOWN, SLOT_HALF = 0.9675, 0.017
SIGN_SIZES, SIGNS_HIGH, SAME_SIGN = (0.83, 0.85, 0.87), 0.2, 0.9
# How often it is looked for, and for how many looks it has to be gone.
SIGN_EVERY, UNLINKED = 0.5, 2
# How long it takes until the sign is there, how long until the next try, after how many tries it is given up, and after
# how long without anybody to link to. So long the character waits for the mercenary at the beginning.
LINKS, LINK_AGAIN, MOST_LINKS, ALONE, ARRIVES = 1.2, 1.0, 8, 8.0, 3.0
# Once that has worked in this map, a link that breaks is no reason to leave it. The next tries are so much later then,
# and only when nobody has been there for so long it is over.
LINK_LATER, GONE = 15.0, 90.0
# After a try that has failed the character goes to somebody who is farther away than this, for so long at most.
LINK_NEAR, NEARS = 0.3, 1.5

# On the way to something of value only monsters that are so close are hit. They are in the way, or about to be. Where
# the character has to stay for a while it hits all that it can reach, and it counts as there from so far away. A shrine
# is worth no longer way than this. The last two are in UNITs.
IN_THE_WAY, AT_WORK, SHRINE_DETOUR = 0.28, 1.0, 1.5

# All of these are in heights of the window. The bar of the character is here. So close a monster is hit, so far away
# somebody can be linked to, and so high the bar is above the ground.
OWN_BAR, REACH, LINK_REACH, ABOVE = 0.33, 0.5, 0.65, 0.17
# How much longer something is up or down than it looks.
SLANT = 1.2
# So long a fight goes on after the last bar was seen, and a fight in which nothing changes is given up after this. The
# monster is then behind a wall, or it cannot be hurt. It is left alone for so long, and all within this distance.
QUIET, STUBBORN, LEFT_ALONE, BESIDE = 0.4, 6.0, 30.0, 0.4
# Bars can come and go so that something always changes. A fight at one place, so large in UNITs and with no longer
# break than this, is given up after this long, or after this long if somebody strong is there. The log tells of it
# this often.
ONE_PLACE, BREAK, LONG_FIGHT, LONG_TOUGH, TELLS = 1.0, 3.0, 60.0, 240.0, 20.0
# A cauldron is waited for no longer than this altogether.
MOST_GUARDED = 75.0
# So long the character goes to where a monster was seen that is too far away to be hit, and so long it does nothing but
# that. After that it leaves such monsters alone for so long.
CHASED, CHASES, NO_CHASES = 4.0, 12.0, 15.0

# With less of its life or shield than this the character gets away from the monsters, along the way that it came, so
# far and for so long. With this much it goes on. Retreating is cheap and the mercenary keeps fighting meanwhile, so
# it takes many retreats in a short while before the player has to do it: a strong pack can force several in a row,
# the shield coming back each time, and that alone is no reason to leave the map. Each retreat in a row stays away so
# much longer, at most this much, and goes so much farther back, at most so many times as far, so that the pack thins
# out instead of the character running straight back into it. If the shield is still not back when the time is up, it
# waits at the safe place for up to this long altogether before the player has to do it: not recovering at all means
# something keeps hitting it even there.
WEAK, STRONG, BACK, RETREATS = 0.4, 0.6, 1.8, 4.0
MOST_RETREATS, LATELY = 10, 120.0
AWAY_LONGER, AWAY_MOST, BACK_MORE, BACK_MOST, WAITS = 0.5, 2.0, 0.5, 2.5, 45.0
# How often the character jumps ahead, and how far ahead there has to be free ground. Nobody else jumps with it, so
# somebody has to be this close.
DASHES, FREE_AHEAD, COMPANY = 3.5, 0.29, 0.6
# How often it is looked for things on the ground, how far away they may be, and how often the same thing is tried.
LOOTS, LOOT_REACH, MOST_TRIES = 2.5, 0.8, 2
# What monsters have dropped lies there a moment after the last of them has died, and the names move about until all of
# it has come down. For so long the character stays there and looks, after a fight, after one with a monster that
# essences held, and after something was picked up.
STAYS, STAYS_LONG, LOOKS_AGAIN = 0.8, 2.0, 0.6
# If monsters come while something lies there, the character goes back to it after the fight, but for no longer than
# this.
GOES_BACK = 25.0
# What a monster drops that essences held is what the character has come for. So it goes after that monster, as far from
# where it was free as this, in UNITs, and goes nowhere else before it has the essences. It is close enough to them from
# here. It gives up after so many looks at the ground without anything there, or one if it has as many as the monster
# had, or after so many seconds.
ITS_GROUND, AT_PRIZE, EMPTY_LOOKS, PRIZE_LASTS = 1.5, 0.4, 3, 75.0
# But these looks can be quick, and the monster can be out of sight for a moment. So it waits this long at least after
# it has seen the last monster there, and longer if nothing at all was picked up.
PATIENT, MORE_PATIENT = 3.0, 6.0
# If nothing at all was there, the monster lives somewhere out of sight. So far away in each direction it is looked
# for, in UNITs. The same goes for those that guard a cauldron.
# These four windows show all around it. So close to the middle of each is enough.
AROUND_IT, ENOUGH = (0.85, 0.5), 0.35
# With so many essences a monster is dangerous. The character gets away earlier from that one, more often, and for
# longer.
DANGEROUS, WEAK_THEN, RETREATS_THEN, MOST_THEN = 6, 0.5, 8.0, 14
# One with so many can kill the character in a few seconds. It waits so long at most for so much of the shield and for
# the link. After that the mercenary has to be there at least, or the monster is left alone.
FEARSOME, FULL, PREPARES = 6, 0.8, 6.0
# So often the picture of a Vaal Orb is looked for.
ORB_LOOKS = 3
# When so many different things cannot be picked up, there is no room for them.
NO_ROOM = 2
# After the last monster in the room of the boss nothing more is to be found there after so long.
BOSS_DEAD = 6.0
# How often the same thing is tried there.
PRIZE_TRIES = 4
A_FEW = re.compile(r"(\d+) 个([^、。]+)")
# If the player has a Vaal Orb, there is a picture of it so far below the last line of what the game says about such a
# monster, half so wide and high, and so much of that glows red at least. Without one that was never more than 0.02.
ORB_BELOW, ORB_HALF, ORB_RED = 0.043, 0.017, 0.07
# No other click may be so close to its middle.
ORB_SIDE = 0.04
# The monster is there instead, seen from that picture.
BY_ORB = (0, 0.055), (0.055, 0.03), (-0.055, 0.03), (0, 0.09)
# Those places can be too low in the window. Then the character comes closer, and the monster is no farther below it
# than this.
LEVEL = 0.17

# So close the character goes to a monster that essences hold, or rather to a place a little above it. What the game
# says about it stands over its head, and from farther below a long list does not fit into the window. Six essences and
# the purple one, which comes first, was cut off. If it does not get there for so long, it can be done from farther
# away, and after that it gives up. Before it begins it waits until its shield is back, but no longer than this.
HELD_ABOVE, BESIDE_HELD, HELD_REACH = 0.12, 0.22, 0.27
HELD_LONG, HELD_FAR, HELD_WAY, RESTS = 10.0, 0.45, 45.0, 3.0
# Where the monster is, seen from the middle of its sign on the ground, in heights of the window. What the game says
# about it stands above it, no farther than so much to both sides.
ON_HELD = (
    (0, -0.06),
    (0, 0),
    (0, -0.12),
    (0.05, -0.05),
    (-0.05, -0.05),
    (0, -0.18),
    (0.1, -0.06),
    (-0.1, -0.06),
    (0, 0.05),
)
SAID_ASIDE = 0.45
# The second time only so much beside and above that place is read, so many times as large.
AGAIN_ASIDE, AGAIN_ABOVE, AGAIN = 0.3, 0.45, 1.5
# The pale blue of those monsters, as hue, saturation and value, and how far around a place it is looked for.
PALE, PALE_HALF = ((112, 70, 105), (125, 165, 255)), 0.02
# The third click sets it free, but a click can miss. How long the game takes for one, and how long the fight with it
# may show no change, for so long after that. Each essence makes it tougher.
MOST_CLICKS, CLICKED, TOUGH, TOUGH_FOR = 10, 0.3, 20.0, 90.0
# It takes at most so long until the character stands still.
STANDS = 1.5

# So close the character goes to a shrine, from so far away it can be clicked, and for so long at most it tries to get
# there. So often it is clicked. While the pointer is on it, its name is in the middle at the top of the window.
BESIDE_SHRINE, SHRINE_REACH, SHRINE_WAY, SHRINE_CLICKS = 0.2, 0.32, 45.0, 4
NAMED = 0.35, 0.0, 0.65, 0.08
IS_SHRINE = re.compile(r"([a-z]*?)\W*[sg5]?hr[il1]ne\b", re.IGNORECASE)
# So long the small map is looked at before there is none.
NO_SHRINE = 3.0

MONSTERS_COME = "有怪来了，先不捡"
LEFT_OVER = re.compile(r"(more than )?(\d+) monsters? remain", re.IGNORECASE)
NOBODY = "没看到佣兵，W 没有人可以链接，我先停下来。"
NOT_LINKED = "按了几次 W 都没链接上佣兵，看看魔力够不够、佣兵在不在，处理好再叫我。"
IN_TROUBLE = "护盾掉得太厉害，退开了也没回上来，我先停手，你来处理。"
TOO_HARD = "一会儿工夫退了好几次，这张图我打不动，你来接手。"
SET_OUT = (
    "好，我来清图：W 链接佣兵，右键 Smite，路上捡通货、地图和暗金，激活神龛，精华怪也放出来打。{more}{every}"
    "先别动鼠标，轻按一下键我就停。"
)
USES_VAAL_ORBS = "碰到带紫精华的，名牌下面有瓦尔宝珠（Vaal Orb）的图标就点一下。"
TAKES_FATES = "碰到命运坩埚就选奖励最好的一张，到首领旁边召唤。"
TAKES_ITEMS = "碰到佣兵就押金币决斗，要他背包里最值钱的，输了赌注就没了。"
FIGHTS_BOSS = "最后进首领房。"
FOR_VALUE = "只追值钱的，普通的怪挡路才打；要全部清光就说“把怪打光”。"
EVERYTHING = "能走到的地方都走一遍，怪都打掉。"
# What the player is told at the end.
ALL_WALKED, ALL_OF_VALUE = "能走到的地方都走过了", "找到的值钱目标都处理过了"
NOT_HERE = "先进到地图里再说“清图”，我只在异界地图里打。"


TO_SHRINES = "好，我去激活附近的神龛，路上碰到怪会打。先别动鼠标，轻按一下键我就停。"
NO_SHRINES = "小地图上没看到还没激活的神龛，走近一点再叫我。"


async def shrines(guide: Wanderer) -> str:
    """Goes to all shrines that the small map shows. Gives what the player is told then."""
    p = guide.p
    if not MAP.match(guide.area):
        return "先进到地图里再说“激活神龛”，我只在异界地图里打。"
    control.letters_only()
    p.in_front()
    p.view = await p.look()
    await guide.clear()
    p.companion.begin_trade(TO_SHRINES)
    work = Clearing(guide, only_shrines=True)
    try:
        await work.go()
    except Explored:
        pass
    p.changed = True
    return work.woken() or NO_SHRINES


async def clear(
    guide: Wanderer,
    vaal_orbs: bool = True,
    boss: bool = True,
    fates: bool = True,
    every: bool = False,
    mercenaries: bool = True,
) -> str:
    """Clears the map that the character is in. Gives what the player is told then."""
    p = guide.p
    if not MAP.match(guide.area):
        return NOT_HERE
    control.letters_only()
    p.in_front()
    p.view = await p.look()
    await guide.clear()
    p.companion.begin_trade(
        SET_OUT.format(
            more=USES_VAAL_ORBS * vaal_orbs
            + TAKES_FATES * fates
            + TAKES_ITEMS * mercenaries
            + FIGHTS_BOSS * boss,
            every=EVERYTHING if every else FOR_VALUE,
        )
    )
    begin, work = clock(), Clearing(
        guide,
        vaal_orbs=vaal_orbs,
        boss=boss,
        fates=fates,
        every=every,
        mercenaries=mercenaries,
    )
    state = p.companion.journal.state
    area, run_id = state.area_name or guide.area, state.run_id
    status = "异常"
    try:
        try:
            await work.go()
        except Explored:
            pass
        p.changed = True
        minutes = max(1, round((clock() - begin) / 60))
        work.profile.switch("finish")
        left = await work.remaining()
        status = "完成"
    except wander.Dead:
        status = "死亡"
        raise
    except (Stopped, asyncio.CancelledError):
        status = "中断"
        raise
    finally:
        try:
            row = work.profile.result(
                area=area, run_id=run_id, status=status, released=work.freed_ones,
                orbs=work.used, every=every, boss=boss, fates=fates,
                mercenaries=mercenaries, vaal_orbs=vaal_orbs,
            )
            profiling.save(wander.PICTURE.with_name(profiling.REPORT.name), row)
            p.note(profiling.summary(row))
        except Exception as error:
            p.note(f"没能记录清图性能：{error}")
    done = ALL_WALKED if every else ALL_OF_VALUE
    if work.no_room:
        left = f"背包满了，留在地上的有：{'、'.join(work.no_room)}。{left}"
    if work.put_off:
        left = f"佣兵的链接断了以后有 {work.put_off} 回一时接不上。{left}"
    return f"{done}，用了大约 {minutes} 分钟。{work.woken()}{work.freed()}{work.dueled()}{work.fought()}{left}"


def essences_in(said: str) -> int:
    """How many essences were picked up, out of what the player is told about that."""
    return sum(
        int(many)
        for many, what in A_FEW.findall(said)
        if "精华" in what or "essence" in what.lower()
    )


def over(sign: Sign) -> Place:
    """The place that the character goes to, to free the monster with this sign."""
    return sign.at[0], sign.at[1] - HELD_ABOVE * UNIT


class Clearing(Duels):
    """The way through a map, with everybody on it who has to be fought."""

    longest = 2 * LONGEST

    def __init__(
        self,
        guide: Wanderer,
        skills: Skills = Skills(),
        vaal_orbs: bool = True,
        only_shrines: bool = False,
        boss: bool = True,
        fates: bool = True,
        every: bool = True,
        mercenaries: bool = True,
    ) -> None:
        # No sign on the small map ends this walk.
        super().__init__(
            guide,
            (),
            boss=boss and not only_shrines,
            fates=fates and not only_shrines,
            mercenaries=mercenaries and not only_shrines,
        )
        self.profile = profiling.Profile(clock)
        self.skills = skills
        # Whether every monster is wanted, or only what is of value.
        self.every = every
        # When it was asked last for the way to a shrine and to a monster that essences hold.
        self.asked: dict[str, float] = {}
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
        # Where the fight has begun and when, and when the log has told of it.
        self.fight: tuple[Place, float] | None = None
        self.told_fight = 0.0
        # The picture of the skill that links, how many looks in a row have not found its sign, and when it was looked
        # for. Then when the next try may be, how many there were, and since when nobody is there.
        self.sign = None
        self.unlinked, self.sign_at = 0, 0.0
        self.linked = False
        self.link_at, self.tries = 0.0, 0
        # After how many tries the character has gone closer to somebody.
        self.neared = 0
        # Whether that has worked in this map, how often it was put off, and the last picture of the window.
        self.was_linked, self.put_off = False, 0
        self.image: Image.Image | None = None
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
        self.tried: dict[str, tuple[int, float]] = {}
        # What there was no room for.
        self.no_room: list[str] = []
        self.entered = 0.0
        # Until when the character stays where it is because more can lie there, and where something was left, and when.
        self.stays_until = 0.0
        self.left: tuple[Place, float] | None = None
        # Whether a Vaal Orb may be used, how many were, and which monsters had purple essences when there was none.
        self.vaal_orbs = vaal_orbs
        self.used, self.missed = 0, 0
        # The places of monsters that essences hold which are free by now or are left alone, and how many are free.
        self.done_with: list[Place] = []
        self.freed_ones = 0
        # Which of them is next, since when the character is on its way there, and since when it waits beside it.
        self.held: tuple[Place, float] | None = None
        self.resting: float | None = None
        # Since when it waits to be fit for one with very many essences.
        self.unready: float | None = None
        self.not_found = 0
        # How many essences it has, and those of the last one, for as long as the character is after them.
        self.many = 0
        self.prize: Prize | None = None
        # Whether that one was clicked already, and the places of those that a Vaal Orb was used on. It works only once.
        self.begun = False
        self.changed: list[Place] = []
        self.tough_until = 0.0
        self.on_held = list(ON_HELD)
        # Where the picture of a Vaal Orb is, or would be, for the monster that was found last.
        self.orb: scene.Point | None = None
        # The sign of a monster that was too low in the window for a click.
        self.too_low: Place | None = None
        # Whether the way ends when there is no shrine any more, and since when none was seen.
        self.only_shrines = only_shrines
        self.none_since: float | None = None
        # The names of the shrines that are active now, the places of those and of the ones that are left alone, which
        # is next and since when, and how often it was not found.
        self.active: list[str] = []
        self.past: list[Place] = []
        self.shrine: tuple[Place, float] | None = None
        self.lost = self.not_woken = 0

    # ---- What there is to do

    async def look(self) -> bool:
        visible = await super().look()
        if visible and self.chart.trail:
            x, y = self.chart.at
            self.profile.position(x / UNIT, y / UNIT)
        return visible

    async def get_free(self) -> None:
        self.profile.switch("unstuck")
        await super().get_free()

    async def find_map(self) -> None:
        self.profile.switch("unstuck")
        await super().find_map()

    async def busy(self) -> bool:
        if not await self.glance():
            return False
        if self.low > 1:
            self.profile.switch("recovery")
            await self.flee()
            return True
        self.mind_prize()
        prey = self.prey()
        if self.unlinked >= UNLINKED:
            self.profile.switch("recovery")
            if await self.link():
                return True
        if prey:
            self.profile.switch("combat")
            await self.strike(prey)
            return True
        if self.striking:
            self.profile.switch("combat")
            if clock() - self.last_prey > QUIET:
                self.halt()
                # What they have dropped lies there now.
                self.searched = 0.0
                tough = clock() < self.tough_until
                self.stays_until = clock() + (STAYS_LONG if tough else STAYS)
            return True
        fresh = self.duel or self.spoils
        if not fresh and (shrine := self.beside_shrine()):
            self.profile.switch("mechanics")
            await self.touch(shrine)
            return True
        if self.only_shrines:
            return False
        self.profile.switch("mechanics")
        if await self.at_duel():
            return True
        if self.prize or self.spoils:
            return await self.collect()
        if held := self.beside_held():
            self.profile.switch("release")
            await self.release(held)
            return True
        if not self.duel and (other := self.beside_mercenary()):
            await self.challenge(other)
            return True
        return await self.at_lair() or await self.collect()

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
        self.image = image
        self.seen = await asyncio.to_thread(bars.read, image)
        self.feel(self.seen.own)
        self.note_far()
        await self.count_cards(image)
        await self.mind_duel(image)
        if clock() - self.sign_at > SIGN_EVERY:
            self.sign_at = clock()
            self.linked = await asyncio.to_thread(self.signed, image)
            self.unlinked = 0 if self.linked else self.unlinked + 1
            if self.linked:
                self.tries, self.alone, self.was_linked = 0, None, True
        return True

    def feel(self, own: bars.Own | None) -> None:
        """Takes in how the character does."""
        if own is None:
            return
        self.best = bars.Own(*map(max, self.best, own))
        least = WEAK_THEN if self.in_danger() else WEAK
        self.low = self.low + 1 if self.health(own) < least else 0

    def in_danger(self) -> bool:
        """Whether a monster that had many essences is still around."""
        prize = self.prize
        return prize is not None and prize.many >= DANGEROUS and not prize.picked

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
        signs = pixels[
            : round(SIGNS_HIGH * height), : wide - round(scene.MAP_WIDTH * height)
        ]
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
        reach = REACH if self.stays_here() else IN_THE_WAY
        for bar in self.wanted():
            if self.away(bar) < reach and HIGHEST / 2 < bar.body[1] < LOWEST:
                return bar
        return None

    def stays_here(self) -> bool:
        """Whether the character fights with all monsters around it, and does not only pass them."""
        if self.every or self.inside or self.only_shrines:
            return True
        now, own = clock(), self.seen.own
        if now < self.tough_until or self.left or self.prize:
            return True
        if self.duel or self.spoils:
            return True
        if own and self.health(own) < STRONG:
            return True
        things = [
            *self.all_pots(),
            *self.all_held(),
            *self.all_mercenaries(),
            *self.near_shrines(),
        ]
        return any(
            math.dist(sign.at, self.chart.at) < AT_WORK * UNIT for sign in things
        )

    async def strike(self, prey: Bar) -> None:
        """Holds the right button on a monster. The character goes to it and hits it for as long as that is so."""
        p, now = self.p, clock()
        endless = self.endless(now)
        if endless or self.no_change(now):
            why = "在这里打了太久" if endless else "打了一会儿没有变化"
            p.note(f"{why}，先不管这几只")
            self.fight = None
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

    def endless(self, now: float) -> bool:
        """Whether the fight here has gone on for too long."""
        here = self.chart.at
        goes_on = self.fight and now - self.last_prey < BREAK
        if not goes_on or math.dist(self.fight[0], here) > ONE_PLACE * UNIT:
            self.fight, self.told_fight = (here, now), now
        lasts = now - self.fight[1]
        if now - self.told_fight > TELLS:
            self.told_fight = now
            many = len(self.seen.monsters)
            self.p.note(f"还在打，已经 {lasts:.0f} 秒，看到 {many} 只怪")
        tough = self.inside or now < self.tough_until
        return lasts > (LONG_TOUGH if tough else LONG_FIGHT)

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
        most = TOUGH if now < self.tough_until else STUBBORN
        return now - self.last_change > most

    def note_far(self) -> None:
        """Notes where the nearest monster is that is too far away to be hit."""
        now = clock()
        if those := self.wanted():
            chases = self.every or self.inside or self.only_shrines or self.prize
            chases = chases or self.guarded or self.duel or self.spoils
            if chases and self.away(those[0]) >= REACH and now > self.no_chase:
                self.far_prey = now, self.stands_at(those[0])

    def choose(self, ways: Ways) -> Goal | None:
        if self.only_shrines:
            return self.to_shrine(ways)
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
        if self.prize:
            return self.to_left(ways) or self.to_prize(ways)
        if goal := self.spoils and (self.to_left(ways) or self.to_spoils(ways)):
            return goal
        if self.guarded and clock() - self.guarded.since > MOST_GUARDED:
            self.leave_pot(self.guarded, "在那口坩埚旁边等太久了")
        if guarded := self.guarded:
            # Those that guard it are somewhere around it.
            goal = self.to_left(ways)
            goal = goal or self.look_around(ways, guarded.at, guarded.seen)
            if goal := goal or ways.to(guarded.at, NEAR):
                return goal
        if not self.every:
            return self.to_value(ways)
        # What a shrine gives helps against the monsters that essences hold. The boss is the last one.
        return (
            self.to_left(ways)
            or self.to_shrine(ways)
            or self.to_lair(ways)
            or self.to_held(ways)
            or self.to_mercenary(ways)
            or super().choose(ways)
            or self.to_door(ways)
        )

    def to_value(self, ways: Ways) -> Goal | None:
        """The way to what is worth it: things on the ground, the nearest of the cauldrons, of the monsters that
        essences hold and of the shrines close by, and then the boss. Only for those the character goes where nobody has
        been.
        """
        if goal := self.to_left(ways):
            return goal
        if self.knows_witch() and (goal := self.to_lair(ways)):
            return goal
        found = []
        for signs, reach, way_there in (
            (self.all_pots(), BESIDE_HELD, self.to_lair),
            (self.all_held(), BESIDE_HELD, self.to_held),
            (self.all_mercenaries(), NEAR, self.to_mercenary),
            (self.near_shrines(), BESIDE_SHRINE, self.to_shrine),
        ):
            goals = filter(None, (ways.to(sign.at, reach) for sign in signs))
            if goal := min(goals, key=lambda goal: goal.distance, default=None):
                if way_there != self.to_shrine or goal.distance < SHRINE_DETOUR * UNIT:
                    found.append((goal.distance, len(found), way_there))
        for _, _, way_there in sorted(found, key=lambda one: one[:2]):
            if goal := way_there(ways):
                self.valued_at = clock()
                return goal
        door = self.to_door(ways)
        if door and self.enough():
            return door
        return super().choose(ways) or door

    # ---- What a monster drops that essences held

    def mind_prize(self) -> None:
        """Follows the monster that was set free, for what it drops where it dies."""
        if not self.prize:
            return
        prize, now = self.prize, clock()
        for bar in self.wanted():
            at = self.stands_at(bar)
            # One that cannot be reached does not count for a while.
            if now < self.no_chase and self.away(bar) >= REACH:
                continue
            if math.dist(at, prize.was) < ITS_GROUND * UNIT:
                prize.at, prize.seen, prize.empty = at, now, 0
                prize.searching = False
                break
        if now - prize.since > PRIZE_LASTS:
            self.end_prize()

    def to_prize(self, ways: Ways) -> Goal | None:
        """The way to where that monster was at last."""
        prize = self.prize
        if prize.searching:
            if goal := self.look_around(ways, prize.was, prize.looked):
                return goal
            self.end_prize()
            return None
        goal = ways.to(prize.at, AT_PRIZE / 2)
        if goal is None and prize.at != prize.was:
            prize.at = prize.was
            goal = ways.to(prize.at, AT_PRIZE / 2)
        if goal is None:
            self.end_prize()
        return goal

    def look_around(
        self, ways: Ways, middle: Place, looked: list[Place]
    ) -> Goal | None:
        """The way to the next place around this one from where something could be seen that is out of sight there."""
        across, down = AROUND_IT[0] * UNIT, AROUND_IT[1] * UNIT
        for x, y in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
            at = middle[0] + x * across, middle[1] + y * down
            if at in looked:
                continue
            if math.dist(at, self.chart.at) > ENOUGH * UNIT:
                goal = ways.to(at, ENOUGH)
                # Closer than that it does not get.
                if goal and goal.distance > BESIDE * UNIT:
                    return goal
            looked.append(at)
        return None

    def sees_far(self) -> bool:
        return self.far_prey is not None

    def at_prize(self) -> bool:
        """Whether the character is where the essences have to be, and nobody has to be killed for them any more."""
        if not self.prize or self.far_prey or self.prize.searching:
            return False
        return math.dist(self.prize.at, self.chart.at) < AT_PRIZE * UNIT

    def nothing_there(self, looked: float) -> None:
        """Takes in that a look at the ground, which began at this time, has found nothing."""
        prize = self.prize
        if self.at_prize() and looked >= prize.seen:
            prize.empty += 1
            if prize.many and prize.picked >= prize.many:
                self.end_prize()
                return
            waits = PATIENT if prize.picked else MORE_PATIENT
            # The rest can still be on its way down when the first of them is picked up.
            if (
                prize.empty < EMPTY_LOOKS
                or clock() - max(prize.seen, prize.took) < waits
            ):
                return
            if not prize.picked and math.dist(prize.at, prize.was) > AT_PRIZE * UNIT:
                # The monster there was another one.
                prize.at, prize.empty = prize.was, 0
                return
            if not prize.picked:
                self.p.note("精华怪的东西还没见到，在附近找一圈")
                prize.searching, self.planned = True, 0.0
                return
            if 2 * prize.picked < prize.many:
                # Most of them have to lie somewhere else. Where it has looked already it does not go again.
                self.p.note(f"精华只捡到 {prize.picked} 个，在附近找找其余的")
                prize.searching, self.planned = True, 0.0
                return
            self.end_prize()

    def end_prize(self) -> None:
        prize, self.prize = self.prize, None
        self.p.note(f"精华怪身上读出 {prize.many} 种精华，捡到 {prize.picked} 个")
        if prize.picked < prize.many and self.image is not None:
            # That tells later what was still there.
            file = io.BytesIO()
            self.image.convert("RGB").save(file, "JPEG", quality=90)
            self.keep("essences", file.getvalue(), "精华没捡够")
        self.planned, self.valued_at = 0.0, clock()

    def near_shrines(self) -> list[Sign]:
        return [
            sign
            for sign in self.all_shrines()
            if math.dist(sign.at, self.chart.at) < SHRINE_DETOUR * UNIT
        ]

    def hints(self) -> list[tuple[int, Sign]]:
        """Of what is of value and cannot be reached yet, the sign tells where to look for a way."""
        if self.every or self.only_shrines or self.inside:
            return super().hints()
        signs = [*self.all_pots(), *self.all_held(), *self.all_mercenaries()]
        count = self.count_of
        # With a card from each cauldron nobody needs another, and the sign of one must not hide the way to the boss.
        more = self.fates and not (count and count[0] >= count[1])
        for kind, done, wanted in (
            (FATE, self.pots, more),
            (ESSENCE, self.done_with, True),
            (MERCENARY, self.met, self.mercenaries),
        ):
            if wanted:
                signs += [
                    hint
                    for hint in self.chart.hinted(kind)
                    if all(math.dist(hint.at, at) > BESIDE * UNIT for at in done)
                ]
        if not signs and self.boss and self.enough():
            signs = [*self.doors(), *self.chart.hinted(EXIT)]
        return [(3, sign) for sign in signs]

    def pause(self, what: str) -> float:
        """For how long nobody has asked for this way, if that was because of something else, like a fight. That does
        not count as time on the way."""
        now = clock()
        gone, self.asked[what] = now - self.asked.get(what, now), now
        return gone if gone > PAUSE else 0.0

    def time(self) -> float:
        return clock()

    def get_going(self) -> Place:
        dead = self.last_prey > self.entered and clock() - self.last_prey > BOSS_DEAD
        if self.awaits_witch(self.entered):
            # The cards are for the boss, so those that died were others.
            dead = False
        if self.inside and not self.every and dead:
            raise Explored(ALL_OF_VALUE)
        return super().get_going()

    def boss_comes(self) -> None:
        self.entered = clock()
        self.fight_comes()

    def fight_comes(self) -> None:
        """Takes in that somebody tough is about to fight."""
        self.last_change, self.tough_until = clock(), clock() + TOUGH_FOR
        self.ignored.clear()

    def well(self) -> bool:
        own = self.seen.own
        return own is not None and self.health(own) >= STRONG

    def prepared(self) -> bool:
        own = self.seen.own
        return self.linked and own is not None and self.health(own) >= FULL

    # ---- Shrines

    def all_shrines(self) -> list[Sign]:
        """The signs of those that are not active yet, the nearest first."""
        return self.left_to_do(SHRINE, self.past)

    def left_to_do(self, kind: str, done: list[Place]) -> list[Sign]:
        signs = [
            sign
            for sign in self.chart.seen(kind)
            if all(math.dist(sign.at, at) > BESIDE * UNIT for at in done)
        ]
        return sorted(signs, key=lambda sign: math.dist(sign.at, self.chart.at))

    def to_shrine(self, ways: Ways) -> Goal | None:
        """The way to the nearest of them, if there is one."""
        now, pause = clock(), self.pause(SHRINE)
        if self.shrine:
            self.shrine = self.shrine[0], self.shrine[1] + pause
        for sign in self.all_shrines():
            goal = ways.to(sign.at, BESIDE_SHRINE)
            if goal is None:
                continue
            if not self.shrine or math.dist(self.shrine[0], sign.at) > BESIDE * UNIT:
                self.shrine, self.lost = (sign.at, now), 0
                self.p.note("小地图上有神龛，走过去")
            elif now - self.shrine[1] > SHRINE_WAY:
                self.pass_by(sign, "走不到那座神龛")
                continue
            return goal
        return None

    def beside_shrine(self) -> Sign | None:
        for sign in self.all_shrines():
            if math.dist(sign.at, self.chart.at) < SHRINE_REACH * UNIT:
                return sign
        return None

    def pass_by(self, sign: Sign, why: str) -> None:
        if why:
            self.p.note(f"{why}，先不管它")
            self.not_woken += 1
        self.past.append(sign.at)
        self.shrine, self.lost = None, 0

    async def touch(self, sign: Sign) -> None:
        """Clicks a shrine until its sign is gone from the small map."""
        p = self.p
        self.halt()
        p.companion.show("激活神龛……")
        self.shown = ""
        await self.stand()
        name = ""
        for _ in range(SHRINE_CLICKS):
            if (found := await self.find_shrine(sign)) is None:
                break
            at, name = found
            p.in_front()
            self.pointed = at
            await control.click_at(*p.on_screen(at))
            await asyncio.sleep(CLICKED)
            # The first click lets the character walk to it.
            await self.stand()
            if not self.on_map(sign, SHRINE):
                break
            if not await self.glance() or self.low > 1 or self.prey():
                return
        if name and await self.uncover() and not self.on_map(sign, SHRINE):
            p.note(f"神龛激活了：{name}")
            self.active.append(name)
            self.pass_by(sign, "")
            # Some shrines make the monsters around them so strong that nothing could hurt them. That is over now.
            self.ignored.clear()
            self.last_change = clock()
            return
        self.lost += 1
        if self.lost > MOST_TRIES:
            self.pass_by(sign, "点不到那座神龛")

    async def find_shrine(self, sign: Sign) -> tuple[scene.Point, str] | None:
        """Where in the window the shrine with this sign is, and its name, once the game has said it."""
        async for at, image in self.around(sign, ON_HELD):
            if name := await asyncio.to_thread(self.shrine_named, image):
                return at, name
        return None

    async def around(
        self, sign: Sign, asides: Sequence[scene.Point]
    ) -> AsyncIterator[tuple[scene.Point, Image.Image]]:
        """Takes the pointer to one place after the other near what has this sign, and gives a picture of each."""
        p = self.p
        wide = p.view.size[0] / p.view.size[1]
        way = tuple((a - b) / UNIT for a, b in zip(sign.at, self.chart.at, strict=True))
        x, y = places.window(way, wide)
        for right, down in asides:
            at = x + right / wide, y + down
            if not (0.02 < at[0] < 0.98 and 0.02 < at[1] < LOWEST):
                continue
            p.in_front()
            self.pointed = at
            control.move_pointer(*p.on_screen(at))
            await asyncio.sleep(control.HOVER_S)
            if (image := await self.picture()) is None:
                return
            yield at, image

    @staticmethod
    def shrine_named(image: Image.Image) -> str:
        """The name of the shrine below the pointer. Empty if there is none."""
        wide, high = image.size
        left, top, right, bottom = NAMED
        box = left * wide, top * high, right * wide, bottom * high
        said = " ".join(
            word.text for word in ocr.read(image.crop(tuple(map(round, box))))
        )
        found = IS_SHRINE.search(said)
        return f"{found[1].capitalize()} Shrine".strip() if found else ""

    def woken(self) -> str:
        """What the player is told about the shrines at the end."""
        said = ""
        if self.active:
            said = f"激活了 {len(self.active)} 座神龛（{'、'.join(self.active)}）。"
        missed = self.not_woken + len(self.all_shrines())
        return said + (f"还有 {missed} 座神龛没激活成。" if missed else "")

    # ---- Monsters that essences hold

    def all_held(self) -> list[Sign]:
        """The signs of those that are still to be freed, the nearest first."""
        return self.left_to_do(ESSENCE, self.done_with)

    def to_held(self, ways: Ways) -> Goal | None:
        """The way to the nearest of them, if there is one."""
        now, pause = clock(), self.pause(ESSENCE)
        if self.held:
            self.held = self.held[0], self.held[1] + pause
        if self.unready:
            self.unready += pause
        for sign in self.all_held():
            low = self.is_too_low(sign)
            goal = ways.to(sign.at, LEVEL / 2) if low else None
            goal = goal or ways.to(over(sign), BESIDE_HELD)
            if goal is None:
                # Perhaps there is a way through where nobody has been.
                continue
            if not self.held or math.dist(self.held[0], sign.at) > BESIDE * UNIT:
                self.held = sign.at, now
                self.p.note("小地图上有精华怪，走过去")
            elif now - self.held[1] > HELD_WAY:
                self.leave_alone(sign, "走不到那只精华怪")
                continue
            return goal
        return None

    def beside_held(self) -> Sign | None:
        here, long = self.chart.at, self.held and clock() - self.held[1] > HELD_LONG
        for sign in self.all_held():
            near = math.dist(over(sign), here) < HELD_REACH * UNIT
            if near and self.is_too_low(sign):
                near = sign.at[1] - here[1] < LEVEL * UNIT
            if near:
                return sign
            if long and math.dist(sign.at, here) < HELD_FAR * UNIT:
                return sign
        return None

    def is_too_low(self, sign: Sign) -> bool:
        low = self.too_low
        return low is not None and math.dist(low, sign.at) < BESIDE * UNIT

    def leave_alone(self, sign: Sign, why: str) -> None:
        self.p.note(f"{why}，先不管它")
        self.done_with.append(sign.at)
        self.held, self.resting, self.unready = None, None, None
        self.not_found, self.begun = 0, False

    async def release(self, sign: Sign) -> None:
        """Reads what essences the monster has, uses a Vaal Orb on it if they are worth it, and sets it free."""
        p, now = self.p, clock()
        self.halt()
        own, self.resting = self.seen.own, self.resting or now
        weak = own and self.health(own) < STRONG
        if (weak or self.unlinked) and now - self.resting < RESTS:
            # Such a monster is stronger than any other here.
            return
        if self.unready and not self.prepared() and now - self.unready < PREPARES:
            return
        p.companion.show("精华怪……")
        self.shown = ""
        await self.stand()
        if (found := await self.find_held(sign)) is None:
            await self.look_after(sign)
            return
        at, names = found
        self.many = 0
        if not essences.worth_a_vaal_orb(names):
            # A line that was missed can be the one that matters.
            names = essences.together(names, await self.read_again(at))
        p.note(
            "精华怪：" + ("、".join(one.spoken for one in names) or "没读出是什么精华")
        )
        self.many = len(names)
        if self.many >= FEARSOME and not self.prepared():
            if self.unready is None:
                self.unready = now
                p.note(f"身上有 {self.many} 种精华，等护盾满、链接上再放")
            if now - self.unready <= PREPARES:
                return
            if not self.accompanied():
                self.leave_alone(sign, "一直没准备好放这么强的精华怪")
                return
            p.note("不再等了，佣兵在，直接放")
        self.unready = None
        new = all(math.dist(sign.at, at) > BESIDE * UNIT for at in self.changed)
        if self.vaal_orbs and new and essences.worth_a_vaal_orb(names):
            await self.corrupt(sign, names)
            await self.stand()
            if (found := await self.find_held(sign)) is None:
                await self.look_after(sign)
                return
        for _ in range(MOST_CLICKS):
            if self.many >= FEARSOME and not self.accompanied():
                # The mercenary has gone meanwhile. The rest of the clicks can wait.
                return
            at = found[0]
            p.in_front()
            self.pointed = at
            await control.click_at(*p.on_screen(at))
            self.begun, self.tough_until = True, clock() + TOUGH_FOR
            await asyncio.sleep(CLICKED)
            # The first click lets the character walk to it.
            await self.stand()
            if not await self.glance() or self.low > 1 or self.prey():
                break
            if (found := await self.find_held(sign)) is None:
                break
        else:
            self.leave_alone(sign, "点了好几下，精华怪还没出来")
            return
        await self.look_after(sign)

    async def read_again(self, at: scene.Point) -> list[Essence]:
        """Reads the essences of the monster below the pointer once more, in a new picture and larger."""
        if (image := await self.picture()) is None:
            return []
        width, height = image.size
        x, y, aside = at[0] * width, at[1] * height, AGAIN_ASIDE * height
        box = max(0, x - aside), max(0, y - AGAIN_ABOVE * height)
        part = image.crop(
            tuple(map(round, (*box, min(width, x + aside), y + 0.06 * height)))
        )
        size = round(part.width * AGAIN), round(part.height * AGAIN)
        part = part.resize(size, Image.Resampling.BICUBIC)
        words = await asyncio.to_thread(ocr.read, part)
        return essences.told([word.text for word in words]) or []

    async def look_after(self, sign: Sign) -> None:
        """The monster is not found any more, or others came. Only its sign on the small map tells whether it is free.
        If it is not, the next try begins when those around it are dead, but there are not many.
        """
        if await self.uncover() and not self.on_map(sign, ESSENCE):
            if self.begun:
                self.set_free(sign)
            else:
                self.leave_alone(sign, "精华怪的图标不见了")
            return
        self.not_found += 1
        if self.not_found > MOST_TRIES:
            self.leave_alone(sign, "没找到精华怪在哪")

    def on_map(self, sign: Sign, kind: str) -> bool:
        """Whether the last look at the small map shows this sign."""
        (x, y), (left, top) = self.chart.at, MIDDLE
        return any(
            math.dist((x + a - left, y + b - top), sign.at) < BESIDE * UNIT
            for a, b in self.marks.signs[kind]
        )

    def set_free(self, sign: Sign) -> None:
        self.p.note("精华怪放出来了")
        self.done_with.append(sign.at)
        self.held, self.resting = None, None
        self.not_found, self.begun = 0, False
        self.freed_ones += 1
        now = clock()
        self.prize = Prize(sign.at, self.many, now, sign.at, now)
        # Nothing has changed so far, because there was no fight.
        self.last_change = clock()
        self.tough_until = clock() + TOUGH_FOR

    async def stand(self) -> None:
        """Waits until the character stands still, so that it is clear where everything is."""
        until = clock() + STANDS
        while clock() < until:
            before = self.chart.at
            await asyncio.sleep(TICK)
            await self.look()
            if math.dist(before, self.chart.at) < 1:
                break

    async def find_held(self, sign: Sign) -> tuple[scene.Point, list[Essence]] | None:
        """Where in the window the monster with this sign is, and its essences, once the game has said so. None if there
        is none that is held."""
        p = self.p
        width, height = p.view.size
        wide = width / height
        way = tuple((a - b) / UNIT for a, b in zip(sign.at, self.chart.at, strict=True))
        x, y = places.window(way, wide)
        spots = {aside: (x + aside[0] / wide, y + aside[1]) for aside in self.on_held}
        image = await self.picture()
        if image is None:
            return None
        pale = await asyncio.to_thread(self.pale, image, list(spots.values()))
        # Where it was found last comes first, then where the most of its colour is.
        first, *rest = spots
        unnamed = None
        rest.sort(key=lambda aside: -pale[aside])
        places_left = [(aside, spots[aside]) for aside in (first, *rest)]
        while places_left:
            aside, at = places_left.pop(0)
            if not (0.02 < at[0] < 0.98 and 0.02 < at[1] < LOWEST):
                continue
            p.in_front()
            self.pointed = at
            control.move_pointer(*p.on_screen(at))
            await asyncio.sleep(control.HOVER_S)
            if (image := await self.picture()) is None:
                return None
            words = await asyncio.to_thread(self.said_above, image, at)
            if (names := essences.told([word.text for word in words])) is not None:
                self.orb = self.orb_below(words, image.size)
                if self.on_orb(at):
                    # A click here would use the orb. The monster is below it too.
                    if aside is not None:
                        left, top = self.orb
                        around = [(left + a / wide, top + b) for a, b in BY_ORB]
                        places_left[:0] = [(None, place) for place in around]
                        if around[0][1] >= LOWEST:
                            self.too_low = sign.at
                    continue
                if not names:
                    # Perhaps it is one of those around it.
                    unnamed = unnamed or (at, names)
                    continue
                if aside is not None:
                    self.on_held.remove(aside)
                    self.on_held.insert(0, aside)
                return at, names
        return unnamed

    async def picture(self) -> Image.Image | None:
        p = self.p
        try:
            return (await asyncio.to_thread(p.desktop.view, p.process)).image
        except Exception as error:
            p.note(f"截图出错：{error!r}")
            return None

    @staticmethod
    def pale(
        image: Image.Image, spots: list[scene.Point]
    ) -> dict[tuple[float, float], float]:
        """How much of the colour of these monsters is around each place."""
        import cv2
        import numpy as np

        width, height = image.size
        half, shares = round(PALE_HALF * height), {}
        for aside, (x, y) in zip(ON_HELD, spots, strict=True):
            left, top = round(x * width) - half, round(y * height) - half
            part = image.convert("RGB").crop(
                (left, top, left + 2 * half, top + 2 * half)
            )
            hues = cv2.cvtColor(np.asarray(part), cv2.COLOR_RGB2HSV)
            shares[aside] = float((cv2.inRange(hues, *PALE) > 0).mean())
        return shares

    @staticmethod
    def said_above(image: Image.Image, at: scene.Point) -> list[ocr.Word]:
        """The lines of what the game says about the monster at a place, with their places in the window."""
        width, height = image.size
        x, y, aside = at[0] * width, at[1] * height, SAID_ASIDE * height
        left, bottom = round(max(0, x - aside)), round(min(height, y + 0.06 * height))
        box = left, 0, round(min(width, x + aside)), bottom
        return [
            word._replace(left=word.left + left, right=word.right + left)
            for word in ocr.read(image.crop(box))
        ]

    @staticmethod
    def orb_below(words: list[ocr.Word], size: tuple[int, int]) -> scene.Point:
        """Where the picture of a Vaal Orb is, if there is one: below the last line of what the game says."""
        x, y = next(word.centre for word in words if essences.is_last(word.text))
        return x / size[0], y / size[1] + ORB_BELOW

    def on_orb(self, at: scene.Point) -> bool:
        """Whether a click at a place could hit that picture."""
        width, height = self.p.view.size
        aside = abs(at[0] - self.orb[0]) * width / height
        return max(aside, abs(at[1] - self.orb[1])) < ORB_SIDE

    @staticmethod
    def glows(image: Image.Image, at: scene.Point) -> bool:
        """Whether the picture of a Vaal Orb is at a place."""
        import numpy as np

        width, height = image.size
        x, y, half = at[0] * width, at[1] * height, ORB_HALF * height
        box = tuple(map(round, (x - half, y - half, x + half, y + half)))
        colours = np.asarray(image.crop(box).convert("RGB")).astype(int)
        red, green, blue = colours.transpose(2, 0, 1)
        some = (red > 120) & (red - green > 60) & (red - blue > 60)
        return bool(some.mean() > ORB_RED)

    async def corrupt(self, sign: Sign, names: list[Essence]) -> None:
        """Uses a Vaal Orb on the monster. If the player has one, there is a picture of it below what the game says
        about the monster, and a click on that is enough."""
        p = self.p
        for looks in range(ORB_LOOKS):
            # What flies through the picture can hide it, and what the game says moves with the character.
            if looks and await self.find_held(sign) is None:
                return
            image, at = await self.picture(), self.orb
            if image is None or self.glows(image, at):
                break
        else:
            image = None
        if image is None:
            p.note("名牌下面没有瓦尔宝珠的图标，这只先不瓦")
            self.missed += 1
            return
        p.in_front()
        await control.click_at(*p.on_screen(at))
        self.pointed = at
        await asyncio.sleep(control.SETTLE_SECONDS)
        self.changed.append(sign.at)
        self.begun, self.tough_until = True, clock() + TOUGH_FOR
        after = await self.find_held(sign)
        if after and after[1] == names:
            p.note("点了瓦尔宝珠的图标，但精华没有变，可能没点中")
            return
        self.used += 1
        now = "、".join(one.spoken for one in after[1]) if after else "怪不在原处了"
        p.note(f"用了一颗瓦尔宝珠：{now}")

    def freed(self) -> str:
        """What the player is told about these monsters at the end."""
        said = f"放出来 {self.freed_ones} 只精华怪。" if self.freed_ones else ""
        if self.used:
            said += f"用了 {self.used} 颗瓦尔宝珠。"
        if self.missed:
            said += "碰到了带紫精华的，但名牌下面没有瓦尔宝珠的图标。"
        return said + (
            f"还有 {left} 只精华怪走不到。" if (left := len(self.all_held())) else ""
        )

    # ---- The link

    async def link(self) -> bool:
        """Links to somebody. False if there is nobody now, or if it is too early for another try."""
        p, now = self.p, clock()
        if self.tries >= MOST_LINKS:
            self.keep_picture()
            if not self.was_linked:
                raise Stopped(NOT_LINKED)
            p.note("链接断了，暂时接不回去，先接着走，过一会儿再试")
            self.tries, self.put_off = 0, self.put_off + 1
            self.link_at = now + LINK_LATER
        if now < self.link_at:
            return False
        those = [
            bar
            for bar in self.seen.allies
            if self.away(bar) < LINK_REACH and HIGHEST / 2 < bar.body[1] < LOWEST
        ]
        if not those:
            self.alone = self.alone or now
            if now - self.alone > (GONE if self.was_linked else ALONE):
                self.keep_picture()
                raise Stopped(NOBODY)
            if now - self.began < ARRIVES:
                self.halt()
                return True
            return False
        self.alone = None
        self.halt()
        self.neared = min(self.neared, self.tries)
        # Not everybody can be linked to, so the next try is with somebody else.
        those.sort(key=self.away)
        ally = those[self.tries % len(those)]
        if self.tries > self.neared and self.away(ally) > LINK_NEAR:
            # The last try can have failed because they were too far away, or behind something.
            self.neared = self.tries
            await self.go_closer(ally)
            return True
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
        far = f"看到 {len(those)} 个友方，这个离我 {self.away(ally):.2f}"
        p.note(f"第 {self.tries} 次按 W 没链接上（{far}）")
        return True

    async def go_closer(self, ally: Bar) -> None:
        """Goes some way towards somebody."""
        place, until = self.stands_at(ally), clock() + NEARS
        self.p.note(f"佣兵离得远（{self.away(ally):.2f}），走近一点再链接")
        self.head_for(place)
        while clock() < until and math.dist(self.chart.at, place) > BESIDE * UNIT:
            self.check_area()
            if self.stands() or self.low > 1:
                break
            # Nothing else is chosen in the meantime.
            self.planned = clock()
            await self.steer()
            await asyncio.sleep(TICK)
            await self.look()
            await self.glance()
        self.halt()
        self.planned = 0.0

    def helped(self) -> bool:
        return self.linked

    def accompanied(self) -> bool:
        return self.linked or bool(self.seen.allies)

    def keep_picture(self) -> None:
        """Keeps what the window shows now, to find out later why nobody could be linked to."""
        try:
            path = wander.PICTURE.with_name("unlinked.jpg")
            path.parent.mkdir(parents=True, exist_ok=True)
            self.image.convert("RGB").save(path, quality=90)
        except (OSError, AttributeError) as error:
            self.p.note(f"没能存下截图：{error!r}")

    # ---- Walking

    async def steer(self) -> None:
        self.profile.switch("return" if self.profile.returning else "travel")
        if self.only_shrines and self.goal is None:
            self.none_since = self.none_since or clock()
            if clock() - self.none_since > NO_SHRINE:
                raise Explored(NO_SHRINES)
            return
        self.none_since = None
        await super().steer()
        now = clock()
        if not self.down or now - self.dashed < DASHES:
            return
        width, height = self.p.view.size
        across, down = places.ground(self.pointed, width / height, above=0)
        company = any(self.away(bar) < COMPANY for bar in self.seen.allies)
        if math.hypot(across, down) > FREE_AHEAD and (company or self.low > 1):
            self.dashed = self.free_since = now
            await control.press_key(self.skills.dash)
            self.profile.dashes += 1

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
        danger = self.in_danger()
        if len(self.fled) > (MOST_THEN if danger else MOST_RETREATS):
            raise Stopped(TOO_HARD)
        p.companion.show("护盾低，先退开……")
        self.shown = ""
        p.note(f"护盾低，退开（最近第 {len(self.fled)} 次）")
        # This is what the jump is for.
        self.dashed = 0.0
        # The more often it had to get away lately, the longer it stays away and the farther back it goes, even if
        # the shield is back sooner: going straight back in only spends it again, and the mercenary needs the time
        # to thin the pack out.
        again = len(self.fled) - 1
        stays = min(AWAY_LONGER * again, AWAY_MOST)
        here = self.chart.at
        until = now + (RETREATS_THEN if danger else RETREATS) + stays
        far = (
            at
            for at in reversed(self.chart.trail)
            if math.dist(at, here) > BACK * min(1 + BACK_MORE * again, BACK_MOST) * UNIT
        )
        back = next(far, self.chart.trail[0])
        self.head_for(back)
        while clock() < until:
            self.check_area()
            if self.stands():
                # Something is in the way, or the character is dead.
                way, here = self.going, self.chart.at
                self.halt()
                self.moments.clear()
                await self.read_now()
                self.learn(self.p.view, here)
                self.chart.block(way, SMALL * 2, here)
                back = self.farthest() or back
                self.head_for(back)
                self.dashed = 0.0
            if self.goal and math.dist(self.chart.at, back) > BESIDE * UNIT:
                # Nothing else is chosen in the meantime.
                self.planned = clock()
                await self.steer()
            elif self.wanted() and (other := self.farthest()):
                # They have come after the character.
                back = other
                self.head_for(back)
            elif self.down:
                self.halt()
            await asyncio.sleep(TICK)
            self.planned = clock()
            await self.look()
            await self.glance()
            well = self.seen.own and self.health(self.seen.own) > STRONG
            if well and clock() - now >= stays:
                break
            if clock() >= until and self.low and clock() < now + WAITS:
                # It is still too weak. Waiting here goes on instead of giving up at once, as long as altogether
                # no more than WAITS passes: only then is something still hitting it even here.
                until = min(clock() + RETREATS, now + WAITS)
                p.note("护盾还没回上来，再等一会儿")
        self.halt()
        self.planned = 0.0
        if self.low:
            raise Stopped(IN_TROUBLE)

    def head_for(self, place: Place) -> None:
        self.ways = self.chart.ways()
        self.goal = self.ways.to(place, BESIDE)
        self.way = self.ways.way(self.goal.cell) if self.goal else [place]

    def farthest(self) -> Place | None:
        """Where the character was before, not too far from here, and as far as possible from all monsters."""
        here, those = self.chart.at, [self.stands_at(bar) for bar in self.wanted()]
        if not those:
            return None
        ways = self.chart.ways()
        found = [
            (min(math.dist(at, one) for one in those), at)
            for at in list(self.chart.trail)[::10]
            if BESIDE * UNIT < math.dist(at, here) < 2 * BACK * UNIT
            and ways.to(at, BESIDE)
        ]
        return max(found, default=(0.0, None))[1]

    # ---- What lies on the ground

    async def collect(self) -> bool:
        """Picks up what lies there, if there is something. It is looked for while the character walks on, but right
        after a fight it stays. Gives whether it has to stand still."""
        looter = self.p.companion.looter
        stays = clock() < self.stays_until or self.at_prize() or self.at_spoils()
        if stays:
            self.profile.switch("wait")
        if self.search is None:
            # On the way around for what is missing it would walk past it.
            searching = self.prize and self.prize.searching
            often = LOOKS_AGAIN if searching else LOOTS
            if stays or clock() - self.searched > often:
                self.searched = clock()
                look = looter.look(self.hands, looter.taste or loot.Taste())
                self.search = asyncio.create_task(look)
            return stays
        if not self.search.done():
            return stays
        done, self.search, looked = self.search, None, self.searched
        if error := done.exception():
            if not isinstance(error, Trouble):
                self.p.note(f"找地上的东西出错：{error!r}")
                self.searched = clock() + LEFT_ALONE
            return False
        drops = [
            drop
            for drop in done.result()
            if self.worth_a_try(drop) and loot.far(drop.at, self.hands) < LOOT_REACH
        ]
        if not drops:
            self.nothing_there(looked)
            if self.spoils:
                self.no_spoils(looked)
            return stays
        self.halt()
        self.profile.switch("pickup")
        self.profile.pickups += 1
        looter.trader.attach(self.p.process)
        said = await self.alongside(looter.clear(looter.taste or loot.Taste()))
        self.p.note(f"拾取：{said}")
        now = clock()
        just = getattr(looter, "just", {})
        if just:
            self.profile.essences += sum(
                n for (_, name), n in just.items() if "Essence" in name
            )
        elif said.startswith(loot.PICKED.split("{")[0]):
            self.profile.essences += essences_in(said.partition("。")[0])
        self.picked_up(name for _, name in just)
        if said == MONSTERS_COME:
            if self.prize:
                self.took(sum(n for (_, name), n in just.items() if "Essence" in name))
            # That says nothing about the things. The farthest of them is where the rest is, too.
            self.left = self.lies_at(drops[-1]), now
        else:
            self.left = None
            picked = said.startswith(loot.PICKED.split("{")[0])
            if picked and self.prize:
                self.took(essences_in(said.partition("。")[0]))
            failed = said.partition("。")[2] if picked else said
            for drop in drops:
                # What could be picked up can lie there again. Of the rest nobody knows why it stays.
                if picked and loot.called(drop.kind, drop.name) not in failed:
                    self.tried.pop(drop.name, None)
                else:
                    tries, _ = self.tried.get(drop.name, (0, 0.0))
                    self.tried[drop.name] = tries + 1, now
            self.find_no_room(drops, failed)
            if picked:
                self.stays_until = max(self.stays_until, now + LOOKS_AGAIN)
        self.shown, self.planned, self.searched = "", 0.0, now
        return True

    def took(self, many: int) -> None:
        """Takes in that so many essences of that monster were picked up. The rest lies around here."""
        if many:
            prize = self.prize
            prize.picked, prize.empty = prize.picked + many, 0
            prize.took = clock()
            if prize.searching:
                prize.searching, prize.at, prize.seen = False, self.chart.at, clock()

    def find_no_room(self, drops: list[loot.Drop], failed: str) -> None:
        """Takes in what there is no room for. Nobody tries that again."""
        names = {
            drop.name: loot.called(drop.kind, drop.name).strip()
            for drop in drops
            if loot.called(drop.kind, drop.name) in failed
        }
        if loot.STAYED.format(what="") in failed and (
            self.no_room or len(names) >= NO_ROOM
        ):
            if not self.no_room:
                self.p.note("背包满了，捡不起来的不再试")
            for name, called in names.items():
                self.tried[name] = MOST_TRIES + PRIZE_TRIES, math.inf
                if called not in self.no_room:
                    self.no_room.append(called)

    def worth_a_try(self, drop: loot.Drop) -> bool:
        """Whether something was not tried too often lately. Another one with the same name can lie elsewhere."""
        if self.no_room and drop.kind != loot.CURRENCY:
            # Only that can still go to where there is some of it.
            return False
        tries, last = self.tried.get(drop.name, (0, 0.0))
        most = PRIZE_TRIES if self.prize else MOST_TRIES
        return tries < most or clock() - last > LEFT_ALONE

    def lies_at(self, drop: loot.Drop) -> Place:
        """The place of something on the chart."""
        wide = self.p.view.size[0] / self.p.view.size[1]
        across, down = places.ground(drop.at, wide, 0)
        return self.chart.at[0] + across * UNIT, self.chart.at[1] + down * UNIT

    def to_left(self, ways: Ways) -> Goal | None:
        """The way back to what was left on the ground when monsters came."""
        if self.left:
            place, when = self.left
            if clock() - when > GOES_BACK:
                self.left = None
            elif math.dist(place, self.chart.at) < BESIDE * UNIT:
                self.left, self.searched = None, 0.0
                self.stays_until = clock() + STAYS
            else:
                return ways.to(place, BESIDE / 2)
        return None

    def begin_again(self, why: str) -> None:
        near = self.prize and math.dist(self.prize.at, self.chart.at) < UNIT
        self.profile.rebuilds[why] += 1
        self.profile.reset_route()
        super().begin_again(why)
        if near:
            # It has to be around here.
            self.prize.at = self.prize.was = self.chart.at
        else:
            self.prize = None
        if self.prize:
            self.prize.looked.clear()
        # These places mean nothing on another chart.
        self.left = self.held = self.shrine = self.far_prey = None
        self.too_low = None
        for those in (self.done_with, self.past, self.changed, self.ignored):
            those.clear()

    async def alongside(self, work: Coroutine[None, None, str]) -> str:
        """Lets something be done, and follows on the small map where the character goes. Monsters that come are left to
        the mercenary, unless they hurt the character or one of them had many essences.
        """
        task = asyncio.ensure_future(work)
        try:
            while not task.done():
                self.check_area()
                await self.look()
                if await self.glance() and (
                    self.low > 1 or self.in_danger() and self.prey()
                ):
                    return MONSTERS_COME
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
