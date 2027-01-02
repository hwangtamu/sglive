"""Arbitrage at Faustus, from the spoken words to the orders: in the stand-in window, with a market that moves."""

from __future__ import annotations

import asyncio
import json
import random
import re
from pathlib import Path

import pytest
from companion import arbitrage, broker, desk, exchange, landmarks, panels
from companion.arbitrage import hear
from companion.broker import Account, Broker, Halt
from gateway.config import Settings
from test_companion_trade import Evening, Player, game, quick  # noqa: F401
from tests.bazaar import Bazaar, Good
from tests.counter import Counter
from tests.faustus import CHAOS, DIVINE, GAME, Game, Listing

GOODS = {
    "Vaal Orb": (1.4, 0.18),
    "Orb of Regret": (0.9, 0.22),
    "Gemcutter's Prism": (1.6, 0.15),
    "Deafening Essence of Hatred": (3.2, 0.25),
    "Ambush Scarab": (6, 0.2),
    "Gilded Fossil": (9, 0.25),
}
SCROLL, BOOTS = ("Portal Scroll", 1), ("Boots", 1)


def bazaar(seed: int = 1, **about) -> Bazaar:
    return Bazaar(
        {item: Good(*good, **about) for item, good in GOODS.items()}, seed=seed
    )


# ---- The words


@pytest.mark.parametrize(
    "words, what, budget",
    [
        ("用五百混沌石套利", "start", {CHAOS: 500}),
        ("用一千五混沌石去浮士德那里套利", "start", {CHAOS: 1500}),
        ("用500c套力", "start", {CHAOS: 500}),
        ("用五百混沌石和两个神圣石套利两小时", "start", {CHAOS: 500, DIVINE: 2}),
        ("用全部混沌石套利", "start", {CHAOS: None}),
        ("不考虑金币，用两千混沌石套利", "start", {CHAOS: 2000}),
        ("开始套利", "start", {}),
        ("继续套利", "go on", {}),
        ("套利别停", "start", {}),
        ("别套利了", "stop", {}),
        ("套利", "report", {}),
        ("套利。", "report", {}),
        ("套利赚了多少", "report", {}),
        ("清仓", "sell out", {}),
        ("先别清仓", "no", {}),
        ("把套利的单都撤了", "pack up", {}),
        ("重置套利", "forget", {}),
    ],
)
def test_what_is_wanted(words: str, what: str, budget: dict) -> None:
    order = hear(words)
    assert (order.what, order.budget) == (what, budget)


@pytest.mark.parametrize(
    "words",
    [
        "把高价值精华换成混沌石",
        "把套利赚的神圣石换成混沌石",
        "怎么套利",
        "套利会不会封号",
        "这张图能打吗",
    ],
)
def test_words_about_something_else(words: str) -> None:
    assert hear(words) is None


@pytest.mark.parametrize(
    "words, what, budget",
    [
        ("Start arbitrage with 500 chaos orbs.", "start", {CHAOS: 500}),
        ("Do arbitrage with five hundred chaos orbs at Faustus", "start", {CHAOS: 500}),
        (
            "Use 1,000 chaos and 3 divine orbs for arbitrage",
            "start",
            {CHAOS: 1000, DIVINE: 3},
        ),
        ("Run arbitrage with all my chaos orbs.", "start", {CHAOS: None}),
        ("use half of my chaos orbs for arbitrage", "start", {CHAOS: 0.5}),
        ("Start the arbitrage.", "start", {}),
        ("Continue the arbitrage.", "go on", {}),
        ("Resume arbitrage", "go on", {}),
        ("Arbitrage.", "report", {}),
        ("How much did the arbitrage earn?", "report", {}),
        ("How is the arbitrage going?", "report", {}),
        ("What's the arbitrage profit so far?", "report", {}),
        ("Stop the arbitrage", "stop", {}),
        ("Don't do arbitrage", "stop", {}),
        ("Sell everything from the arbitrage.", "sell out", {}),
        ("Liquidate.", "sell out", {}),
        ("Pack up the arbitrage", "pack up", {}),
        ("Cancel all arbitrage orders.", "pack up", {}),
        ("Reset the arbitrage account", "forget", {}),
    ],
)
def test_what_is_wanted_in_english(words: str, what: str, budget: dict) -> None:
    order = hear(words)
    assert (order.what, order.budget) == (what, budget)


@pytest.mark.parametrize(
    "words",
    [
        "Trade all the deafening tier essences to chaos orbs.",
        "Sell everything.",
        "Cancel all orders",
        "Pack up, we are done",
        "What is arbitrage?",
        "How does arbitrage work?",
        "Is it safe to do arbitrage with 500 chaos orbs?",
        "Should I use 500 chaos orbs for arbitrage?",
        "拿五百混沌石套利划算吗",
        "用五百混沌石套利能赚多少",
        "This boss is arbitrary",
    ],
)
def test_other_words_and_questions_start_nothing(words: str) -> None:
    # In English these could also be about the player's own orders and items.
    assert hear(words) is None


def test_for_how_long_and_with_what_in_english() -> None:
    assert hear("arbitrage with 500 chaos orbs for two hours").hours == 2
    assert hear("arbitrage for an hour and a half").hours == 1.5
    assert hear("arbitrage for half an hour").hours == 0.5
    assert hear("Continue arbitrage for 30 minutes").hours == 0.5
    assert hear("do arbitrage all night").hours == arbitrage.MOST_HOURS
    assert hear("one round of arbitrage with 300 chaos").once
    order = hear("arbitrage with 500 chaos, only essences and scarabs")
    assert order.kinds == ("精华", "圣甲虫")
    order = hear("arbitrage with 500 chaos, but don't touch divine orbs")
    assert order.without == (DIVINE,) and order.budget == {CHAOS: 500}
    assert arbitrage.amount("Five hundred.") == {CHAOS: 500}
    assert arbitrage.amount("all of it") == {CHAOS: None}
    assert arbitrage.amount("two divine orbs") == {DIVINE: 2}


def test_for_how_long_and_with_what() -> None:
    assert hear("用五百混沌石套利半小时").hours == 0.5
    assert hear("套利一个半小时").hours == 1.5
    assert hear("用五百混沌石套利一百小时").hours == arbitrage.MOST_HOURS
    assert hear("跑一轮套利").once
    assert hear("只套利圣甲虫和化石").kinds == ("圣甲虫", "化石")
    assert hear("用五百混沌石套利，别碰精华").without == ("精华",)


def test_the_guide_has_only_words_that_are_understood() -> None:
    guide = Path(__file__).parents[1] / "docs/COMPANION.md"
    _, _, text = guide.read_text(encoding="utf-8").partition("- **套利：**")
    said = re.findall("“(.+?)”", text.partition("\n- **")[0])
    assert len(said) > 10
    assert all(map(hear, said)), said


def test_noise_starts_nothing() -> None:
    for name in Settings().companion_vocabulary.split(","):
        order = hear(name)
        assert order is None or order.what == "report"


# ---- The broker, in a market without a window


def traded(floor: Counter, account: Account, hours: float, **options) -> Broker:
    one = Broker(floor, account, lambda text: None, lambda text: None, **options)
    asyncio.run(one.run(floor.now() + 3600 * hours))
    return one


def account(chaos: int = 1000) -> Account:
    made = Account(watch=list(GOODS))
    made.allow({CHAOS: chaos})
    return made


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("about", [{}, {"drift": -0.15}, {"tricks": 2}, {"bots": 3}])
def test_it_never_uses_more_than_it_was_given_or_sells_below_cost(
    seed: int, about: dict
) -> None:
    floor, kept = Counter(bazaar(seed, **about), {CHAOS: 5000}), account()
    traded(floor, kept, 3)
    assert floor.least_owned[CHAOS] >= 4000
    assert all(sale.brought >= sale.cost - 1e-6 for sale in kept.sales)
    if not about:
        assert kept.sales and kept.earned > 0


def test_it_stops_without_gold_and_with_a_full_inventory() -> None:
    floor = Counter(bazaar(), {CHAOS: 5000})
    floor.refuses = "dark"
    with pytest.raises(Halt, match="金币"):
        traded(floor, account(), 1)
    floor = Counter(bazaar(), {CHAOS: 5000})
    floor.full = True
    with pytest.raises(Halt, match="背包满了"):
        traded(floor, account(), 3)


def test_only_divines_whose_price_is_unknown() -> None:
    class Blind(Counter):
        async def market(self, want: str, have: str) -> None:
            return None

    kept = Account(watch=list(GOODS))
    kept.allow({DIVINE: 5})
    with pytest.raises(Halt, match="神圣石的价钱"):
        traded(Blind(bazaar(), {DIVINE: 5}), kept, 1)


def test_the_account_is_the_same_after_it_was_saved(tmp_path) -> None:
    kept = account()
    traded(Counter(bazaar(), {CHAOS: 5000}), kept, 1)
    kept.save(tmp_path / "account.json")
    assert kept.deals and Account.load(tmp_path / "account.json") == kept


# ---- In the window


@pytest.fixture
def floor(game: Game, monkeypatch: pytest.MonkeyPatch, tmp_path) -> Game:  # noqa: F811
    game.bazaar, game.market = bazaar(), {}
    game.owned = {CHAOS: 5000, DIVINE: 5}
    game.gold, game.room = 10**9, 10**6
    game.filled = {0: SCROLL, 59: BOOTS}
    monkeypatch.setattr(exchange, "market", game.market_read)
    monkeypatch.setattr(exchange, "agreement", game.agreement)
    monkeypatch.setattr(exchange, "stash_open", game.chest_open)
    monkeypatch.setattr(panels, "read", game.panels_read)
    monkeypatch.setattr(landmarks, "match_all", lambda jpeg: [])
    monkeypatch.setattr(arbitrage, "LEDGER", tmp_path / "arbitrage.json")
    monkeypatch.setattr(desk.Desk, "now", lambda self: game.bazaar.now + 86400)

    async def pause(self, seconds: float) -> None:
        game.bazaar.advance(seconds)

    monkeypatch.setattr(desk.Desk, "pause", pause)
    return game


def evening(game: Game, tmp_path, reply: str = "能打。") -> Evening:  # noqa: F811
    one = Evening(game, reply)
    one.companion.arbitrage.ledger = tmp_path / "arbitrage.json"
    return one


def test_a_spoken_request_trades(
    floor: Game, quick: None, tmp_path
) -> None:  # noqa: F811
    async def play() -> None:
        one = evening(floor, tmp_path)
        assert await one.ask("开始套利") == arbitrage.HOW_MANY
        assert floor.shown == "world" and not floor.events
        said = await one.ask("五百")
        assert said.startswith("好，用 500 个混沌石套利，最多跑 3 小时。")
        assert "这次赚了" in said and "继续套利" in said and not one.asked
        assert min(floor.owned[CHAOS], 5000) >= 4500
        kinds = [event["kind"] for event in floor.events]
        assert kinds.count("awake") == kinds.count("asleep") == 1
        # What came in lies in the stash, and what was there before is still in the inventory.
        assert floor.filled == {0: SCROLL, 59: BOOTS}
        assert "一共赚了" in await one.ask("套利赚了多少")
        said = await one.ask("收摊")
        assert not floor.orders and "还挂着" not in said

    asyncio.run(play())


def test_other_questions_go_to_the_others(
    floor: Game, quick: None, tmp_path
) -> None:  # noqa: F811
    async def play() -> None:
        one = evening(floor, tmp_path)
        assert await one.ask("这张图能打吗") == "能打。"
        assert await one.ask("怎么套利") == "能打。"
        await one.ask("开始套利")
        assert await one.ask("那这张图呢") == "能打。"
        # The question about the amount is over.
        assert await one.ask("五百") == "能打。"
        assert not floor.orders

    asyncio.run(play())


def test_a_tap_stops_it_and_the_account_knows_its_orders(
    floor: Game, quick: None, tmp_path  # noqa: F811
) -> None:
    async def play() -> None:
        one, loop = evening(floor, tmp_path), asyncio.get_running_loop()

        def touch() -> None:
            one.companion.press()
            one.companion.release()

        def tap(seen):
            if len(floor.orders) == 3:
                floor.blur = lambda seen: seen
                loop.call_soon_threadsafe(touch)
            return seen

        floor.blur = tap
        await one.ask("用五百混沌石套利")
        assert not floor.held and len(floor.orders) == 3
        kept = json.loads((tmp_path / "arbitrage.json").read_text("utf-8"))
        numbers = {(order.get, order.give) for order in floor.orders}
        assert numbers <= {
            (deal["pieces"], deal["amount"]) for deal in kept["deals"] if deal["buys"]
        }
        # Another start of the program goes on with them.
        said = await evening(floor, tmp_path).ask("继续套利")
        assert "这次赚了" in said
        assert floor.owned[CHAOS] >= 4500

    asyncio.run(play())


def test_orders_of_the_player_are_left_alone(
    floor: Game, quick: None, tmp_path
) -> None:  # noqa: F811
    mine = Listing(DIVINE, CHAOS, 7, 900)
    floor.orders.append(mine)

    async def play() -> None:
        one = evening(floor, tmp_path)
        await one.ask("用五百混沌石套利一小时")
        await one.ask("收摊")
        assert floor.orders == [mine] and not mine.closed

    asyncio.run(play())


@pytest.mark.parametrize("ctrl_closes", [True, False])
def test_orders_are_closed_with_or_without_a_question(
    floor: Game, quick: None, tmp_path, ctrl_closes: bool  # noqa: F811
) -> None:
    floor.ctrl_closes = ctrl_closes

    async def play() -> None:
        one = evening(floor, tmp_path)
        await one.ask("用五百混沌石套利，跑一轮")
        assert floor.orders
        await one.ask("收摊")
        assert not floor.orders

    asyncio.run(play())


@pytest.mark.parametrize("seed", range(4))
def test_misread_letters_and_a_stack_on_the_pointer_cost_nothing(
    floor: Game, quick: None, tmp_path, seed: int  # noqa: F811
) -> None:
    # Now and then a letter is read wrong, and some clicks arrive without Ctrl: then a stack hangs on the pointer.
    floor.misread, floor.dice = 0.02, random.Random(seed)
    floor.keyless, floor.takes_over = 2 + seed, bool(seed % 2)

    async def play() -> None:
        one = evening(floor, tmp_path)
        said = await one.ask("Start arbitrage with 500 chaos orbs for one hour.")
        assert said.startswith("好，用 500 个混沌石套利，最多跑 1 小时。")
        assert "这次赚了" in said, said
        assert floor.owned[CHAOS] >= 4500 and not floor.carried
        await one.ask("Pack up the arbitrage.")
        assert not floor.orders

    asyncio.run(play())
    assert not floor.keyless


def test_without_a_stash_nothing_is_lost(
    floor: Game, quick: None, tmp_path
) -> None:  # noqa: F811
    floor.stash_named = False

    async def play() -> str:
        return await evening(floor, tmp_path).ask("用五百混沌石套利一小时")

    said = asyncio.run(play())
    assert arbitrage.IN_BAG in said or broker.FULL in said
    assert {0, 59} <= set(floor.filled)


def test_the_exchange_closes_although_a_box_has_the_focus(floor: Game) -> None:
    player = Player(floor)
    player.trader.attach(GAME[0])
    one = desk.Desk(player.trader)

    async def play() -> None:
        await player.trader.open()
        floor.focus = "have"
        assert await one.leave()
        assert floor.shown == "world"

    asyncio.run(play())
