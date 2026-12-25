"""Putting things from the inventory back into the stash, in the stand-in for the game."""

from __future__ import annotations

import asyncio
import itertools
import re
import sys
from pathlib import Path

import pytest
from companion import broker, exchange, landmarks, panels, stow, trade
from companion.stow import Tip, hear
from companion.wishes import Essences
from gateway.config import Settings
from test_companion_exchange import opened, reader  # noqa: F401
from test_companion_trade import (  # noqa: F401
    HATRED,
    SELL,
    WOE,
    Evening,
    Player,
    game,
    quick,
)
from tests.faustus import CHAOS, DIVINE, FRAME, GAME, Game, cell, draw, jpeg

SCROLLS, PORTAL, BOOTS = ("Scroll of Wisdom", 30), ("Portal Scroll", 14), ("Boots", 1)
BACK = "把混沌石放回仓库。"


@pytest.fixture
def bag(game: Game, monkeypatch: pytest.MonkeyPatch) -> Game:  # noqa: F811
    """An inventory with a few things in it."""
    game.filled = {
        0: (CHAOS, 20),
        1: (CHAOS, 20),
        2: (CHAOS, 13),
        3: (HATRED, 9),
        4: (HATRED, 3),
        5: (DIVINE, 2),
        55: SCROLLS,
        58: PORTAL,
        59: BOOTS,
    }
    monkeypatch.setattr(exchange, "stash_open", game.chest_open)
    monkeypatch.setattr(landmarks, "match_all", lambda jpeg: [])
    monkeypatch.setattr(stow, "tip", game.tip_read)
    monkeypatch.setattr(stow, "grouped", game.grouped)
    return game


class Porter(Player):
    """Says one thing after the other to the part of the companion that puts things away."""

    def __init__(self, game: Game) -> None:  # noqa: F811
        super().__init__(game)
        self.stower = stow.Stower(self.trader, self.shown.append, self.log.append)

    def says(self, words: str) -> str | None:
        return asyncio.run(self.stower.answer(words, GAME[0], self.begin))


# ---- The words


@pytest.mark.parametrize(
    "words, meant",
    [
        ("把混沌石放回仓库。", {"items": (CHAOS,)}),
        ("把混沌石头放回仓库", {"items": (CHAOS,)}),
        ("能不能帮我把背包里换来的混沌石都放到仓库里去", {"items": (CHAOS,)}),
        ("存一下混沌石到仓库", {"items": (CHAOS,)}),
        ("把神圣石和混沌石存进仓库", {"items": (CHAOS, DIVINE)}),
        ("把一百个混沌石放回仓库", {"items": (CHAOS,), "amount": 100}),
        ("把精华放回仓库，留五个", {"kinds": ("精华",), "keep": 5}),
        ("把破空精华收进仓库", {"essences": (Essences(("Deafening",)),)}),
        ("除了憎恨精华，别的精华都放回仓库", {"without": (Essences((), ("Hatred",)),)}),
        ("放回仓库", {}),
        ("把东西都放回仓库", {}),
        ("Put the chaos orbs back into the stash.", {"items": (CHAOS,)}),
        ("Please stash my chaos orbs", {"items": (CHAOS,)}),
        ("Can you put 100 chaos orbs in the stash?", {"amount": 100}),
        ("move all the deafening essences to my stash tab", {"kinds": ("精华",)}),
        ("Stash everything", {}),
        ("put them back into the stash", {}),
    ],
)
def test_what_is_to_be_put_away(words: str, meant: dict) -> None:
    wish = hear(words)
    assert {name: getattr(wish, name) for name in meant} == meant
    assert meant or not (wish.items or wish.kinds)


@pytest.mark.parametrize(
    "words",
    [
        "混沌石放回仓库了吗",
        "别把混沌石放回仓库",
        "把这张地图放进仓库",
        "把这个放回仓库",
        "打开仓库",
        "从仓库里拿一张T16地图",
        "把存在仓库里的混沌石换成神圣石",
        "怎么把东西放进仓库",
        "仓库",
        "Open the stash.",
        "Put this map into the stash",
        "Don't put the chaos orbs into the stash.",
        "Trade the chaos orbs in my stash for divine orbs",
    ],
)
def test_words_about_something_else(words: str) -> None:
    assert hear(words) is None


def test_it_means_what_was_exchanged_last() -> None:
    assert hear("放回仓库", CHAOS).items == (CHAOS,)
    assert hear("Put it back into the stash", CHAOS).items == (CHAOS,)
    assert not hear("把东西都放回仓库", CHAOS).items
    assert not hear("Stash everything", CHAOS).items
    assert hear("把神圣石放回仓库", CHAOS).items == (DIVINE,)


def test_the_guide_has_only_words_that_are_understood() -> None:
    guide = Path(__file__).parents[1] / "docs/COMPANION.md"
    _, _, text = guide.read_text(encoding="utf-8").partition("- **放回仓库：**")
    said = re.findall("“(.+?)”", text.partition("\n- **")[0])
    assert len(said) > 5
    assert all(map(hear, said)), said
    # What the companion says when the inventory is full has to do as well.
    assert hear(re.search("把.*?仓库", broker.FULL)[0])


def test_noise_puts_nothing_away() -> None:
    # The recognizer can read one of these names back when nothing was said.
    for name in Settings().companion_vocabulary.split(","):
        assert hear(name) is None, name


# ---- In the window


@pytest.mark.parametrize("shown", ["world", "exchange", "list", "stash"])
@pytest.mark.parametrize("seen_around", [False, True])
def test_one_kind_is_put_back(bag: Game, shown: str, seen_around: bool) -> None:
    # Wherever the player is, and wherever the game writes what an item is.
    if shown == "stash":
        bag.stash_open = bag.inventory = True
    else:
        bag.shown = shown
    if seen_around:
        bag.tips_stand = stow.AROUND
    porter, before = Porter(bag), dict(bag.filled)
    assert porter.says(BACK) == "放回仓库了：3 格混沌石。", "\n".join(porter.log)
    assert bag.stored == {CHAOS: 53} and porter.begun == 1
    assert bag.filled == {cell: before[cell] for cell in before if cell > 2}
    assert bag.stash_open and bag.shown == "world"


def test_everything_but_the_scrolls_is_put_back(bag: Game) -> None:
    said = Porter(bag).says("把所有东西放回仓库")
    assert said == "放回仓库了：3 格混沌石、2 格憎恨之破空精华、1 格神圣石。"
    # Nobody has said that the player does not wear the boots.
    assert set(bag.filled.values()) == {SCROLLS, PORTAL, BOOTS}


def test_what_the_last_orders_have_brought_is_put_back(bag: Game) -> None:
    bag.filled = {0: (WOE, 3), 59: PORTAL}
    porter = Porter(bag)
    sold = asyncio.run(porter.trader.answer("直接" + SELL, GAME[0], porter.begin))
    assert trade.STASH_IT in sold and hear(trade.STASH_IT.split("”")[0][2:])
    assert porter.says("放回仓库") == "放回仓库了：5 格混沌石。"
    assert bag.stored == bag.bag == {CHAOS: 74}
    assert set(bag.filled.values()) == {PORTAL}


@pytest.mark.parametrize("shown", ["world", "exchange", "stash"])
def test_what_hangs_on_the_pointer_is_not_lost(bag: Game, shown: str) -> None:
    # The list did not open in the real game, because a stack hung on the pointer.
    if shown == "stash":
        bag.stash_open = bag.inventory = True
    else:
        bag.shown = shown
    bag.carried = CHAOS, 20
    assert Porter(bag).says(BACK) == "放回仓库了：4 格混沌石。"
    assert bag.stored == {CHAOS: 73} and not bag.carried


def test_only_as_much_as_was_said(bag: Game) -> None:
    assert Porter(bag).says("把四十个混沌石放回仓库") == "放回仓库了：2 格混沌石。"
    assert bag.stored == {CHAOS: 40}
    assert (
        Porter(bag).says("把精华放回仓库，留五个") == "放回仓库了：1 格憎恨之破空精华。"
    )
    assert bag.stored[HATRED] == 3


def test_a_click_that_is_lost_is_tried_again(bag: Game) -> None:
    bag.deaf = 1
    assert Porter(bag).says(BACK) == "放回仓库了：3 格混沌石。"


def test_a_page_that_does_not_take_it(bag: Game) -> None:
    bag.stash_takes = False
    before = dict(bag.filled)
    porter = Porter(bag)
    assert porter.says(BACK) == stow.FULL.format(name="混沌石")
    assert bag.filled == before and any("最后的画面" in line for line in porter.log)


def test_what_is_not_there_and_what_nobody_knows(bag: Game) -> None:
    said = Porter(bag).says("把崇高石放回仓库")
    assert said == "背包里没看到崇高石。有 1 格东西我看不出是什么。"
    assert not bag.stored


def test_without_a_stash(bag: Game) -> None:
    bag.stash_named = False
    assert Porter(bag).says(BACK) == stow.NO_STASH
    assert not bag.stored


def test_a_misread_letter_does_not_matter(bag: Game) -> None:
    bag.misread = 1.0
    assert Porter(bag).says(BACK) == "放回仓库了：3 格混沌石。"


def test_the_companion_does_it_without_the_model(
    bag: Game, quick: None, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    async def play() -> None:
        evening = Evening(bag, "点了几次都没有变化。")
        # The words from the real evening.
        for words in ("把混沌石放回仓库。", "Stash the chaos orbs."):
            bag.filled[10] = CHAOS, 20
            said = await evening.ask(words)
            assert said.startswith(trade.START + "放回仓库了：")
        assert not evening.asked
        # What no rule knows is still for the model.
        await evening.ask("把这个放回仓库")
        assert evening.asked

    asyncio.run(play())


def test_a_whole_evening_in_english(
    bag: Game, quick: None, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    async def play() -> None:
        bag.filled = {}
        evening = Evening(bag, "The model does not have to help.")
        plan = await evening.ask("Exchange my deafening essences for chaos orbs.")
        assert trade.CONFIRM in plan and "憎恨" in plan and "悲痛" in plan
        plan = await evening.ask("Leave out the woe ones.")
        assert trade.CONFIRM in plan and "憎恨" in plan and "悲痛" not in plan
        assert not bag.placed
        said = await evening.ask("Yes, sell them.")
        assert "换好了，1 单至少换到 30 个混沌石" in said
        assert said.endswith("说“放回仓库”我就去放。")
        assert bag.placed == [(HATRED, 12, CHAOS, 30)]
        said = await evening.ask("Put them back into the stash.")
        assert "放回仓库了：2 格混沌石。" in said
        assert not bag.filled and bag.stored == {CHAOS: 30}
        assert not evening.asked

    asyncio.run(play())


# ---- With drawn pictures


def packed(**things: tuple[str, int]) -> Game:
    """The open stash, with these things in the cells of the inventory."""
    game = Game()  # noqa: F811
    game.stash_open = game.inventory = True
    game.filled = {
        int(cell.removeprefix("at")): thing for cell, thing in things.items()
    }
    return game


def test_the_same_icons_are_found_together() -> None:
    pytest.importorskip("numpy")
    things = [(CHAOS, 20), (CHAOS, 7), (HATRED, 9), (DIVINE, 1), (WOE, 4), BOOTS]
    game = packed()  # noqa: F811
    # They lie anywhere, so that they are not all on whole pixels.
    game.filled = {3 * number: things[number * 7 % 6] for number in range(20)}
    game.pointer = (0.0, 0.0)
    image = draw(game.snapshot())
    bag = panels.read(jpeg(image), FRAME[3], trade.ASIDE)  # noqa: F811
    assert len(bag.bag) == 20 and len(bag.bag_free) == 40
    groups = stow.grouped(image, bag.bag, bag.bag_cell)
    names = [
        {
            game.filled[place][0]
            for place in game.filled
            for at in group
            if near(place, at)
        }
        for group in groups
    ]
    # Not one group has two kinds in it. That a kind is in two groups only costs one more look.
    assert set(map(len, names)) == {1} and len(groups) <= 7
    assert [len(group) for group in groups] == sorted(map(len, groups), reverse=True)


def test_a_free_cell_for_what_hangs_on_the_pointer() -> None:
    game = packed()  # noqa: F811
    game.filled = {place: (CHAOS, 20) for place in range(30)}
    for carried in ((), (HATRED, 9)):
        game.pointer, game.carried = (0.0, 0.0), carried
        bag = panels.read(
            jpeg(draw(game.snapshot())), FRAME[3], trade.ASIDE
        )  # noqa: F811
        at = bag.roomiest()
        # None of the eight around it is filled.
        place = next(number for number in range(60) if near(number, at))
        assert 7 <= place // 5 <= 10 and 1 <= place % 5 <= 3
        game.pointer = game.seen_from_the_middle(at)
        bag = panels.read(
            jpeg(draw(game.snapshot())), FRAME[3], trade.ASIDE
        )  # noqa: F811
        assert bool(bag.item(at)) == bool(carried)


def near(place: int, at: tuple[float, float]) -> bool:
    return max(abs(a - b) for a, b in zip(cell(place), at, strict=True)) < 0.005


@pytest.mark.parametrize("thing", [(CHAOS, 20), (HATRED, 7), SCROLLS, BOOTS])
def test_descriptions_are_read(
    reader: None, thing: tuple[str, int]
) -> None:  # noqa: F811
    # In the first, the middle and the last column, at the top and at the bottom.
    for place in (0, 4, 27, 55, 59):
        game = packed(**{f"at{place}": thing, "at30": (WOE, 3)})  # noqa: F811
        game.pointer = game.seen_from_the_middle(cell(place))
        image = draw(game.snapshot())
        expected = None if thing is BOOTS else Tip(*thing)
        assert stow.tip(image, cell(place)) == expected, place
        # Nothing is said about an empty cell.
        game.pointer = game.seen_from_the_middle(cell(place + 1 if place < 59 else 1))
        assert (
            stow.tip(draw(game.snapshot()), cell(place + 1 if place < 59 else 1))
            is None
        )


@pytest.mark.parametrize("shown", ["exchange", "world"])
def test_the_whole_way_is_read_from_the_screen(
    reader: None, monkeypatch: pytest.MonkeyPatch, tmp_path, shown: str  # noqa: F811
) -> None:
    """From an open exchange with a stack on the pointer to the stash, with nothing but pictures to go by."""
    game = opened()  # noqa: F811
    game.shown, game.drawn, game.carried = shown, True, (CHAOS, 20)
    game.filled = {
        0: (CHAOS, 20),
        1: (HATRED, 9),
        2: (CHAOS, 13),
        55: SCROLLS,
        59: BOOTS,
    }
    monkeypatch.setitem(sys.modules, "Quartz", game)
    for module in (landmarks, trade):
        monkeypatch.setattr(module, "FOLDER", tmp_path / module.__name__)
    porter = Porter(game)
    said = porter.says(BACK)
    assert said == "放回仓库了：3 格混沌石。", "\n".join(porter.log)
    assert game.stored == {CHAOS: 53} and not (
        game.carried or game.lost or game.dropped
    )
    assert set(game.filled.values()) == {(HATRED, 9), SCROLLS, BOOTS}
