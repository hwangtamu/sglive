"""Putting things from the inventory back into the stash, in the stand-in for the game."""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import pytest
from companion import (
    broker,
    control,
    desk,
    exchange,
    icons,
    landmarks,
    panels,
    stow,
    trade,
)
from companion.icons import Icons, Known
from companion.ocr import Word
from companion.stow import Tip, hear
from companion.wishes import Essences
from gateway.config import Settings
from PIL import Image, ImageDraw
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
from tests import faustus
from tests.faustus import (
    LEFT_ALT,
    CHAOS,
    DIVINE,
    FRAME,
    GAME,
    Game,
    Listing,
    cell,
    cut_out,
    draw,
    jpeg,
)

pytest.importorskip("cv2")

SCROLLS, PORTAL, BOOTS = ("Scroll of Wisdom", 30), ("Portal Scroll", 14), ("Boots", 1)
BACK = "把混沌石放回仓库。"


@pytest.fixture(autouse=True)
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Where the icons are kept."""
    monkeypatch.setattr(icons, "FOLDER", tmp_path / "icons")
    monkeypatch.setattr(stow, "UNREAD", tmp_path / "unread")
    return tmp_path / "icons"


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
        # It knows the icons that somebody else has seen.
        self.stower = stow.Stower(
            self.trader, self.shown.append, self.log.append, Icons()
        )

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
        # Maps do not stack, and ctrl and a click put them away whichever page is open.
        ("把 T6 地图放回仓库", {"items": ("Map (Tier 6)",)}),
        ("把六级地图放回仓库", {"items": ("Map (Tier 6)",)}),
        ("把十张 T6 地图放回仓库", {"items": ("Map (Tier 6)",), "amount": 10}),
        ("把地图放回仓库", {"kinds": ("地图",)}),
        ("把背包里的地图放进仓库", {"kinds": ("地图",)}),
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
    "words, items",
    [
        # The first two are from a real evening.
        ("收取混沌石，并放回仓库", (CHAOS,)),
        ("交易行里得到的混沌石也放回仓库", (CHAOS,)),
        ("把浮士德那里换好的混沌石放回仓库", (CHAOS,)),
        ("去浮士德那里把混沌石收回来，放进仓库", (CHAOS,)),
        ("领一下成交的订单，把神圣石存进仓库", (DIVINE,)),
        ("收一下浮士德那里换好的，然后放回仓库", ()),
        ("收货，然后都放回仓库", ()),
        ("Collect my chaos orbs from Faustus and stash them", (CHAOS,)),
        ("collect the orders, then put the divine orbs into my stash", (DIVINE,)),
        ("Collect everything from the exchange and put it into the stash", ()),
    ],
)
def test_it_has_to_be_collected_first(words: str, items: tuple[str, ...]) -> None:
    wish = hear(words, HATRED)
    assert wish.what == "collect" and wish.items == items and not wish.kinds


@pytest.mark.parametrize("words", ["把刚换来的混沌石放回仓库", "把混沌石收进仓库"])
def test_it_is_already_in_the_inventory(words: str) -> None:
    assert hear(words).what != "collect" and hear(words).items == (CHAOS,)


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
        "把值钱的放回仓库",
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


def test_maps_of_the_tier_that_is_said_are_put_back(bag: Game) -> None:
    bag.filled |= {
        10: ("Map (Tier 6)", 1),
        11: ("Map (Tier 6)", 1),
        12: ("Map (Tier 7)", 1),
    }
    porter = Porter(bag)
    assert porter.says("把 T6 地图放回仓库") == "放回仓库了：2 格T6 地图。", "\n".join(
        porter.log
    )
    assert bag.stored == {"Map (Tier 6)": 2}
    assert bag.filled[12] == ("Map (Tier 7)", 1) and bag.filled[0] == (CHAOS, 20)


def test_maps_do_not_stack_and_are_still_chosen() -> None:
    # What the description of a map says, and what is known of its icon then.
    kinds = [icons.Kind(None, [(0.1, 0.1), (0.2, 0.1)]), icons.Kind(None, [(0.3, 0.1)])]
    names = [Known("Map (Tier 6)", stacks=False), Known("Boots", stacks=False)]
    assert stow._chosen(hear("把地图放回仓库"), kinds, names) == {
        "Map (Tier 6)": [(0.1, 0.1), (0.2, 0.1)]
    }
    assert stow._chosen(hear("把 T7 地图放回仓库"), kinds, names) == {}


def test_everything_does_not_mean_the_maps() -> None:
    """They can be ready to be opened."""
    kinds = [icons.Kind(None, [(0.1, 0.1)]), icons.Kind(None, [(0.3, 0.1)])]
    names = [Known("Map (Tier 6)", stacks=False), Known(CHAOS)]
    chosen = stow._chosen(hear("把所有东西放回仓库"), kinds, names)
    assert chosen == {CHAOS: [(0.3, 0.1)]}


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
def test_it_is_collected_and_put_away(bag: Game, shown: str) -> None:
    if shown == "stash":
        bag.stash_open = bag.inventory = True
    else:
        bag.shown = shown
    done = Listing(CHAOS, HATRED, 25, 0, 25, give=10)
    bag.orders = [done, Listing(DIVINE, HATRED, 1, 80)]
    said = Porter(bag).says("收取混沌石，并放回仓库")
    assert (
        said == "从浮士德那里收了 1 单。还有 1 单挂着等人买。放回仓库了：5 格混沌石。"
    )
    assert bag.stored == {CHAOS: 53 + 25} and len(bag.orders) == 1
    # What was brought before is put away even if there is nothing to be collected.
    bag.filled[0] = CHAOS, 5
    said = Porter(bag).says("交易行里得到的混沌石也放回仓库")
    assert said.startswith("浮士德那里没有换好的订单。") and "1 格混沌石" in said


def test_what_was_collected_is_told_if_the_stash_is_full(bag: Game) -> None:
    bag.orders = [Listing(CHAOS, HATRED, 25, 0, 25, give=10)]
    bag.stash_takes = False
    said = Porter(bag).says("收取混沌石，并放回仓库")
    assert said == "从浮士德那里收了 1 单。" + stow.FULL.format(name="混沌石")


@pytest.fixture
def looked(bag: Game, monkeypatch: pytest.MonkeyPatch) -> list[str]:  # noqa: F811
    """What the pointer was put on to read about it."""
    looked: list[str] = []

    def tip(*args) -> Tip | None:
        if bag.seen.tip:
            looked.append(bag.seen.tip[1])
        return bag.tip_read(*args)

    monkeypatch.setattr(stow, "tip", tip)
    return looked


def test_everything_is_read_only_once(
    bag: Game, looked: list[str], folder: Path  # noqa: F811
) -> None:
    assert Porter(bag).says(BACK) == "放回仓库了：3 格混沌石。"
    # Everything is read, whether it is wanted or not, and the boots are what needs a second look.
    names = CHAOS, HATRED, DIVINE, SCROLLS[0], PORTAL[0]
    assert sorted(set(looked)) == sorted((*names, BOOTS[0]))
    assert [name for name in looked if name != BOOTS[0]] == list(names)
    files = {f"{name}.png" for name in (*names, "unnamed")}
    assert {path.name for path in folder.iterdir()} == files

    looked.clear()
    bag.filled |= {0: (CHAOS, 3), 7: (DIVINE, 9), 9: (CHAOS, 20), 21: BOOTS}
    porter = Porter(bag)
    said = porter.says("把东西都放回仓库")
    assert said == "放回仓库了：2 格憎恨之破空精华、2 格神圣石、2 格混沌石。"
    assert not looked and "认出 6 种，新读了 0 种" in "".join(porter.log)
    # One thing that is new is the only one that is read.
    bag.filled[30] = WOE, 4
    assert Porter(bag).says("放回仓库") == "放回仓库了：1 格悲痛之破空精华。"
    assert looked == [WOE]


def test_what_was_read_wrongly_can_be_read_again(bag: Game, looked: list[str]) -> None:
    kept = Icons()
    kept.learn(cut_out(CHAOS), Known("Orb of Alchemy"))
    kept.learn(cut_out(HATRED), Known("", stacks=False))
    porter = Porter(bag)
    wrong = "背包里没看到混沌石。" + stow.ONCE_MORE
    assert porter.says(BACK) == wrong and CHAOS not in looked
    # Another request changes nothing.
    assert porter.says("把神圣石放回仓库") == "放回仓库了：1 格神圣石。"
    assert porter.says(BACK) == wrong and CHAOS not in looked
    assert porter.says(BACK) == "放回仓库了：3 格混沌石。"
    # The essences have been read again as well.
    looked.clear()
    assert porter.says("把精华放回仓库") == "放回仓库了：2 格憎恨之破空精华。"
    assert not looked


def test_a_description_that_stands_there_anyway(
    bag: Game, monkeypatch: pytest.MonkeyPatch, folder: Path  # noqa: F811
) -> None:
    # Something behind the inventory looks like the description of a thing that nobody can have twice.
    monkeypatch.setattr(stow, "tip", lambda *args: bag.tip_read(*args) or stow.NO_STACK)
    bag.filled = {0: BOOTS, 1: (CHAOS, 20)}
    assert Porter(bag).says("放回仓库") == "放回仓库了：1 格混沌石。"
    assert [path.name for path in folder.iterdir()] == ["Chaos Orb.png"]


def test_everything_moves_in_one_go(bag: Game) -> None:
    bag.filled = dict.fromkeys(range(40), (CHAOS, 20))
    bag.filled |= dict.fromkeys(range(40, 50), (DIVINE, 1))
    Porter(bag).says("把神圣石放回仓库")
    looks = bag.captures
    assert Porter(bag).says("放回仓库") == "放回仓库了：40 格混沌石。"
    # A picture after every click would take a minute.
    assert bag.captures - looks <= 10 and not bag.held
    assert bag.stored == {CHAOS: 800, DIVINE: 10}


def test_a_kind_that_the_stash_does_not_take(
    bag: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The page for essences takes nothing else, and then not all of them have room.
    click = bag.click_cell

    def some(index: int, right: bool, ctrl: bool) -> None:
        if bag.filled.get(index, ("",))[0] == HATRED and index != 4:
            click(index, right, ctrl)

    monkeypatch.setattr(bag, "click_cell", some)
    assert Porter(bag).says("放回仓库") == "放回仓库了：1 格憎恨之破空精华。" + (
        stow.LEFT.format(cells=5, names="混沌石、憎恨之破空精华、神圣石")
    )
    assert bag.stored == {HATRED: 9}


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


def freed(game: Game) -> list[str]:  # noqa: F811
    """What Windows does when a key that somebody has left down is let go of."""
    held = [name for name in ("alt",) if LEFT_ALT in game.held]
    game.held.discard(LEFT_ALT)
    return held


@pytest.mark.parametrize("open_before", [True, False])
def test_an_open_chat_is_emptied_and_closed(
    bag: Game, monkeypatch: pytest.MonkeyPatch, open_before: bool
) -> None:
    # A program that was ended has left the key down. A click with ctrl then writes into the chat.
    monkeypatch.setattr(control, "release_left_over", lambda: freed(bag))
    bag.held.add(LEFT_ALT)
    bag.chat = "Tabula Rasa" if open_before else None
    porter = Porter(bag)
    assert porter.says(BACK) == "放回仓库了：3 格混沌石。"
    assert bag.chat is None and bag.stored == {CHAOS: 53}
    assert any("alt" in line for line in porter.log)


def test_a_chat_that_cannot_be_closed(bag: Game) -> None:
    bag.chat, bag.chat_stays = "Tabula Rasa", True
    before = dict(bag.filled)
    assert Porter(bag).says(BACK) == trade.CHAT_OPEN
    # Nothing is left in it that could be sent.
    assert bag.chat == "" and bag.filled == before


def test_a_page_that_does_not_take_it(bag: Game) -> None:
    bag.stash_takes = False
    before = dict(bag.filled)
    porter = Porter(bag)
    assert porter.says(BACK) == stow.FULL.format(name="混沌石")
    assert bag.filled == before and any("最后的画面" in line for line in porter.log)


def test_what_is_not_there_and_what_nobody_knows(
    bag: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = Porter(bag).says("把崇高石放回仓库")
    assert said == "背包里没看到崇高石。"
    monkeypatch.setattr(stow, "tip", lambda *_: None)
    bag.filled[11] = "Mirror of Kalandra", 1
    said = Porter(bag).says("把崇高石放回仓库")
    assert said == f"背包里没看到崇高石。有 1 格东西我看不出是什么。{stow.ONCE_MORE}"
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
    kinds = icons.grouped(image, bag.bag, bag.bag_cell)
    names = [
        {game.filled[p][0] for p in game.filled for at in kind.cells if near(p, at)}
        for kind in kinds
    ]
    # Every kind is found once, whatever number stands on it.
    assert set(map(len, names)) == {1} and len(kinds) == 5
    sizes = [len(kind.cells) for kind in kinds]
    assert sizes == sorted(sizes, reverse=True) and sum(sizes) == 20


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


def test_a_large_thing_goes_into_the_middle_of_the_free_block() -> None:
    """With its middle on a cell beside a map, it was swapped for that map, again and again."""
    free = {(3, 1), (4, 1), (3, 2), (4, 2)}
    cells = {
        (x, y): (0.7 + 0.03 * x, 0.6 + 0.05 * y) for x in range(12) for y in range(5)
    }

    def room(free: set[tuple[int, int]]) -> tuple[float, float]:
        return panels.Panels(
            bag=[at for one, at in cells.items() if one not in free],
            bag_free=[at for one, at in cells.items() if one in free],
            bag_cell=(0.03, 0.05),
        ).room()

    assert room(free) == pytest.approx((0.7 + 0.03 * 3.5, 0.6 + 0.05 * 1.5))
    # One free cell is enough for a small thing.
    assert room({(7, 4)}) == pytest.approx(cells[7, 4])
    # Where all around is free, a cell will do.
    assert any(room(set(cells)) == pytest.approx(at) for at in cells.values())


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
        expected = stow.NO_STACK if thing is BOOTS else Tip(*thing)
        assert stow.tip(image, cell(place)) == expected, place
        # Nothing is said about an empty cell.
        game.pointer = game.seen_from_the_middle(cell(place + 1 if place < 59 else 1))
        assert (
            stow.tip(draw(game.snapshot()), cell(place + 1 if place < 59 else 1))
            is None
        )


@pytest.mark.parametrize("tier", ["MAP (TIER 7)", "MAP|(TIER 7)", "MAP (TIER 16)"])
def test_the_size_of_a_pack_is_no_stack(
    monkeypatch: pytest.MonkeyPatch, tier: str
) -> None:
    """A rare map says "Monster Pack Size: +23%", which looks like "Stack Size: 13/20"."""
    image = Image.new("RGB", (1920, 1080))
    lines = [
        "PALE HARVEST",
        tier,
        "MONSTER LEVEL: 74",
        "ATLAS DROPS: +61%",
        "MONSTER PACK SIZE: +23%",
        "MONSTERS DEAL 74% EXTRA PHYSICAL DAMAGE AS FIRE",
    ]
    words = []
    for number, line in enumerate(lines):
        parts, y = line.split("|"), 300 + 26 * number
        x = 1500 - 5 * len(line)
        for part in parts:
            words.append(Word(part, x, y, x + 10 * len(part), y + 20))
            x += 10 * len(part) + 6
    monkeypatch.setattr(stow, "scan", lambda *args: words)
    number = re.search(r"\d+", tier)[0]
    known = Tip(f"Map (Tier {number})", 0, stacks=False)
    for where in (stow.ABOVE, stow.AROUND):
        assert stow.tip(image, (1500 / 1920, 0.5), where) == known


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


# ---- Cleaning the inventory up


@pytest.mark.parametrize(
    "words", ["清理背包", "整理一下背包", "帮我清背包", "clean my inventory"]
)
def test_cleaning_the_inventory_is_understood(words: str) -> None:
    assert hear(words).what == "clean"


@pytest.mark.parametrize(
    "known, maps, meant",
    [
        (Known("Portal Scroll"), True, "keep"),
        (Known("Scroll of Wisdom"), True, "keep"),
        (Known("Vaal Orb"), True, "keep"),
        (Known(CHAOS), True, "stow"),
        (Known("Map (Tier 6)", stacks=False), True, "stow"),
        # Before a map is opened, the maps in the bag stay: one of them can be the next.
        (Known("Map (Tier 6)", stacks=False), False, "keep"),
        (Known("Boots", stacks=False), True, "gear"),
        (Known("", stacks=False), True, "gear"),
        (None, True, "gear"),
    ],
)
def test_what_cleaning_does_with_a_thing(known, maps: bool, meant: str) -> None:
    assert stow._tidy(known, maps) == meant


def test_cleaning_puts_loot_away_and_keeps_what_is_needed(
    bag: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    bag.stash_open = bag.inventory = True
    bag.filled |= {10: ("Map (Tier 6)", 1), 11: ("Vaal Orb", 7)}

    async def gear(self, cell, before=None):
        return ("rare", False, "Boots")

    monkeypatch.setattr(stow.Stower, "gear", gear)
    # No page of this stash is for what was picked up by mistake.
    for module in (desk, stow):
        monkeypatch.setattr(module, "tabs_of", lambda image: [])
    porter = Porter(bag)
    said = porter.says("清理背包")
    assert said.startswith("清理背包："), "\n".join(porter.log)
    assert bag.stored == {
        CHAOS: 53,
        HATRED: 12,
        DIVINE: 2,
        "Map (Tier 6)": 1,
    }
    # The scrolls, the Vaal Orbs and gear that is no unique item stay.
    assert set(bag.filled.values()) == {SCROLLS, PORTAL, BOOTS, ("Vaal Orb", 7)}


def test_cleaning_before_a_map_keeps_the_maps(
    bag: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    bag.stash_open = bag.inventory = True
    bag.filled |= {10: ("Map (Tier 6)", 1)}

    async def gear(self, cell, before=None):
        return ("rare", False, "Boots")

    monkeypatch.setattr(stow.Stower, "gear", gear)
    # No page of this stash is for what was picked up by mistake.
    for module in (desk, stow):
        monkeypatch.setattr(module, "tabs_of", lambda image: [])
    porter = Porter(bag)
    porter.trader.attach(GAME[0])
    said = asyncio.run(porter.stower.clean(maps=False))
    assert said.startswith("清理背包："), "\n".join(porter.log)
    assert bag.filled[10] == ("Map (Tier 6)", 1)
    assert CHAOS in bag.stored


@pytest.mark.parametrize("room", [True, False])
def test_a_large_unique_item_is_read_and_moved_once(
    bag: Game, monkeypatch: pytest.MonkeyPatch, room: bool
) -> None:
    """It lies in six cells. If there is no room for it, the rest is put away all the same."""
    robe, cells, read = ("Tabula Rasa", 1), (17, 18, 29, 30, 41, 42), []
    monkeypatch.setattr(faustus, "WORN", {"Boots", robe[0]})
    monkeypatch.setattr(stow, "tabs_of", lambda image: [])
    monkeypatch.setattr(desk, "tabs_of", lambda image: [])
    bag.stash_open = bag.inventory = True
    del bag.filled[59]
    bag.filled |= dict.fromkeys(cells, robe)
    click = bag.click_cell

    def whole(index: int, right: bool, ctrl: bool) -> None:
        if bag.filled.get(index) != robe:
            click(index, right, ctrl)
        elif room and ctrl:
            click(index, right, ctrl)
            for other in cells:
                bag.filled.pop(other, None)

    async def gear(self, cell, before=None):
        assert before is not None
        read.append(cell)
        return "unique", False, "TABULA RASA"

    monkeypatch.setattr(bag, "click_cell", whole)
    monkeypatch.setattr(stow.Stower, "gear", gear)
    said = Porter(bag).says("清理背包")
    assert bag.stored[CHAOS] == 53 and bag.stored[HATRED] == 12
    if room:
        assert len(read) == 1 and "暗金 TABULA RASA" in said
        assert bag.stored[robe[0]] == 1 and "没放进去" not in said
    else:
        assert robe[0] not in bag.stored and "还有 6 格没放进去" in said


UNIQUE_INK, GOLDEN = (175, 96, 37), (200, 190, 120)


@pytest.mark.parametrize(
    "ink, stood_there, lines, found",
    [
        (UNIQUE_INK, False, 2, "TABULA RASA"),
        (UNIQUE_INK, True, 2, None),
        (UNIQUE_INK, False, 1, None),
        (GOLDEN, False, 2, None),
    ],
)
def test_a_unique_item_without_properties(
    monkeypatch: pytest.MonkeyPatch, ink, stood_there: bool, lines: int, found
) -> None:
    """The game only says what it is called and what it is made of."""
    before, image = (Image.new("RGB", (1920, 1080)) for _ in range(2))
    words = [
        Word("TABULA RASA", 1440, 500, 1560, 518),
        Word("SIMPLE ROBE", 1445, 525, 1555, 543),
    ][:lines]
    for word in words:
        image.paste(ink, tuple(map(int, word[1:])))
    monkeypatch.setattr(
        stow,
        "scan",
        lambda picture, *_: words if picture is image or stood_there else [],
    )
    at = 1500 / 1920, 0.6
    assert stow.gear_of(image, at) is None
    expected = ("unique", False, found) if found else None
    assert stow.gear_of(image, at, before) == expected


def test_a_unique_item_without_properties_is_read_from_the_screen(reader: None) -> None:
    game = packed(at30=BOOTS)  # noqa: F811
    before = draw(game.snapshot())
    image = before.copy()
    x, y = cell(30)[0] * image.width, cell(30)[1] * image.height
    pen = ImageDraw.Draw(image)
    pen.rectangle((x - 200, y - 130, x + 200, y - 40), "black")
    for line, down in ("TABULA RASA", 105), ("SIMPLE ROBE", 72):
        pen.text((x, y - down), line, UNIQUE_INK, faustus.TIP_NAME, "mm")
    name = stow.gear_of(image, cell(30), before)
    assert name and name[0] == "unique" and name[2].upper() == "TABULA RASA"
    assert stow.gear_of(image, cell(30), image) is None


def test_the_last_pictures_of_what_was_not_read_are_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(stow, "UNREAD", tmp_path / "unread")
    monkeypatch.setattr(stow, "MOST_UNREAD", 2)
    porter = Porter(Game())
    porter.trader.hands.jpeg = b"picture"
    for second in range(4):
        monkeypatch.setattr(stow.time, "strftime", lambda _, n=second: f"2026-{n}")
        porter.stower.keep_unread()
    names = sorted(path.name for path in stow.UNREAD.iterdir())
    assert names == ["2026-2.jpg", "2026-3.jpg"]
