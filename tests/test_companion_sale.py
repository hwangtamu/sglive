"""Selling essences one kind after the other without a question, played in the stand-in for the game."""

from __future__ import annotations

import asyncio

import pytest
from companion import exchange, sale, trade, wishes
from companion.wishes import spoken
from test_companion_trade import HATRED, HORROR, SCREAMING, WOE, Player
from test_companion_trade import game as evening  # noqa: F401
from tests import faustus
from tests.faustus import CHAOS, DIVINE, Game, Listing

ALL = "把破空精华换成混沌石"
DIRECT = sale.direct


@pytest.fixture
def game(evening: Game, monkeypatch: pytest.MonkeyPatch) -> Game:  # noqa: F811
    monkeypatch.setattr(sale, "direct", DIRECT)
    # The page of the stash with the essences was not opened yet.
    evening.forget()
    evening.room = 10**6
    evening.counts_bag = evening.amounts_stay = True
    return evening


def stocked(game: Game, kinds: int, count: int, each: float) -> None:
    essences = {f"Deafening Essence of {mood}": count for mood in faustus.MOODS[:kinds]}
    game.unseen["ess"] = dict(essences)
    game.market = {name: [(each, 10**6)] for name in essences}


def test_everything_is_sold_and_put_away_without_a_question(game: Game) -> None:
    player = Player(game)
    said = player.says(ALL)
    # All pieces of a kind at the ratio of the game, rounded down.
    assert game.placed == [(HATRED, 12, CHAOS, 30), (WOE, 3, CHAOS, 4)]
    assert (
        said == "卖掉了 2 种一共 15 个精华，换到 34 个混沌石，已经放进仓库。"
    ), player.log
    assert game.stored == {CHAOS: 34} and game.stash_tab == "通货"
    assert not game.orders and not game.stray and not player.asked
    # There is nothing left that a yes could be meant for.
    assert player.says("下单") == trade.NO_PLAN and len(game.placed) == 2


@pytest.mark.parametrize(
    "words", ["先报价，把破空精华换成混沌石", "把破空精华换成混沌石，先报个价", "先别卖，把破空精华换成混沌石"]
)  # fmt: skip
def test_whoever_wants_the_prices_first_hears_them(game: Game, words: str) -> None:
    player = Player(game)
    said = player.says(words)
    assert said.endswith(trade.CONFIRM) and "能换 30 个" in said and not game.placed
    assert player.says("下单").startswith("换好了，2 单")


@pytest.mark.parametrize(
    "words, placed",
    [
        ("把高价值精华换成混沌石", [(HORROR, 2, CHAOS, 40), (HATRED, 12, CHAOS, 30), (WOE, 3, CHAOS, 4)]),
        ("把破空精华换成混沌石，悲痛的别卖", [(HATRED, 12, CHAOS, 30)]),
        ("破空精华每种留一个，剩下的换成混沌石", [(HATRED, 11, CHAOS, 27), (WOE, 2, CHAOS, 2)]),
        ("把破空精华换成混沌石，每种卖两个", [(HATRED, 2, CHAOS, 5), (WOE, 2, CHAOS, 2)]),
        ("把单价两个混沌石以上的破空精华卖了", [(HATRED, 12, CHAOS, 30)]),
        ("把尖啸精华换成混沌石", []),
        ("把咆哮精华换成混沌石", [(SCREAMING, 40, CHAOS, 8)]),
        ("sell all my deafening essences for chaos orbs", [(HATRED, 12, CHAOS, 30), (WOE, 3, CHAOS, 4)]),
    ],
)  # fmt: skip
def test_what_is_sold(game: Game, words: str, placed: list) -> None:
    said = Player(game).says(words)
    assert sorted(game.placed) == sorted(placed), said
    assert placed or "没看到能换的" in said


@pytest.mark.parametrize(
    "words",
    [
        "把精华和圣甲虫换成混沌石",
        "把精华换成 30 个混沌石",
        "把亮晶晶的精华换成混沌石",
        "把神圣石换成混沌石",
    ],
)
def test_all_else_is_only_done_after_a_yes(words: str) -> None:
    assert not DIRECT(wishes.hear(words))


def test_what_comes_back_is_offered_again_at_the_new_ratio(game: Game) -> None:
    # The ratio is that of the best offer until so many are typed; the rest finds other buyers.
    game.gives_back, game.market[HATRED] = True, [(3, 6), (2, 5000)]
    game.unseen["ess"] = {HATRED: 5}
    said = Player(game).says(ALL)
    # Three pieces were enough for ten, and the other two are offered once more.
    assert game.placed == [(HATRED, 5, CHAOS, 10), (HATRED, 1, CHAOS, 2)], said
    assert "一共 5 个精华，换到 12 个混沌石" in said and not game.orders
    assert game.bag[HATRED] == 1 and not game.owned[HATRED]


def test_what_nobody_takes_is_listed_once_at_the_price_of_the_others(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    offers = game.offers_for

    def others(want: str, have: str) -> list[tuple[float, int]]:
        if (want, have) == (CHAOS, HATRED):
            return []
        if (want, have) == (HATRED, CHAOS):
            return [(1 / 9.2, 10**6)]
        return offers(want, have)

    monkeypatch.setattr(game, "offers_for", others)
    said = Player(game).says(ALL)
    assert game.placed == [(HATRED, 12, CHAOS, 108), (WOE, 3, CHAOS, 4)]
    # It stays where it is, and is neither closed nor placed again.
    assert [order.have for order in game.orders] == [HATRED]
    assert f"12 个{spoken(HATRED)}要 108 个混沌石" in said
    assert "卖掉了 1 种一共 3 个精华，换到 4 个" in said


def test_what_nobody_takes_or_sells_is_told(game: Game) -> None:
    del game.market[HATRED]
    said = Player(game).says(ALL)
    assert game.placed == [(WOE, 3, CHAOS, 4)] and "现在没人收" in said


@pytest.mark.parametrize("known", [True, False])
def test_a_full_inventory_is_emptied_on_the_way(game: Game, known: bool) -> None:
    stocked(game, 8, 40, 10.1)
    # Ten cells belong to the player. There is room for two orders of 404.
    game.filled = {index: ("Boots", 1) for index in range(10)}
    if not known:
        # Less fits than there seems to be, until the stash was visited.
        game.room = 30
        store = game.click_cell

        def click_cell(index: int, right: bool, ctrl: bool) -> None:
            before = len(game.filled)
            store(index, right, ctrl)
            game.room += before - len(game.filled)

        game.click_cell = click_cell
    said = Player(game).says(ALL)
    assert "卖掉了 8 种一共 320 个精华，换到 3232 个混沌石，已经放进仓库" in said
    assert game.stored == {CHAOS: 3232} and len(game.placed) == 8
    assert {name for name, _ in game.filled.values()} == {"Boots"}


def test_what_belongs_to_the_player_stays_in_the_inventory(game: Game) -> None:
    game.filled = {0: (CHAOS, 7), 1: ("Boots", 1)}
    Player(game).says(ALL)
    assert game.stored == {CHAOS: 34} and game.filled == {
        0: (CHAOS, 7),
        1: ("Boots", 1),
    }


def test_older_orders_are_left_alone_and_not_counted(game: Game) -> None:
    waits = Listing("Exalted Orb", "Vaal Orb", 3, 40)
    done = Listing(CHAOS, DIVINE, 20, 0, bought=20, done=True, give=1)
    game.orders = [waits, done]
    said = Player(game).says(ALL)
    assert "换到 34 个混沌石" in said and "等人买" not in said
    assert game.orders == [waits] and game.stored == {CHAOS: 54}


def test_a_lost_digit_in_the_list_leaves_nothing_behind(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 12 is read as 2 as long as there are 12.
    real = exchange.counted

    def lost(image, entries, place, beside):
        return [
            entry._replace(count=2) if entry.count == 12 else entry
            for entry in real(image, entries, place, beside)
        ]

    monkeypatch.setattr(exchange, "counted", lost)
    said = Player(game).says(ALL)
    assert not game.owned.get(HATRED) and "一共 15 个精华" in said


def test_a_number_that_is_too_high_is_corrected(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = exchange.counted

    def more(image, entries, place, beside):
        return [
            entry._replace(count=42) if entry.count == 12 else entry
            for entry in real(image, entries, place, beside)
        ]

    monkeypatch.setattr(exchange, "counted", more)
    Player(game).says(ALL)
    assert (HATRED, 12, CHAOS, 30) in game.placed
    assert all(give <= 12 for _, give, *_ in game.placed)


def test_too_little_gold_stops_it_with_a_report(game: Game) -> None:
    stocked(game, 5, 10, 2)
    # Two orders of 20 at 25 each.
    game.gold = 1000
    player = Player(game)
    said = player.says(ALL)
    assert len(game.placed) == 2 and "一共 20 个精华" in said and trade.GREY in said
    game.gold = 10**6
    assert "一共 30 个精华" in player.says(ALL) and len(game.placed) == 5


def test_it_goes_on_where_it_was_stopped(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    stocked(game, 6, 10, 2)
    place = game.place

    def once() -> None:
        # The third order does not appear.
        game.refuses = len(game.placed) == 2
        place()

    monkeypatch.setattr(game, "place", once)
    player = Player(game)
    said = player.says(ALL)
    assert "卖掉了 2 种" in said and said.endswith(trade.AGAIN), said
    monkeypatch.setattr(game, "place", place)
    game.refuses = False
    assert "卖掉了 4 种" in player.says("继续换")
    assert len(game.placed) == len({name for name, *_ in game.placed}) == 6


def test_no_order_is_placed_with_a_wrong_amount(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    def spoil(seen):
        if seen.shown == "exchange" and seen.amounts[exchange.HAVE].number == 12:
            seen.lit = False
        return seen

    game.blur = spoil
    said = Player(game).says(ALL)
    assert game.placed == [(WOE, 3, CHAOS, 4)] and trade.GREY in said


def test_the_clicks_that_take_a_stack_each_are_enough(game: Game) -> None:
    # The right button does nothing.
    game.right_takes = 0
    stocked(game, 1, 41, 2)
    said = Player(game).says(ALL)
    assert "换到 82 个混沌石" in said and game.stored == {CHAOS: 82}


def test_the_words_for_prices_first() -> None:
    wish = wishes.hear("直接把破空精华换成混沌石")
    assert DIRECT(wish) and not wish.prices_first
    english = "prices first, sell my deafening essences for chaos orbs"
    for words in ("先报价，把破空精华换成混沌石", english):
        wish = wishes.hear(words)
        assert wish.prices_first and wish.kinds and not wish.rest and not DIRECT(wish)


@pytest.mark.parametrize(
    "quirk",
    [
        {"word_stays": True, "tabs_stay": False},
        {"tab_stays": True, "counts_shown": False},
        {"takes_over": True},
        {"keyless": 1},
        {"ctrl_opens": False},
        {"amounts_stay": False, "stash_first": False},
    ],
    ids=str,
)
def test_the_ways_of_the_game_change_nothing(game: Game, quirk: dict) -> None:
    stocked(game, 5, 21, 3.5)
    for name, value in quirk.items():
        assert hasattr(game, name)
        setattr(game, name, value)
    said = Player(game).says(ALL)
    assert "5 种一共 105 个精华，换到 365 个混沌石，已经放进仓库" in said
    assert game.stored == {CHAOS: 365} and not game.orders and not game.carried


def test_without_a_stash_it_stays_in_the_inventory(game: Game) -> None:
    # The page with the essences was opened by the player.
    game.owned |= game.unseen.pop("ess")
    game.stash_named = False
    player = Player(game)
    assert "换到 34 个混沌石，都在背包里" in player.says(ALL)
    assert not game.stored and player.trader.got == CHAOS


def test_without_letters_neither_the_inventory_nor_the_list_can_be_searched(
    game: Game,
) -> None:
    # An input method keeps the key of the inventory too, so nobody knows what belongs to the player.
    game.letters_arrive = False
    said = Player(game).says(ALL)
    assert "换到 34 个混沌石，都在背包里" in said and said.endswith(trade.SLOW)
    assert not game.stored


def test_a_tenth_waiting_order_ends_it(game: Game) -> None:
    game.orders = [Listing("Exalted Orb", "Vaal Orb", 3, 40) for _ in range(10)]
    said = Player(game).says(ALL)
    assert sale.FULL_PLACES in said and not game.placed and len(game.orders) == 10


def test_a_tap_of_the_key_stops_it(game: Game) -> None:
    stocked(game, 6, 10, 2)
    player = Player(game)

    async def play() -> None:
        task = asyncio.create_task(
            player.trader.answer(ALL, faustus.GAME[0], player.begin)
        )
        while len(game.placed) < 2:
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(play())
    assert len(game.placed) == 2 and not game.held
    assert "已经放进仓库" in player.says("继续换")
    assert len(game.placed) == 6 and game.stored + game.bag
