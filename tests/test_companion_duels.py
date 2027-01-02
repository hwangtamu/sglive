"""Mercenaries who are challenged for what is in their rucksack."""

import asyncio
import math
from collections import Counter
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("cv2")

from companion import chart, clearing, duels, loot, wander  # noqa: E402
from companion.duels import Thing, Window, plate, shown, told  # noqa: E402
from companion.fates import Reward  # noqa: E402
from companion.loot import Drop  # noqa: E402
from companion.ocr import Word  # noqa: E402
from tests.battle import Battle, Monster  # noqa: E402
from tests.hideout import eyes, plugged_in  # noqa: E402
from tests.test_companion_clearing import FIELD, MAP, NoLoot  # noqa: E402
from tests.test_companion_clearing import clear as clear_with  # noqa: E402
from tests.wilds import CELL, Land, _coin, _heap  # noqa: E402

SIZE = 2560, 1440


def words(*those: tuple[str, float, float]) -> list[Word]:
    wide, high = SIZE
    return [
        Word(text, x * wide - 5, y * high - 5, x * wide + 5, y * high + 5)
        for text, x, y in those
    ]


OPEN = (
    ("Somebody, the Untested", 0.494, 0.079),
    ("Wager: 3,302", 0.397, 0.201),
    ("HIRE", 0.589, 0.820),
    ("REMATCH", 0.475, 0.820),
)


@pytest.fixture
def field(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Battle:
    game = plugged_in(Battle({MAP: Land("Strand", FIELD)}, MAP), monkeypatch, tmp_path)
    for module in (wander, clearing):
        monkeypatch.setattr(module, "clock", game.clock)
    monkeypatch.setattr(clearing, "LINKS", 0.4)
    monkeypatch.setattr(clearing, "LINK_AGAIN", 0.1)
    monkeypatch.setattr(clearing, "ARRIVES", 0.5)
    eyes(game, monkeypatch)
    monkeypatch.setattr(duels.ocr, "read", game.read)
    game.rival = there(game, 4, 3)
    return game


def there(game: Battle, x: float, y: float):
    first = game.land.spots["S"]
    return first[0] + x * CELL, first[1] + y * CELL


def test_a_mercenary_is_beaten_for_the_best_thing(field: Battle) -> None:
    played = clear_with(field, "清图", NoLoot())
    assert field.chosen == "Abyss Thread" and field.beaten_at > 0
    assert not field.regretted and not field.offer
    assert "和 1 个佣兵决斗（ABYSS THREAD），确认赢了 1 场" in played.said


class Scattered(NoLoot):
    """What the mercenary has dropped. Monsters come after the first of it was picked up. For a while after the fight
    with them nothing can be read, and what lies there can only be seen from close by.
    """

    def __init__(self, game: Battle) -> None:
        super().__init__()
        self.game, self.just, self.lies = game, Counter(), None
        self.fought, self.dark_until = False, 0.0
        self.names = ["Orb of Scouring", "Orb of Alchemy", "Abyss Thread"]
        self.picked: list[str] = []

    async def look(self, hands, taste) -> list[Drop]:
        game = self.game
        if game.beaten_at < 0 or game.monsters:
            return []
        if self.fought:
            self.fought, self.dark_until = False, game.clock() + 2.7
        if game.clock() < self.dark_until:
            return []
        self.lies = self.lies or game.place
        near = game.off(self.lies) < 0.35 * chart.UNIT
        label = SimpleNamespace(at=(0.5, 0.51))
        return [Drop(label, loot.CURRENCY, name) for name in self.names if near]

    async def clear(self, taste) -> str:
        self.just = Counter()
        name = self.names.pop(0)
        self.just[loot.CURRENCY, name] = 1
        self.picked.append(name)
        if len(self.picked) == 1:
            x, y = self.lies
            self.game.monsters.append(Monster((x + 0.45 * chart.UNIT, y), life=0.8))
            self.fought = True
            await asyncio.sleep(5)
        return loot.PICKED.format(what=f"1 个 {name}")


def test_all_of_the_rucksack_is_picked_up(field: Battle) -> None:
    """Even if monsters come in between, and something else of value is close."""
    field.shrines = {there(field, 5.5, 3): "Resistance Shrine"}
    looter = Scattered(field)
    clear_with(field, "清图", looter)
    assert len(looter.picked) == 3 and field.killed == 2


def test_nobody_waits_for_what_is_not_there(field: Battle, capsys) -> None:
    clear_with(field, "清图", NoLoot())
    assert "没捡到：ORB OF SCOURING" in capsys.readouterr().out


def test_the_boss_waits_until_the_mercenary_is_found(field: Battle) -> None:
    """All fates are chosen and the door is known, but the player has made sure that there is a mercenary."""
    plan = """
    S......
    .......
     ..B...
     .......................
     .......................
    """
    lines = "\n".join(line[4:] for line in plan.split("\n"))
    land = Land("Strand", lines, B=("ARENA", "arena"))
    field.lands["arena"] = Land("Strand", "\nS....\n.....\n")
    field.land = field.lands[MAP] = land
    field.place = land.spots["S"]
    land.uncover(field.place)
    field.pots = {there(field, 3, 1): [("Rot", (Reward("Threads"),))]}
    field.cauldrons, field.rival = 1, there(field, 15, 3)
    clear_with(field, "清图", NoLoot())
    assert field.chosen and field.land is field.lands["arena"]


def test_monsters_around_the_mercenary_are_killed_first(field: Battle) -> None:
    field.monsters += [Monster(there(field, 4.5, 3.3), life=0.8)]
    clear_with(field, "清图", NoLoot())
    assert field.killed == 2 and field.beaten_at > 0


@pytest.mark.parametrize(
    "said",
    ["清图，别打佣兵", "清图，不挑战佣兵", "clear the map without the mercenaries"],
)
def test_the_player_can_leave_them_alone(field: Battle, said: str) -> None:
    clear_with(field, said, NoLoot())
    assert field.chosen is None and field.rival and not field.regretted


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"gold": 100}, "金币可能不够"),
        ({"wager": "33,302"}, "太高或者没读准"),
        ({"rucksack": []}, "一样也没读出来"),
    ],
)
def test_without_a_fight_the_window_is_closed(
    field: Battle, change: dict, why: str, capsys
) -> None:
    vars(field).update(change)
    played = clear_with(field, "清图", NoLoot())
    assert field.chosen is None and not field.offer and not field.regretted
    assert "还有 1 个佣兵没挑战成" in played.said
    assert why in capsys.readouterr().out


def test_nobody_is_challenged_without_the_link() -> None:
    left, opened = [], []

    async def open_window(sign) -> Window:
        opened.append(sign)
        return Window()

    work = SimpleNamespace(
        halt=lambda: None,
        time=lambda: work.now,
        well=lambda: True,
        pass_mercenary=lambda sign, why, later=False: left.append(why),
        open_window=open_window,
        p=None,
        waits_since=None,
        linked=False,
        accompanied=lambda: False,
        now=100.0,
    )
    asyncio.run(duels.Duels.challenge(work, None))
    assert not left and not opened
    work.now += duels.RESTS_UNLINKED + 1
    asyncio.run(duels.Duels.challenge(work, None))
    assert len(left) == 1 and not opened


def test_a_window_that_opens_late_is_used(field: Battle, monkeypatch) -> None:
    monkeypatch.setattr(duels, "OPENS", 0.3)
    monkeypatch.setattr(duels, "TRIES", 1)
    advance, opens = field.advance, []

    def late() -> None:
        here = field.place
        advance()
        if field.offer:
            # Nobody walks behind an open window.
            field.place = here
        if field.offer == "open" and not opens:
            field.offer = ""
            opens.append(field.clock() + 0.8)
        elif opens and opens[0] and field.clock() > opens[0]:
            field.offer, opens[0] = "open", 0.0

    field.advance = late
    played = clear_with(field, "清图", NoLoot())
    assert field.chosen == "Abyss Thread" and field.beaten_at > 0
    assert "没挑战成" not in played.said


@pytest.mark.parametrize(
    "near, fit, agreed", [(True, True, 1), (True, False, 0), (False, True, 0)]
)
def test_who_opens_a_window_is_challenged_or_walked_around(
    near: bool, fit: bool, agreed: int
) -> None:
    """With somebody who was done with, each step that began on them opened the window again."""
    done, closed = [], []

    async def agree(window, sign) -> str:
        done.append(sign)
        return ""

    async def close_window() -> None:
        closed.append(True)

    work = SimpleNamespace(
        p=SimpleNamespace(
            view=SimpleNamespace(
                words=words(*OPEN, ("TAKE ITEM", 0.402, 0.82)), size=SIZE
            ),
            note=lambda text: None,
        ),
        answered=[],
        clicked=(7.0, 7.0),
        halt=lambda: None,
        theirs=lambda: chart.Sign((5.0, 5.0)) if near else None,
        mercenaries=True,
        duel=None,
        time=lambda: 100.0,
        fit_at=97.0 if fit else 60.0,
        unopened=[],
        agree=agree,
        close_window=close_window,
    )
    assert asyncio.run(duels.Duels.late_window(work))
    assert len(done) == agreed and len(closed) == 1 - agreed
    assert work.answered == [(7.0, 7.0)]


def test_other_golden_signs_are_no_mercenaries(field: Battle) -> None:
    field.rival, field.heap = None, there(field, 4, 3)
    played = clear_with(field, "清图", NoLoot())
    assert "佣兵没挑战成" not in played.said and "决斗（" not in played.said


def test_the_sign_is_told_from_others() -> None:
    square = np.full((chart.SIDE, chart.SIDE, 3), (14, 20, 36), np.uint8)
    _coin(square, 120, 150)
    _heap(square, 260, 150)
    (found,) = chart.read(square).signs[chart.MERCENARY]
    assert math.dist(found, (120, 150)) < 2


def test_the_window_is_read() -> None:
    now = shown(words(*OPEN, ("TAKE ITEM", 0.402, 0.820)), SIZE)
    assert now == Window(pytest.approx((0.402, 0.82)), False, 3302)
    now = shown(words(*OPEN, ("CANCEL", 0.403, 0.820)), SIZE)
    assert now.chooses
    # The same word elsewhere is no such window.
    assert shown(words(("CANCEL", 0.403, 0.820)), SIZE).button is None


def test_the_name_tells_where_somebody_stands() -> None:
    those = words(
        ("Somebody, the Untested", 0.538, 0.189),
        ("Ripper", 0.539, 0.222),
        ("CHEST", 0.55, 0.3),
        ("Exile, the Lost", 0.45, 0.3),
    )
    assert plate(those, SIZE, (0.54, 0.23)) == pytest.approx((0.538, 0.284), abs=0.002)
    assert plate(those, SIZE, (0.9, 0.7)) is None


def test_most_have_a_name_and_no_title() -> None:
    those = words(
        ("Some Body", 0.464, 0.266),
        ("Swiftblade", 0.464, 0.297),
        # What lies there, and what somebody says.
        ("GOLD RING", 0.5, 0.36),
        ("IRON HAT", 0.5, 0.39),
        ("Pure ecstasy", 0.45, 0.40),
        ("oh wow thats different", 0.45, 0.43),
        ("Find Him", 0.52, 0.30),
        ("Quadrants", 0.54, 0.33),
    )
    assert plate(those, SIZE, (0.47, 0.3)) == pytest.approx((0.464, 0.361), abs=0.002)
    assert plate(those[2:], SIZE, (0.47, 0.3)) is None
    assert plate(those[:1], SIZE, (0.47, 0.3)) is None


def test_a_mercenary_without_a_title_is_challenged(field: Battle) -> None:
    field.names = "Some Body", "Swiftblade"
    clear_with(field, "清图", NoLoot())
    assert field.chosen == "Abyss Thread" and field.beaten_at > 0


def test_what_the_game_says_about_a_thing() -> None:
    before = words(("Should Recruit", 0.58, 0.2), ("22", 0.59, 0.4))
    now = before + words(
        ("ORB OF ALCHEMY", 0.62, 0.26), ("STACK SIZE: 3/20", 0.62, 0.3)
    )
    assert told(now, before, (0, 0)) == Thing((0, 0), "ORB OF ALCHEMY", 3)
    assert told(before, before, (0, 0)) is None
    # What the player has to do is written at the side, and can be read differently each time.
    aside = words(("EXPLORI", 0.8, 0.284))
    assert told(now + aside, before, (0, 0)).name == "ORB OF ALCHEMY"
    assert told([*aside, now[-1]], before, (0, 0)) is None


def test_what_is_worth_the_most() -> None:
    those = [
        Thing((0, 0), name, many)
        for name, many in (
            ("ORB OF SCOURING", 5),
            ("SCROLL OF WISDOM", 40),
            ("DIVINE ORB", 1),
            ("CHAOS ORB", 9),
        )
    ]
    assert max(those, key=lambda one: one.worth).name == "DIVINE ORB"
