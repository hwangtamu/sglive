"""The parts of clearing a map that have to do with its boss: the cauldrons that offer cards for the fight, the door to
the room of the boss, and the witch in there who invokes the cards (fates.py)."""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from companion import places
from companion.chart import EXIT, FATE, UNIT, Goal, Place, Sign, Ways
from companion.fates import CHOOSE, INVOKE, POT, WITCH, Fates, held, shown
from companion.ocr import Word, letters
from companion.play import Action, View
from companion.wander import BESIDE, LABEL_DELAY, LOWEST, OFTEN, READABLE, TICK, Walk

if TYPE_CHECKING:
    from PIL import Image

# What is written on the door to the room of a boss. That is a part of the same area, so the log says nothing about it.
ARENA = "arena"
# How close the character goes to a cauldron or to the witch, from how far away it looks for what is written there, how
# many seconds the way may take, and how often it tries.
NEAR, REACH, WAY, TRIES = 0.25, 0.5, 45.0, 2
# If she cannot be clicked, what is written over her is looked for from so far away on each side, this often in all.
# The fight that counts comes after she has invoked something, so for so many seconds the monsters that died before that
# are not taken for the boss.
AROUND_HER, THERE, CALLS, AWAITED = 0.45, 0.15, 5, 90.0
# So long nothing is invoked before the shield is back and the link is there. After that it is enough that the mercenary
# is there. Without anybody the boss is fought as it is after the second time.
WAITS_FOR_HELP, WAITS_ALONE = 6.0, 30.0
# What is written can be too low in the window from there. After one that was not to be had it goes so close.
CLOSER = 0.32
# How long it takes at most until the character is behind the door after a click on it.
THROUGH = 8.0
# How often it is looked how many cards the player has. Once the door to the boss is known, it is looked for more of
# value for so many seconds after the last thing of value, and for so many if there are still cauldrons for sure.
COUNTS, LOOKS_ON, LOOKS_ON_FOR_POTS = 10.0, 25.0, 75.0
# How wrong the small map has to be for so many looks, if the door leads elsewhere.
ELSEWHERE = 6
# When nobody has asked for the way for so long, something else was done meanwhile, like a fight.
PAUSE = 3.0
# Nothing is written over a cauldron before the monsters that guard it are dead. So often it is looked for that, for so
# long at most, and for so long nobody goes to look for those that are not in sight.
READS_AGAIN, GUARDS, AT_FIRST = 1.5, 30.0, 4.0


@dataclass
class Guarded:
    """A cauldron that is still guarded."""

    at: Place
    since: float
    read: float
    # Where around it nobody has to look any more.
    seen: list[Place] = field(default_factory=list)


class Lair(Walk):
    """What `Clearing` does besides that."""

    def __init__(self, *args, boss: bool = True, fates: bool = True, **more) -> None:
        super().__init__(*args, **more)
        self.boss, self.fates = boss, Fates(self.p) if fates else None
        # The places of the cauldrons that are done with, which is next and since when, and how often that was tried.
        self.pots: list[Place] = []
        self.pot: tuple[Place, float] | None = None
        self.pot_tries = 0
        self.chosen: list[str] = []
        self.guarded: Guarded | None = None
        # Where the witch is, once that was read, how often that was tried, and what she has invoked.
        self.witch: Place | None = None
        self.witch_tries, self.witch_since = 0, 0.0
        # Where she was when she could not be clicked, and from where around that she was looked for since.
        self.witch_was: Place | None = None
        self.witch_looked: list[Place] = []
        # Since when nobody has helped the character there.
        self.alone_since: float | None = None
        self.asked_at = self.time()
        self.invoked: list[str] | None = None
        # How many cards the player has, out of how many, when that was read, and when something of value was seen last.
        self.count_of: tuple[int, int] | None = None
        self.counted_at = 0.0
        self.valued_at: float | None = None
        # Whether the character is in the room of the boss, and the doors that are not one to it.
        self.inside, self.no_doors = False, []

    def time(self) -> float:
        raise NotImplementedError

    async def stand(self) -> None:
        raise NotImplementedError

    def written(self, what: str) -> Word | None:
        """What the window shows with these words in the world."""
        if shown(self.p.view.words, self.p.view.size).kind:
            return None
        for word in self.p.view.words:
            if what in letters(word.text) and len(letters(word.text)) < len(what) + 3:
                return word
        return None

    def lies_there(self, word: Word, here: Place) -> Place:
        """Where on the chart the thing is that this is written over, for somebody who stands here."""
        width, height = self.p.view.size
        at = word.centre[0] / width, word.centre[1] / height
        across, down = places.ground(at, width / height, places.ABOVE_GROUND)
        return here[0] + across * UNIT, here[1] + down * UNIT

    def learn(self, view: View, at: Place) -> None:
        super().learn(view, at)
        if self.fates and self.invoked is None and (word := self.written(WITCH)):
            if self.witch is None:
                self.p.note("看到可以召唤命运的地方了")
                self.witch_since = self.witch_since or self.time()
            self.witch = self.lies_there(word, at)
            self.witch_looked.clear()

    async def read_on(self) -> None:
        waiting = self.fates and self.inside and self.invoked is None
        if waiting and self.time() - self.read_at > OFTEN:
            # The cards are of no use any more when the boss is dead.
            self.read_at = 0.0
        await super().read_on()

    def begin_again(self, why: str) -> None:
        super().begin_again(why)
        self.pots.clear()
        self.no_doors.clear()
        self.pot, self.witch, self.guarded = None, None, None
        self.witch_was = None
        self.witch_looked.clear()

    async def count_cards(self, image: Image.Image) -> None:
        """Reads now and then how many cards the player has, until that is one from each cauldron."""
        count = self.count_of
        if count and count[0] >= count[1]:
            return
        if self.fates and self.time() - self.counted_at > COUNTS:
            self.counted_at = self.time()
            count = await asyncio.to_thread(held, image)
            if count and count != self.count_of:
                self.count_of = count
                self.p.note(f"命运：已有 {count[0]} 张，这张图共 {count[1]} 口坩埚")

    def enough(self) -> bool:
        """Whether it is time to go to the boss once the door is known: there is no cauldron left, or it has taken too
        long to find anything else of value."""
        if self.all_pots():
            return False
        count = self.count_of
        if not self.fates or count and count[0] >= count[1]:
            return True
        now = self.time()
        self.valued_at = self.valued_at or now
        return now - self.valued_at > (LOOKS_ON_FOR_POTS if count else LOOKS_ON)

    # ---- The way there

    def to_lair(self, ways: Ways) -> Goal | None:
        """The way to the witch, or to the nearest cauldron."""
        now = self.time()
        if (gone := now - self.asked_at) > PAUSE:
            # That does not count as time on the way.
            self.witch_since = self.witch_since and self.witch_since + gone
            if self.pot:
                self.pot = self.pot[0], self.pot[1] + gone
        self.asked_at = now
        if self.knows_witch():
            if now - self.witch_since > WAY:
                self.give_up_witch("走不到召唤命运的地方")
            elif goal := (
                ways.to(self.witch, NEAR) if self.witch else self.back_to_witch(ways)
            ):
                return goal
        for sign in self.all_pots():
            goal = ways.to(sign.at, NEAR)
            if goal is None:
                continue
            if not self.pot or math.dist(self.pot[0], sign.at) > BESIDE * UNIT:
                self.pot, self.pot_tries = (sign.at, now), 0
                self.p.note("小地图上有命运坩埚，走过去")
            elif now - self.pot[1] > WAY:
                self.leave_pot(sign, "走不到那口坩埚")
                continue
            return goal
        return None

    def knows_witch(self) -> bool:
        """Whether it is known where the witch is or was, and she has not invoked anything yet."""
        return self.invoked is None and bool(self.witch or self.witch_was)

    def back_to_witch(self, ways: Ways) -> Goal | None:
        """The way to the next side of the witch, from where she can be read once more."""
        x, y = self.witch_was
        far = AROUND_HER * UNIT
        for at in ((x, y + far), (x + far, y), (x - far, y), (x, y - far)):
            if at in self.witch_looked:
                continue
            if math.dist(at, self.chart.at) > THERE * UNIT:
                goal = ways.to(at, THERE)
                # Closer than that it does not get.
                if goal and goal.distance > THERE * UNIT:
                    return goal
            self.witch_looked.append(at)
        self.witch_looked.clear()
        return None

    def awaits_witch(self, since: float) -> bool:
        """Whether the player has cards that were not invoked yet, in the room of the boss since then."""
        cards = self.chosen or self.count_of and self.count_of[0]
        waits = self.fates and self.inside and self.invoked is None and cards
        return bool(waits) and self.time() - since < AWAITED

    def all_pots(self) -> list[Sign]:
        """The signs of the cauldrons that nobody has taken a card from, the nearest first. The entrance of a trial has
        a sign that looks much like that."""
        if not self.fates:
            return []
        count = self.count_of
        if count and count[0] >= count[1]:
            # One card from each cauldron is held already. A sign seen again after the chart was begun again is a
            # cauldron that is done with, or the entrance of a trial, and nobody goes after it.
            return []
        none = *self.pots, *self.shunned
        signs = [
            sign
            for sign in self.chart.seen(FATE)
            if all(math.dist(sign.at, at) > BESIDE * UNIT for at in none)
        ]
        return sorted(signs, key=lambda sign: math.dist(sign.at, self.chart.at))

    def leave_pot(self, sign: Sign | Guarded, why: str = "") -> None:
        if why:
            self.p.note(f"{why}，先不管它")
        self.pots.append(sign.at)
        self.pot, self.pot_tries, self.guarded = None, 0, None

    def to_door(self, ways: Ways) -> Goal | None:
        """The way to the room of the boss. Everything else in the map comes first."""
        if not self.boss or self.inside:
            return None
        goals = (ways.to(sign.at, BESIDE) for sign in self.doors())
        return next(filter(None, goals), None)

    def doors(self) -> list[Sign]:
        return [
            sign
            for sign in self.chart.seen(EXIT)
            if all(math.dist(sign.at, at) > BESIDE * UNIT for at in self.no_doors)
        ]

    # ---- What is done there

    async def at_lair(self) -> bool:
        """Does what there is to do where the character is. False if that is nothing."""
        here = self.chart.at
        if self.witch and self.invoked is None:
            reach = CLOSER if self.witch_tries else REACH
            if math.dist(self.witch, here) < reach * UNIT:
                if not self.may_call():
                    self.halt()
                    return True
                await self.call_witch()
                return True
        for sign in self.all_pots():
            again = (
                self.pot
                and self.pot_tries
                and math.dist(sign.at, self.pot[0]) < BESIDE * UNIT
            )
            if math.dist(sign.at, here) < (CLOSER if again else REACH) * UNIT:
                if self.is_guarded(sign):
                    guarded, now = self.guarded, self.time()
                    if self.sees_far() or now - guarded.since > AT_FIRST:
                        if now - guarded.read < READS_AGAIN:
                            return False
                    elif now - guarded.read < READS_AGAIN:
                        self.halt()
                        return True
                await self.take_card(sign)
                return True
        if self.boss and not self.inside:
            for sign in self.doors():
                if self.aimed_at(sign) and self.beside(sign, READABLE):
                    await self.go_inside(sign)
                    return True
        return False

    def is_guarded(self, sign: Sign) -> bool:
        one = self.guarded
        return one is not None and math.dist(one.at, sign.at) < BESIDE * UNIT

    def sees_far(self) -> bool:
        """Whether there is a monster to go to."""
        return False

    def still_guarded(self, sign: Sign) -> bool:
        """Takes in that nothing is written over a cauldron. False if that takes too long."""
        now = self.time()
        if not self.is_guarded(sign):
            self.p.note("坩埚上还没有字，先清掉守着它的怪")
            self.guarded = Guarded(sign.at, now, now)
            self.pot = sign.at, now
        self.guarded.read = now
        return now - self.guarded.since < GUARDS

    async def press_word(self, what: str) -> bool:
        """Clicks what is written over something here. False if that cannot be read."""
        p = self.p
        self.halt()
        await self.stand()
        await self.read_now()
        if self.has_opened(what):
            # A click on the way has hit it. Nothing is written over it while its window is open.
            p.note("命运的窗口已经开着")
            return True
        word = self.written(what)
        if word is None:
            return False
        width, height = p.view.size
        at = word.centre[0] / width, word.centre[1] / height
        if not 0.02 < at[1] < LOWEST:
            return False
        p.in_front()
        self.pointed = at
        await p.press_button(Action("click", "", f"click {word.text}"), at)
        return True

    async def take_card(self, sign: Sign) -> None:
        self.p.companion.show("选命运……")
        self.shown = ""
        pressed = await self.press_word(POT)
        self.planned = 0.0
        if not pressed:
            self.learn(self.p.view, self.chart.at)
            if any(math.dist(sign.at, at) <= BESIDE * UNIT for at in self.shunned):
                self.p.note("那不是坩埚，是试炼的入口")
                self.pot, self.pot_tries, self.guarded = None, 0, None
                return
        if not pressed and self.written(POT) is None and self.still_guarded(sign):
            return
        name = pressed and await self.fates.take()
        self.planned = 0.0
        if not name:
            why = "点了坩埚，但没选到牌" if pressed else "坩埚上的字没读到，或者点不到"
            self.p.note(why)
        if name:
            self.chosen.append(name)
            self.valued_at, self.counted_at = self.time(), 0.0
            self.leave_pot(sign)
            return
        self.pot_tries += 1
        if self.pot_tries > TRIES:
            self.leave_pot(sign, "没选成命运")

    def has_opened(self, what: str) -> bool:
        """Whether the window is open that a click on these words brings up."""
        kind = shown(self.p.view.words, self.p.view.size).kind
        if kind or what == WITCH:
            return kind == (INVOKE if what == WITCH else CHOOSE)
        # The button is not always read.
        wide, high = self.p.view.size
        return any(
            letters(word.text) == "fates"
            and abs(word.centre[0] / wide - 0.5) < 0.1
            and word.centre[1] / high < 0.5
            for word in self.p.view.words
        )

    async def late_window(self) -> bool:
        """The window of a cauldron can open after nobody has waited for it any longer. That is no conversation."""
        if not self.fates or not self.has_opened(POT):
            return False
        self.p.note("命运的窗口现在才打开")
        if name := await self.fates.take():
            self.chosen.append(name)
            self.valued_at, self.counted_at = self.time(), 0.0
            # Nobody has to wait there any longer, or to come back.
            if at := (self.guarded.at if self.guarded else self.pot and self.pot[0]):
                self.leave_pot(Sign(at))
        self.planned = 0.0
        return True

    async def hush(self) -> bool:
        return await self.late_window() or await super().hush()

    def helped(self) -> bool:
        """Whether there is somebody who fights for the character."""
        return True

    def accompanied(self) -> bool:
        """Whether that somebody is there at least."""
        return True

    def prepared(self) -> bool:
        """Whether the character is fit for somebody who can kill it in a few seconds."""
        return True

    def may_call(self) -> bool:
        """Whether the boss may come. It is stronger then, and nobody should be alone with it."""
        if self.helped() and self.prepared():
            self.alone_since = None
            return True
        now = self.time()
        if self.alone_since is None:
            self.alone_since = now
            what = "护盾还没满" if self.helped() else "还没链接上佣兵"
            self.p.note(f"{what}，先不召唤命运")
        elif now - self.alone_since > WAITS_FOR_HELP and self.accompanied():
            self.p.note("不再等了，佣兵在，直接召唤")
            return True
        elif now - self.alone_since > WAITS_ALONE:
            self.give_up_witch("一直没看到佣兵，不召唤命运")
        return False

    async def call_witch(self) -> None:
        self.p.companion.show("召唤命运……")
        self.shown = ""
        pressed = await self.press_word(WITCH)
        done = await self.fates.invoke() if pressed else None
        self.planned = 0.0
        if done is not None:
            self.invoked = done
            self.boss_comes()
            return
        self.witch_tries += 1
        why = "点了，但没召唤成" if pressed else "字没读到，或者点不到"
        self.p.note(f"第 {self.witch_tries} 次没能召唤命运：{why}")
        # It is looked for again around there. The character can have been too far away to tell the place.
        self.witch, self.witch_was = None, self.witch
        self.witch_looked.clear()
        if self.witch_tries >= CALLS:
            self.give_up_witch("没能召唤命运")

    def give_up_witch(self, why: str) -> None:
        self.p.note(f"{why}，直接打")
        self.invoked = []
        if self.inside:
            # Those that died before were not the boss.
            self.boss_comes()

    def boss_comes(self) -> None:
        """What changes when the boss is about to fight."""

    async def go_inside(self, sign: Sign) -> None:
        """Goes through the door to the boss, if it is one."""
        p, guide = self.p, self.guide
        p.companion.show("进首领房……")
        self.shown = ""
        await self.rest()
        for tries in range(TRIES + 1):
            await self.read_names()
            word = self.written(ARENA)
            if word is None and tries == 0 and await self.step_aside(sign):
                await self.read_names()
                word = self.written(ARENA)
            if word is None:
                continue
            width, height = p.view.size
            at = word.centre[0] / width, word.centre[1] / height
            p.note("进首领房")
            with guide.names_shown():
                await asyncio.sleep(LABEL_DELAY)
                await p.press_button(Action("click", "", "click arena"), at)
            if await self.passed():
                self.inside = True
                self.nowhere = self.renewed = self.squeezed = 0
                self.unblocked = False
                self.boss_comes()
                return
        name = f"写着 {sign.name}" if sign.name else "没读出名字"
        p.note(f"橙色出口{name}，没进去")
        self.no_doors.append(sign.at)
        self.planned = 0.0

    async def passed(self) -> bool:
        """Waits until the character is behind the door. The small map shows another place then."""
        until = self.time() + THROUGH
        while self.time() < until:
            await asyncio.sleep(TICK)
            self.check_area()
            before = self.chart
            await self.look()
            if self.chart is not before:
                return True
            if self.chart.misfits >= ELSEWHERE:
                self.begin_again("进了首领房")
                return True
        return False

    # ---- At the end

    def fought(self) -> str:
        """What the player is told about all that."""
        said = f"选了 {len(self.chosen)} 张命运。" if self.chosen else ""
        if self.invoked:
            said += f"召唤了：{'、'.join(self.invoked)}。"
        elif self.chosen:
            said += "没召唤成，首领可能还没打。" if self.inside else "没用上。"
        if self.inside:
            return said + "进过首领房了。"
        if self.no_doors:
            said += "首领房没进去。"
        return said
