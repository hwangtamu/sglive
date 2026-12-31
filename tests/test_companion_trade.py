"""Exchanging items at Faustus: the companion plays against a stand-in that answers clicks and keys as the game does."""

from __future__ import annotations

import asyncio
import collections
import json
import re
import sys
from collections.abc import Iterator
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
from companion import (
    app,
    control,
    desk,
    exchange,
    landmarks,
    ocr,
    panels,
    sale,
    stow,
    trade,
)
from companion.app import Companion
from companion.exchange import Choices, Entry
from companion.icons import Icons
from companion.journal import Journal
from companion.trade import Trader
from companion.wishes import spoken
from gateway.config import Settings
from PIL import Image
from test_companion_stash import the_check
from tests import faustus
from tests.faustus import CHAOS, DIVINE, GAME, ITEMS, Game, Listing
from tests.items import KINDS

HATRED, WOE = "Deafening Essence of Hatred", "Deafening Essence of Woe"
HORROR, SCREAMING = "Essence of Horror", "Screaming Essence of Woe"
SELL = "把高价值精华换成混沌石"


@pytest.fixture
def game(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Iterator[Game]:
    game = Game()
    game.owned |= {HATRED: 12, WOE: 3, HORROR: 2, SCREAMING: 40}
    game.market |= {
        HATRED: [(2.5, 1000), (2.4, 5000)],
        WOE: [(1.4, 1000)],
        HORROR: [(20, 1000)],
        SCREAMING: [(0.2, 1000)],
    }
    monkeypatch.setitem(sys.modules, "Quartz", game)
    monkeypatch.setattr(ocr, "ready", lambda: True)
    monkeypatch.setattr(landmarks, "FOLDER", tmp_path / "landmarks")
    monkeypatch.setattr(trade, "FOLDER", tmp_path / "exchange")
    monkeypatch.setattr("companion.icons.FOLDER", tmp_path / "icons")
    readers = {"offers": game.offered, "orders": game.ordered, "typed": game.written}
    readers |= {"covered": game.covers, "stash_open": game.chest_open}
    readers["has_caret"] = game.has_caret
    for name in ("read", "unfolded", "choices", "arrived", "counted", "outside"):
        readers[name] = getattr(game, name)
    for name, reader in readers.items():
        monkeypatch.setattr(exchange, name, reader)
    monkeypatch.setattr(panels, "read", game.panels_read)
    monkeypatch.setattr(desk, "tabs_of", game.tabs_read)
    monkeypatch.setattr(trade, "chat_button", game.chat_seen)
    # Here every request is one that hears the prices first. test_companion_sale.py has the others.
    monkeypatch.setattr(sale, "direct", lambda wish: False)
    for module, name, seconds in (
        (control, "HOVER_S", 0),
        (control, "HOLD_S", 0),
        (control, "SETTLE_SECONDS", 0),
        (trade, "GAP", 0),
        (trade, "PAUSE", 0),
        (trade, "COLOR_PAUSE", 0),
        (trade, "SOON", 0.02),
        (trade, "WALK", 0.02),
        (trade, "NAMES_SHOWN", 0.02),
        (trade, "FILL", 0.02),
        (trade, "CARET", 0.02),
        (desk, "LOADS", 0),
    ):
        monkeypatch.setattr(module, name, seconds)
    yield game
    # Whatever a test does, no click goes nowhere, and nothing is left on the ground.
    assert not game.lost and not game.dropped


class Player:
    """Says one thing after the other to the same companion."""

    def __init__(self, game: Game, reply: str = "") -> None:
        self.asked: list[str] = []
        self.shown: list[str] = []
        self.log: list[str] = []
        self.begun, self.reply = 0, reply

        async def consult(question: str, system: str) -> str:
            self.asked.append(question)
            return self.reply

        self.trader = Trader(game, consult, self.shown.append, self.log.append)

    def begin(self) -> None:
        self.begun += 1

    def says(self, words: str) -> str | None:
        return asyncio.run(self.trader.answer(words, GAME[0], self.begin))


# What was never seen of the game's list, so that each way has to do.
@pytest.mark.parametrize(
    "letters_arrive, word_stays, tabs_stay",
    [
        (True, False, True),
        (True, True, True),
        (True, False, False),
        (True, True, False),
        (False, False, True),
    ],
)
@pytest.mark.parametrize("owned_tab", [False, True])
@pytest.mark.parametrize("counts_shown", [False, True])
def test_valuable_essences_are_sold_after_a_yes(
    game: Game,
    letters_arrive: bool,
    word_stays: bool,
    tabs_stay: bool,
    owned_tab: bool,
    counts_shown: bool,
) -> None:
    game.letters_arrive = letters_arrive
    game.word_stays, game.tabs_stay = word_stays, tabs_stay
    game.owned_tab, game.counts_shown = owned_tab, counts_shown
    player = Player(game)
    plan = player.says(SELL)
    assert "3 种一共 17 个，能换 74 个混沌石" in plan and spoken(HORROR) in plan
    assert plan.endswith(trade.CONFIRM) and not game.placed
    assert (trade.SLOW in plan) == (not letters_arrive)
    if owned_tab or counts_shown:
        # Nobody has to be asked for the prices of what the player does not have.
        assert any(text.startswith("问价 3/3") for text in player.shown)
    assert (
        player.says("下单")
        == "换好了，3 单至少换到 74 个混沌石，都在背包里。说“放回仓库”我就去放。"
    )
    assert game.placed == [
        (HORROR, 2, CHAOS, 40),
        (HATRED, 12, CHAOS, 30),
        (WOE, 3, CHAOS, 4),
    ]
    assert game.bag == {CHAOS: 74} and not game.orders
    assert game.owned[SCREAMING] == 40 and not game.stray and not player.asked


def test_a_no_drops_the_plan(game: Game) -> None:
    player = Player(game)
    player.says(SELL)
    assert player.says("算了") == "好，不换了。"
    assert player.says("下单") == trade.NO_PLAN and not game.placed
    # Without a plan these words are no longer about the exchange.
    assert player.says("好") is None and player.says("换吧") is None


def test_nothing_is_asked_if_the_player_does_not_want_that(game: Game) -> None:
    report = Player(game).says("直接把尖啸以上的精华换成混沌石")
    assert report.startswith("换好了，3 单") and len(game.placed) == 3


@pytest.mark.parametrize(
    "words, placed",
    [
        ("把破空精华卖掉", [(HATRED, 12, CHAOS, 30), (WOE, 3, CHAOS, 4)]),
        # Five of the fourth kind bring one Chaos Orb.
        ("每种精华留十个，剩下的换成混沌石", [(SCREAMING, 30, CHAOS, 6), (HATRED, 2, CHAOS, 5)]),
        ("把精华换成混沌石，每种卖两个", [(HORROR, 2, CHAOS, 40), (HATRED, 2, CHAOS, 5), (WOE, 2, CHAOS, 2)]),
        ("单价两个混沌石以上的精华都卖了", [(HORROR, 2, CHAOS, 40), (HATRED, 12, CHAOS, 30)]),
        ("把二十个混沌石换成神圣石", []),
        ("用一百个混沌石换崇高石", [(CHAOS, 96, "Exalted Orb", 8)]),
        ("把 2 个神圣石换成混沌石", [(DIVINE, 2, CHAOS, 315)]),
        # There are only five.
        ("把 9 个神圣石换成混沌石", [(DIVINE, 5, CHAOS, 787)]),
        # Nothing is exchanged for itself.
        ("把混沌石和神圣石都换成混沌石", [(DIVINE, 5, CHAOS, 787)]),
    ],
)  # fmt: skip
def test_what_is_sold_and_how_many(game: Game, words: str, placed: list) -> None:
    game.owned[DIVINE] = 5
    game.market["Exalted Orb"] = [(12, 1000)]
    player = Player(game)
    plan = player.says(words)
    if placed:
        assert (
            f"能换 {sum(price for *_, price in placed)} 个" in plan or len(placed) == 2
        )
        assert "没换" not in player.says("好的，下单吧")
    else:
        assert "没有值得换成神圣石的" in plan and trade.CONFIRM not in plan
    assert game.placed == placed


def test_no_piece_is_given_for_nothing(game: Game) -> None:
    # Of 50 pieces at 28 for one, 28 would be enough. But the ratio is only written with two decimals.
    game.owned = {CHAOS: 1000, WOE: 1000}
    game.market |= {"Exalted Orb": [(28, 1000)], WOE: [(1.336, 10**6)]}
    player = Player(game)
    assert "980 个 混沌石 能换 35 个崇高石" in player.says("把混沌石换成崇高石")
    assert f"1000 个 {spoken(WOE)} 能换 1336 个混沌石" in player.says(SELL)


def test_only_valuable_ones_of_another_kind(game: Game) -> None:
    game.owned |= {"Ambush Scarab": 4, "Breach Scarab of Splintering": 8}
    game.market["Ambush Scarab"] = [(6, 100)]
    game.market["Breach Scarab of Splintering"] = [(0.5, 100)]
    player = Player(game)
    said = player.says("把高价值圣甲虫换成混沌石")
    assert "4 个 Ambush Scarab 能换 24 个混沌石。有 1 种太便宜" in said
    assert "8 个 Breach Scarab of Splintering 能换 4 个" in player.says(
        "把圣甲虫换成混沌石"
    )


def test_what_nobody_buys_at_a_fair_price_waits_for_a_buyer(game: Game) -> None:
    # The first offer is for a single piece. The one that takes a good part of the rest counts, not the last one.
    game.market[HATRED] = [(9, 9), (2.5, 10), (0.5, 1000)]
    player = Player(game)
    plan = player.says("把破空精华换成混沌石")
    assert "其中 1 种现在收的人少" in plan
    report = player.says("下单")
    # Nine tenths of 2.5 for each of the twelve.
    assert (HATRED, 12, CHAOS, 27) in game.placed
    assert "下了 2 单" in report and "还有 1 单挂着等人买" in report
    assert [order.have for order in game.orders] == [HATRED]
    # If the player wants to be rid of them, they are sold at any price.
    game.orders.clear()
    game.owned[HATRED] = 12
    Player(game).says("直接把破空精华换成混沌石，亏也卖")
    assert game.placed[-1] == (HATRED, 12, CHAOS, 6)


def test_items_the_game_has_not_loaded_are_explained(game: Game) -> None:
    game.owned = {CHAOS: 100}
    said = Player(game).says(SELL)
    assert "翻过仓库的“ess”页了，没看到能换的精华" in said
    assert not game.placed


@pytest.mark.parametrize(
    "words, tab, orders", [(SELL, "ess", 3), ("把神圣石换成混沌石", "通货", 1)]
)
def test_a_tab_of_the_stash_is_opened_if_the_game_has_not_shown_it(
    game: Game, words: str, tab: str, orders: int
) -> None:
    """It only counts what it has shown since the character came into the area."""
    game.owned[DIVINE] = 5
    game.forget()
    player = Player(game)
    assert trade.CONFIRM in player.says(words)
    assert game.stash_tab == tab and any("翻一下仓库" in text for text in player.shown)
    # The player goes somewhere else before the answer.
    game.forget()
    game.stash_tab = "1"
    assert player.says("下单").startswith(f"换好了，{orders} 单")
    assert game.stash_tab == tab and len(game.placed) == orders and not game.stray


def test_a_tab_is_only_opened_if_something_is_missing(game: Game) -> None:
    player = Player(game)
    player.says(SELL)
    player.says("下单")
    assert game.stash_tab == "1" and len(game.placed) == 3


@pytest.mark.parametrize("named", [True, False])
def test_a_tab_that_cannot_be_found_is_explained(game: Game, named: bool) -> None:
    game.stash_tabs, game.stash_named = ["1", "2", "3"], named
    game.forget()
    said = Player(game).says(SELL)
    assert "先打开仓库" in said and "精华" in said and not game.placed


def test_a_page_of_the_stash_is_no_amount(game: Game) -> None:
    plan = Player(game).says("把这一页的破空精华换成混沌石")
    assert f"12 个 {spoken(HATRED)}" in plan and trade.NOT_BY_PAGE in plan


def out_of_sight(
    game: Game, player: Player, monkeypatch: pytest.MonkeyPatch, *found: str
) -> list[str]:
    """Nobody is in view before somebody has walked there. Gives a list that will have what was looked for."""
    looked_for: list[str] = []
    monkeypatch.setattr(game, "labelled", lambda: landmarks.FAUSTUS in looked_for)
    game.stash_named = False

    async def walk_to(goal: str) -> None:
        assert game.carried is None and game.shown == "world"
        looked_for.append(goal)
        if goal not in found:
            raise trade.Trouble("在附近走了一圈，没找到。")
        if goal == landmarks.STASH:
            game.stash_open = game.inventory = True
            game.turn_to(game.stash_tab)

    player.trader.walk_to = walk_to
    return looked_for


@pytest.mark.parametrize("carried", [None, (CHAOS, 5)])
def test_faustus_is_looked_for_if_he_is_not_in_view(
    game: Game, monkeypatch: pytest.MonkeyPatch, carried: tuple[str, int] | None
) -> None:
    player = Player(game)
    looked_for = out_of_sight(game, player, monkeypatch, landmarks.FAUSTUS)
    # The first step would drop it.
    game.carried = carried
    assert "3 种一共 17 个" in player.says(SELL)
    assert looked_for == [landmarks.FAUSTUS]
    assert [filled for filled in game.filled.values()] == ([carried] if carried else [])


@pytest.mark.parametrize("words", ["去浮士德那里", "把混沌石放回仓库"])
def test_in_the_wild_nobody_looks_around_for_them(
    game: Game, monkeypatch: pytest.MonkeyPatch, words: str
) -> None:
    pytest.importorskip("cv2")
    monkeypatch.setattr(landmarks, "match_all", lambda jpeg: [])
    monkeypatch.setattr(stow, "tip", game.tip_read)
    monkeypatch.setattr(stow, "grouped", game.grouped)
    game.filled = {0: (CHAOS, 20)}
    looks = []
    for wild in (True, False):
        game.shown, game.stash_open, game.inventory = "world", False, False
        player, before = Player(game), game.captures
        found = out_of_sight(
            game, player, monkeypatch, landmarks.FAUSTUS, landmarks.STASH
        )
        walk_to, player.trader.in_the_wild = player.trader.walk_to, lambda: wild

        async def walk(goal: str) -> None:
            looks.append(game.captures - before)
            await walk_to(goal)

        player.trader.walk_to = walk
        stower = stow.Stower(player.trader, print, print, Icons())
        for answer in (stower.answer, player.trader.answer):
            if said := asyncio.run(answer(words, GAME[0], player.begin)):
                break
        assert len(found) == 1 and ("打开了" in said or "放回仓库了" in said)
        game.filled = {0: (CHAOS, 20)}
    # In the wild it only looks whether a window is open and whether something hangs on the pointer.
    assert looks[0] <= 6 and looks[1] - looks[0] >= 4


def test_the_player_hears_why_faustus_was_not_found(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    player = Player(game)
    looked_for = out_of_sight(game, player, monkeypatch)
    assert player.says(SELL) == "在附近走了一圈，没找到。"
    assert looked_for == [landmarks.FAUSTUS] and not game.lost


@pytest.mark.parametrize("found", [True, False])
def test_the_stash_is_looked_for_if_its_tabs_were_not_shown(
    game: Game, monkeypatch: pytest.MonkeyPatch, found: bool
) -> None:
    game.forget()
    player = Player(game)
    goals = [landmarks.FAUSTUS] + [landmarks.STASH] * found
    looked_for = out_of_sight(game, player, monkeypatch, *goals)
    said = player.says(SELL)
    # Without its tabs there is nothing to exchange, but that is no reason to give up on Faustus.
    assert ("3 种一共 17 个" in said) == found and ("没看到能换的" in said) != found
    assert looked_for == [landmarks.FAUSTUS, landmarks.STASH]


def test_another_tab_of_the_stash_changes_no_plan(game: Game) -> None:
    player = Player(game)
    player.says(SELL)
    clicks = len(game.events)
    assert player.says("把仓库换到通货那一页") is None
    assert player.says("换到神圣石那页") is None and len(game.events) == clicks
    # Nobody has to ask for the prices again.
    assert player.says("下单").startswith("换好了，3 单")


def test_what_nobody_takes_now_is_told(game: Game) -> None:
    game.market[HATRED] = []
    player = Player(game)
    plan = player.says(SELL)
    assert plan.startswith("2 种") or "能换" in plan
    assert "有 1 种现在没人收，也不动。" in plan and "没看清" not in plan
    assert "换好了，2 单" in player.says("下单")
    game.market.clear()
    assert "有 1 种现在没人收" in Player(game).says("把破空精华换成混沌石")


def test_no_letter_is_typed_where_it_would_be_a_key_of_the_game(game: Game) -> None:
    """One of them opens a window, which moves the exchange."""
    game.takes_caret = False
    player = Player(game)
    plan = player.says(SELL)
    assert "3 种一共 17 个，能换 74 个" in plan and trade.SLOW in plan
    assert not game.stray and not game.social
    assert "光标没进去" in "\n".join(player.log)


@pytest.mark.parametrize("after", [3, 6])
def test_another_window_moves_the_open_list(
    game: Game, monkeypatch: pytest.MonkeyPatch, after: int
) -> None:
    game.shown, game.inventory = "exchange", True
    choices, looks = game.choices, []

    def moved(image, known=None):
        looks.append(image)
        game.social = len(looks) > after
        return choices(image, known)

    monkeypatch.setattr(exchange, "choices", moved)
    assert "3 种一共 17 个，能换 74 个" in Player(game).says(SELL)
    assert game.social


@pytest.mark.parametrize("owned", [1, 7, 10, 11, 40, 137, 5000])
@pytest.mark.parametrize("said", ["all", "nothing", "a digit less", "too many"])
def test_the_amount_is_found_out_whatever_the_list_says(
    game: Game, monkeypatch: pytest.MonkeyPatch, owned: int, said: str
) -> None:
    game.owned, game.counts_shown = {HATRED: owned}, False
    game.market[HATRED] = [(2.5, 10**6)]
    counts = {"all": owned, "a digit less": owned // 10 or None, "too many": 3 * owned}

    def misread(image, entries, place, beside):
        return [entry._replace(count=counts.get(said)) for entry in entries]

    monkeypatch.setattr(exchange, "counted", misread)
    Player(game).says("直接把破空精华换成混沌石")
    assert game.placed == [(HATRED, owned, CHAOS, int(2.5 * owned))]


def test_a_number_in_the_list_saves_time(game: Game) -> None:
    game.owned[DIVINE] = 137
    player = Player(game)
    player.says("把神圣石换成混沌石")
    # One more than the list says is too much, so it is right.
    typed = re.findall(r"拥有 Divine Orb (\d+)（(?:输入|红字)", "\n".join(player.log))
    assert set(typed) == {"138", "137"}


def test_the_game_may_need_a_moment_for_its_answer(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trade, "SOON", 1)
    first, last = {}, []

    def late(seen):
        """What the game fills in comes six pictures after what was typed."""
        if seen.shown == "exchange":
            state = *seen.names.values(), seen.amounts["have"].number
            if game.captures - first.setdefault(state, game.captures) < 6 and last:
                seen.market, seen.amounts["want"] = last
            last[:] = seen.market, seen.amounts["want"]
        return seen

    game.blur = late
    player = Player(game)
    assert "3 种一共 17 个，能换 74 个" in player.says(SELL)
    assert "3 单至少换到 74 个" in player.says("下单")


@pytest.mark.parametrize("ctrl_opens", [True, False])
@pytest.mark.parametrize("hidden", ["", "names", "stash", "both"])
def test_the_way_to_faustus(game: Game, ctrl_opens: bool, hidden: str) -> None:
    game.ctrl_opens = ctrl_opens
    game.names_shown = hidden not in ("names", "both")
    game.stash_open = hidden in ("stash", "both")
    assert Player(game).says("打开浮士德的交易所") == "交易所打开了。"
    assert game.shown == "exchange" and not game.held and not game.stray
    if not hidden:
        # With the key held, no conversation begins.
        clicks = sum(event["kind"] == "LeftMouseUp" for event in game.events)
        assert clicks == (1 if ctrl_opens else 2)


def test_a_conversation_that_has_begun_goes_on(game: Game) -> None:
    game.shown = "talk"
    assert Player(game).says("打开浮士德的交易所") == "交易所打开了。"
    # No key was needed, which would have closed it.
    assert not any(event["kind"] == "KeyDown" for event in game.events)


def test_faustus_is_found_by_what_the_player_has_taught(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another name hides that of Faustus.
    monkeypatch.setattr(game, "labelled", lambda: False)
    said = Player(game).says("去浮士德那里")
    assert "记住这个是浮士德" in said and game.shown == "world"
    assert landmarks.parse_remember("记住这个是福士德") == landmarks.FAUSTUS
    matches = [landmarks.named(landmarks.STASH, (0.3, 0.3))]
    monkeypatch.setattr(landmarks, "match_all", lambda jpeg: matches)
    game.events.clear()
    assert Player(game).says("去浮士德那里") == trade.NOT_FOUND
    # The other thing that was recognized is left alone.
    assert not any("Mouse" in event["kind"] for event in game.events)
    matches.append(landmarks.named(landmarks.FAUSTUS, (0.62, 0.45)))
    assert Player(game).says("去浮士德那里") == "交易所打开了。"


def test_what_covers_the_exchange_is_closed(game: Game) -> None:
    game.shown, game.side = "list", "want"
    assert Player(game).says(SELL).startswith("3 种")
    assert not game.stray


@pytest.mark.parametrize("pitch", [1000, 100, 10])
def test_everything_works_without_letters(game: Game, pitch: int) -> None:
    """An input method can keep the letters for itself. Then the list is looked through page by page, however far the
    game moves it at once."""
    game.letters_arrive, game.pitch = False, pitch
    player = Player(game)
    # The player owns more kinds than fit on one page, and the wanted one is not on the first page either.
    game.owned |= {name: 1 for name in list(ITEMS)[20:120]}
    game.market |= {name: [(1.0, 500)] for name in list(ITEMS)[20:120]}
    game.market["Gilded Fossil"] = [(2, 1000)]
    game.owned["Gilded Fossil"] = 9
    plan = player.says("把化石换成混沌石")
    assert "9 个 Gilded Fossil 能换 18 个混沌石" in plan and trade.SLOW in plan
    assert "没换" not in player.says("下单")
    # No letter was left in the input method, where it would have taken a digit.
    assert not game.stray and not game.kept
    assert game.placed == [("Gilded Fossil", 9, CHAOS, 18)]


@pytest.mark.parametrize("pitch", [1000, 100, 10])
def test_every_item_of_a_long_list_is_found_once(game: Game, pitch: int) -> None:
    # Some lines are on two of the pages.
    game.letters_arrive, game.pitch = False, pitch
    game.owned = {name: 1 for name, kind in ITEMS.items() if kind == "essences"}
    game.market |= {name: [(2, 500)] for name in game.owned}

    def misread(seen):
        """On the second page a letter of many names looks different."""
        if seen.shown == "list" and game.scrolled:
            for number, (name, at) in enumerate(seen.cells):
                if number % 3:
                    seen.cells[number] = name.replace("nce", "nco"), at
        return seen

    game.blur = misread
    player = Player(game)
    # So many are not asked for at once.
    assert f"问价 1/{trade.MOST_KINDS}" in str(
        player.says("把精华换成混沌石") and player.shown
    )
    kinds = [text for text in player.log if text.startswith("列表里有")]
    assert len(eval(kinds[0].partition("：")[2])) == len(game.owned) > 140
    assert sum(event["kind"] == "Scroll" for event in game.events) < 25


@pytest.mark.parametrize("letters_arrive", [True, False])
@pytest.mark.parametrize("owned_tab", [True, False])
def test_the_list_can_still_show_another_category(
    game: Game, letters_arrive: bool, owned_tab: bool
) -> None:
    game.letters_arrive, game.owned_tab = letters_arrive, owned_tab
    game.tab_stays, game.last_tab = True, {"want": "scarabs", "have": "delve"}
    player = Player(game)
    assert "3 种一共 17 个，能换 74 个" in player.says(SELL)
    assert "3 单至少换到 74 个" in player.says("下单")


@pytest.mark.parametrize(
    "words, said",
    [(SELL, "3 种一共 17 个，能换 74 个"), ("浮士德那里神圣石能换多少混沌石", "157.")],
)
def test_an_amount_that_was_typed_before_does_no_harm(
    game: Game, words: str, said: str
) -> None:
    game.shown, game.owned[DIVINE] = "exchange", 5
    game.typed = {"want": "7", "have": "3"}
    assert said in Player(game).says(words)


def test_the_list_can_open_elsewhere(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(exchange, "unfolded", lambda image, known: False)
    assert "3 种一共 17 个，能换 74 个" in Player(game).says(SELL)


def test_without_a_page_of_what_is_owned_a_kind_has_to_be_named(game: Game) -> None:
    game.owned_tab = False
    player = Player(game, "1")
    assert (
        "要换的是哪一类？" in player.says("把裂隙碎片换成混沌石") and not player.asked
    )


def test_places_for_orders_are_made_by_collecting(game: Game) -> None:
    player = Player(game)
    player.says("直接把神圣石换成混沌石")
    for number in range(10):
        game.owned[DIVINE] = 1
        # Nobody buys most of them, so they stay listed.
        game.market[DIVINE] = [(150, 1000 if number == 3 else 0.001)]
        player.says("直接把神圣石换成混沌石")
    assert len(game.orders) == 9
    game.owned[DIVINE] = 1
    player.says("直接把神圣石换成混沌石")
    assert len(game.orders) == 10
    game.owned[DIVINE] = 1
    said = player.says("直接把神圣石换成混沌石")
    assert "10 个订单位置都占满了" in said and len(game.orders) == 10
    # When one of them is finished, it makes room.
    game.orders[4].left, game.orders[4].bought = 0, 150
    assert len(player.trader.plan.lots) == 1
    said = player.says("继续")
    assert "下了 1 单" in said and len(game.orders) == 10 and game.bag[CHAOS] >= 150


def test_a_full_inventory_is_told(game: Game) -> None:
    game.room = 1
    player = Player(game)
    player.says("直接把恐惧精华换成混沌石")
    said = player.says("直接" + SELL)
    assert "背包满了" in said and "都在背包里" not in said
    game.room = 60
    assert "收了 3 单" in player.says("收一下浮士德那里换好的")
    assert game.bag[CHAOS] == 74 and not game.orders
    assert player.says("收一下浮士德那里换好的") == "现在没有换好的订单。"


@pytest.mark.parametrize("right_takes", [1, 0])
def test_what_was_bought_can_be_taken_stack_by_stack(
    game: Game, right_takes: int
) -> None:
    game.right_takes = right_takes
    game.owned, game.market[HATRED] = {HATRED: 60}, [(2.5, 1000)]
    # Eight stacks of 20 at most.
    assert "都在背包里" in Player(game).says("直接" + SELL)
    assert game.bag == {CHAOS: 150} and not game.orders


def test_nobody_waits_for_older_orders(game: Game) -> None:
    older = Listing(CHAOS, "Ambush Scarab", 50, 5)
    game.orders.append(older)
    player = Player(game)
    player.says(SELL)
    assert (
        player.says("下单")
        == "换好了，3 单至少换到 74 个混沌石，都在背包里。说“放回仓库”我就去放。"
    )
    assert game.orders == [older] and not older.bought


def test_what_is_left_of_a_finished_order_is_taken_too(game: Game) -> None:
    # Two pieces are paid better, so that all that was asked for is there before the last one is sold.
    game.gives_back, game.market[HATRED] = True, [(3, 6), (2, 5000)]
    game.owned = {HATRED: 12}
    said = Player(game).says("直接把破空精华换成混沌石")
    assert (
        said == "换好了，1 单至少换到 24 个混沌石，都在背包里。说“放回仓库”我就去放。"
    )
    assert game.bag == {CHAOS: 24, HATRED: 1} and not game.orders


@pytest.mark.parametrize(
    "want, have", [(DIVINE, CHAOS), (HATRED, CHAOS), (CHAOS, WOE), (WOE, HATRED)]
)
def test_items_can_change_sides(game: Game, want: str, have: str) -> None:
    """The player has bought something before, so that the item that is wanted now stands on the other side."""
    game.chosen = {"want": want, "have": have}
    player = Player(game)
    assert f"12 个 {spoken(HATRED)} 能换 30 个混沌石" in player.says(
        "把破空精华换成混沌石"
    )
    assert "没换" not in player.says("下单")
    assert [have for have, *_ in game.placed] == [HATRED, WOE]


# ---- What can go wrong


OFFER = trade.Lot(HATRED, 12, 30)
WINDOW = exchange.Exchange(
    exchange.Place((0, 0), 1, (1, 1)),
    {"want": CHAOS, "have": HATRED},
    {
        "want": exchange.Amount(30, exchange.TYPED),
        "have": exchange.Amount(12, exchange.TYPED),
    },
    "2.50:1",
    "2.50:1",
    750,
    True,
    0,
)


@pytest.mark.parametrize(
    "change, reason",
    [
        ({}, ""),
        ({"names": {"want": CHAOS, "have": WOE}}, "选中的物品不对"),
        ({"names": {"want": DIVINE, "have": HATRED}}, "选中的物品不对"),
        ({"have": (12, exchange.SHORT)}, "数量不够了"),
        ({"have": (13, exchange.TYPED)}, "数量没填对"),
        ({"want": (29, exchange.TYPED)}, "数量没填对"),
        ({"want": (30, exchange.FILLED)}, "下单按钮是灰的，可能金币不够"),
        ({"lit": False}, "下单按钮是灰的，可能金币不够"),
        ({"own": "2.40:1"}, "比例和数量对不上"),
    ],
)
def test_the_window_is_checked_before_an_order(change: dict, reason: str) -> None:
    amounts = {
        side: exchange.Amount(*change.pop(side)) if side in change else amount
        for side, amount in WINDOW.amounts.items()
    }
    window = WINDOW._replace(amounts=amounts, **change)
    assert trade.wrong(window, OFFER, CHAOS) == reason


@pytest.mark.parametrize("why", ["stuck", "absent"])
@pytest.mark.parametrize("when", ["the price", "the order"])
def test_an_item_that_cannot_be_chosen_does_not_stop_the_others(
    game: Game, when: str, why: str
) -> None:
    player = Player(game)
    begins = "列表里有" if when == "the price" else "下单"

    def fail(seen):
        """It is still there when the list is looked through."""
        if any(text.startswith(begins) for text in player.log):
            setattr(game, why, {HATRED})
        return seen

    game.blur = fail
    said = player.says(SELL)
    assert ("有 1 种没看清价钱，也不动" in said) == (when == "the price")
    said = player.says("下单")
    assert "2 单至少换到 44 个混沌石" in said
    assert (f"有 1 种没换：{spoken(HATRED)}：没选上" in said) == (when == "the order")
    assert [have for have, *_ in game.placed] == [HORROR, WOE]
    # The list was closed before the next one was looked for, so nothing in it was chosen by mistake.
    assert game.picked - {HATRED} == {CHAOS, HORROR, WOE}


def test_if_nothing_can_be_chosen_it_stops_soon(game: Game) -> None:
    game.stuck = {HATRED, WOE, HORROR}
    player = Player(game)
    assert player.says(SELL) == "价钱一种都没看清，我先停下来。"
    game.stuck = set()
    player.says(SELL)
    # The last one is still in its box, so it would not have to be chosen.
    game.stuck, game.chosen["have"] = {HATRED, WOE, HORROR}, ""
    said = player.says("下单")
    assert "连着两种都没下成" in said and trade.AGAIN in said and not game.placed
    game.stuck = set()
    assert "1 单" in player.says("继续换") and len(game.placed) == 1


def test_an_order_that_does_not_appear_is_not_placed_again(game: Game) -> None:
    player = Player(game)
    player.says(SELL)
    game.refuses = True
    said = player.says("下单")
    assert f"没看到 {spoken(HORROR)} 的订单" in said and trade.AGAIN in said
    game.refuses = False
    player.says("继续换")
    assert [have for have, *_ in game.placed] == [HATRED, WOE]


def test_too_little_gold_is_told(game: Game) -> None:
    game.gold = 800
    player = Player(game)
    player.says(SELL)
    # The first order costs 1000 and the second one 750.
    said = player.says("下单")
    assert f"{spoken(HORROR)}：下单按钮是灰的，可能金币不够" in said
    assert [have for have, *_ in game.placed] == [HATRED]


@pytest.mark.parametrize("now, price", [(2.45, 29), (2.0, 30), (3.0, 36)])
def test_the_price_moves_before_the_order(game: Game, now: float, price: int) -> None:
    player = Player(game)
    game.owned = {CHAOS: 100, HATRED: 12}
    assert "能换 30 个混沌石" in player.says(SELL)
    game.market[HATRED] = [(now, 1000)]
    said = player.says("下单")
    # A little less is taken, and for much less nothing is sold: the order waits at the price that was agreed to.
    assert game.placed == [(HATRED, 12, CHAOS, price)]
    assert ("还有 1 单挂着等人买" in said) == (now == 2.0)


def test_items_that_are_gone_are_not_sold(game: Game) -> None:
    player = Player(game)
    player.says(SELL)
    game.owned[HATRED] = 5
    assert f"{spoken(HATRED)}：数量不够了" in player.says("下单")
    assert [have for have, *_ in game.placed] == [HORROR, WOE]


def test_nothing_beside_the_window_is_clicked(game: Game) -> None:
    hands = trade.Hands(game, GAME[0])
    for at in ((0.5, 1.02), (-0.1, 0.5)):
        with pytest.raises(trade.Trouble, match="不在游戏窗口里"):
            asyncio.run(hands.click(at))
    assert not game.events


def test_a_glance_is_quick_and_not_kept(game: Game) -> None:
    hands = trade.Hands(game, GAME[0])
    image, frame = Image.new("RGB", (8, 6)), (1.0, 2.0, 800.0, 600.0)
    seen = SimpleNamespace(image=image, pointer=(0.2, 0.3), frame=frame)
    game.view = lambda process: seen
    assert asyncio.run(hands.glance()) is image
    assert (hands.pointer, hands.frame, hands.jpeg) == ((0.2, 0.3), frame, b"")

    def black(process: int) -> None:
        raise RuntimeError("截到的画面是全黑的")

    game.view = black
    with pytest.raises(trade.Away, match="截不到游戏画面"):
        asyncio.run(hands.glance())
    game.front = 77, "Safari"
    with pytest.raises(trade.Away, match="游戏不在最前面了"):
        asyncio.run(hands.glance())


@pytest.mark.parametrize("pictures", range(1, 100, 7))
def test_nothing_is_done_to_another_app(game: Game, pictures: int) -> None:
    """The player switches to another app at any time."""

    def switch(seen):
        if game.captures == pictures:
            game.front = 77, "Safari"
            monitor.append(len(game.events))
        return seen

    monitor: list[int] = []
    game.blur = switch
    player = Player(game)
    said = player.says("直接" + SELL)
    assert "游戏不在最前面了" in said
    # What was begun is ended: a key that is down comes up.
    assert all(event["kind"] == "KeyUp" for event in game.events[monitor[0] :])
    assert not game.held


@pytest.mark.parametrize("pictures", range(1, 100, 7))
def test_a_tap_of_the_key_stops_it_at_any_time(game: Game, pictures: int) -> None:
    player = Player(game)

    async def play() -> None:
        task = asyncio.create_task(
            player.trader.answer("直接" + SELL, GAME[0], player.begin)
        )

        def tap(seen):
            if game.captures == pictures:
                task.get_loop().call_soon_threadsafe(task.cancel)
            return seen

        game.blur = tap
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()

    asyncio.run(play())
    game.blur = lambda seen: seen
    assert not game.held
    # It goes on where it was. Nothing is sold twice, and only what was asked for.
    player.says("继续换")
    player.says("下单")
    sold = [have for have, *_ in game.placed]
    assert len(sold) == len(set(sold)) and set(sold) <= {HATRED, WOE, HORROR}
    assert len(sold) >= 2


def test_it_ends_after_a_while(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    player = Player(game)
    monkeypatch.setattr(trade, "MOST_SECONDS", 0.01)
    assert player.says(SELL) == trade.TOO_LONG
    monkeypatch.setattr(trade, "MOST_SECONDS", 900)
    assert "3 种一共 17 个" in player.says("继续换")


def test_without_the_text_recognition_it_says_what_is_missing(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ocr, "ready", lambda: False)
    player = Player(game)
    assert player.says(SELL) == trade.UNREADABLE and ocr.MISSING in player.log
    # Whatever is not surely about the exchange goes on to the model.
    assert player.says("神圣石现在能换多少混沌石") is None
    assert not player.begun and not game.captures


# ---- Talking about a plan


@pytest.mark.parametrize(
    "words, order",
    [
        ("好", False),
        ("可以", False),
        ("继续", False),
        ("下单", True),
        ("行，换吧", True),
    ],
)
def test_a_mere_yes_after_other_talk_places_no_order(
    game: Game, words: str, order: bool
) -> None:
    player = Player(game)
    player.says(SELL)
    assert player.says("这张图能打吗") is None
    said = player.says(words)
    assert (said is not None) == order == bool(game.placed)
    if not order:
        # The plan still waits.
        assert player.says("算了") is None
        assert "换好了" in player.says("下单")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The time, which stands still until a test moves it."""
    clock = [1000.0]
    monkeypatch.setattr(trade.time, "monotonic", lambda: clock[0])
    for name in ("SOON", "WALK", "FILL"):
        monkeypatch.setattr(trade, name, -1)
    return clock


def test_an_old_plan_is_asked_for_again(game: Game, clock: list[float]) -> None:
    player = Player(game)
    player.says(SELL)
    player.says("憎恨的别卖")
    clock[0] += trade.PLAN_SECONDS + 1
    # A mere yes is not taken for one after so long a time.
    assert player.says("好") is None
    game.market[HORROR] = [(30, 1000)]
    said = player.says("下单")
    # Only what was left of the plan.
    assert said.startswith(trade.STALE) and not game.placed
    assert (
        f"2 个 {spoken(HORROR)} 能换 60 个混沌石，3 个 {spoken(WOE)} 能换 4 个" in said
    )
    assert "换好了" in player.says("好")


def test_what_is_added_makes_no_plan_younger(game: Game, clock: list[float]) -> None:
    player = Player(game)
    player.says(SELL)
    clock[0] += trade.PLAN_SECONDS - 5
    # These are in it already.
    assert "3 种一共 17 个，能换 74 个" in player.says("破空精华也换了")
    clock[0] += 10
    assert player.says("下单").startswith(trade.STALE) and not game.placed


def test_nothing_is_added_to_an_old_plan(more: Game, clock: list[float]) -> None:
    player = Player(more)
    player.says(SELL)
    clock[0] += trade.PLAN_SECONDS + 1
    assert player.says("圣甲虫也换了").startswith("4 个 Ambush Scarab 能换 24 个")


def test_after_some_time_nothing_is_done_without_asking(
    game: Game, clock: list[float]
) -> None:
    player = Player(game)

    def leave(seen):
        if player.trader.plan:
            game.front = (7, "Finder com.apple.finder")
        return seen

    game.blur = leave
    assert "不在最前面" in player.says("直接" + SELL) and not game.placed
    game.blur, game.front = (lambda seen: seen), GAME
    clock[0] += trade.PLAN_SECONDS + 1
    assert player.says("下单").startswith(trade.STALE) and not game.placed


@pytest.mark.parametrize("words", ["再试一次", "好了", "重新来", "继续换"])
def test_a_request_can_be_tried_again(game: Game, words: str) -> None:
    game.names_shown = False
    game.stash_open = True
    player = Player(game)
    faustus, game.person = game.person, lambda: (9, 9)
    assert player.says(SELL) == trade.NOT_FOUND
    # The last picture is kept, so that somebody can find out why.
    (picture,) = trade.FOLDER.iterdir()
    assert picture.name in player.log[-1] and Image.open(picture).size
    game.person = faustus
    assert "3 种一共 17 个" in player.says(words)


def test_a_picture_that_cannot_be_taken(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture, tries = game.capture, []

    def shaky(process: int, cursor: bool):
        tries.append(process)
        return capture(process) if len(tries) % 2 == 0 else 1 / 0

    player = Player(game)
    monkeypatch.setattr(game, "capture", shaky)
    assert "3 种一共 17 个，能换 74 个" in player.says(SELL)
    monkeypatch.setattr(game, "capture", lambda process, cursor: 1 / 0)
    assert player.says(SELL) == "截不到游戏画面，我先停下来。"


def test_a_single_wrong_reading_does_no_harm(game: Game) -> None:
    def flicker(seen):
        """Every third picture has another price, and all that is in it agrees."""
        if seen.shown == "exchange" and game.captures % 3 == 0:
            give, get = seen.amounts["have"], seen.amounts["want"]
            if give.number and get.state == exchange.FILLED:
                seen.market = "99:1"
                seen.amounts["want"] = get._replace(number=99 * give.number)
        return seen

    game.blur = flicker
    player = Player(game)
    assert "3 种一共 17 个，能换 74 个" in player.says(SELL)
    assert "3 单至少换到 74 个" in player.says("下单")


@pytest.mark.parametrize(
    "words, left",
    [
        ("憎恨的别卖", [HORROR, WOE]),
        ("把憎恨的留着", [HORROR, WOE]),
        ("去掉憎恨精华", [HORROR, WOE]),
        ("只卖憎恨的", [HATRED]),
        ("只换破空的，憎恨的不要", [WOE]),
        ("破空的不换了", [HORROR]),
        ("把破空憎恨和极恐都去掉", [WOE]),
    ],
)
def test_something_is_taken_out_of_a_plan(
    game: Game, words: str, left: list[str]
) -> None:
    player = Player(game)
    player.says(SELL)
    pictures = game.captures
    assert player.says(words).endswith(trade.CONFIRM) and game.captures == pictures
    # The rules know these names, so the model cannot take the wrong ones.
    assert player.says("下单") and not player.asked
    assert [have for have, *_ in game.placed] == left


@pytest.mark.parametrize(
    "words, sold",
    [
        ("圣甲虫别卖", [(DIVINE, 5), (HATRED, 12), (WOE, 3)]),
        ("不卖精华了", [(DIVINE, 5), ("Ambush Scarab", 4)]),
        ("除了神圣石都卖", [(HATRED, 12), ("Ambush Scarab", 4), (WOE, 3)]),
        ("只卖圣甲虫和憎恨精华", [(HATRED, 12), ("Ambush Scarab", 4)]),
        ("只卖神圣石", [(DIVINE, 5)]),
        ("只卖一半，圣甲虫别卖", [(DIVINE, 3), (HATRED, 6), (WOE, 2)]),
        ("圣甲虫别卖，其他的都卖了", [(DIVINE, 5), (HATRED, 12), (WOE, 3)]),
    ],
)
def test_whole_kinds_are_taken_out_of_a_plan(
    more: Game, words: str, sold: list
) -> None:
    player = Player(more)
    player.says("把破空精华、圣甲虫和神圣石换成混沌石")
    assert player.says(words).endswith(trade.CONFIRM) and not more.placed
    player.says("下单")
    assert [(have, give) for have, give, *_ in more.placed] == sold
    assert not player.asked


def test_only_the_valuable_ones_of_a_plan(more: Game) -> None:
    player = Player(more, "1,2")
    player.says("把精华和圣甲虫换成混沌石")
    # Which essences are worth a lot is known, and of all other items only the model can tell.
    assert spoken(SCREAMING) not in player.says("只卖高价值精华")
    assert not player.asked and len(player.trader.plan.lots) == 3
    player.says("只卖值钱的")
    assert "只卖值钱的" in player.asked[0]
    player.says("下单")
    assert [have for have, *_ in more.placed] == [HORROR, HATRED]


@pytest.mark.parametrize(
    "words, reply, left",
    [
        ("最便宜的别卖", "1,2", [HORROR, HATRED]),
        ("把最便宜的留着", "1、2", [HORROR, HATRED]),
        ("只卖第二种", "<think>1 是极恐</think>\n2", [HATRED]),
        ("最贵的一个别卖", "2,3", [HATRED, WOE]),
        ("去掉最后一个", "1-2", [HORROR, HATRED]),
        ("去掉最后一个", "编号：1 到 2", [HORROR, HATRED]),
    ],
)
def test_the_model_takes_something_out_of_a_plan(
    game: Game, words: str, reply: str, left: list[str]
) -> None:
    player = Player(game, reply)
    player.says(SELL)
    pictures = game.captures
    # A number in these words says nothing about the amounts, so the prices are still the same.
    assert player.says(words).endswith(trade.CONFIRM) and game.captures == pictures
    assert player.asked[0].startswith("玩家本来要卖这些物品") and len(player.asked) == 1
    for number, (name, amounts) in enumerate(
        ((HORROR, "2 个换 40 个"), (HATRED, "12 个换 30 个"), (WOE, "3 个换 4 个")), 1
    ):
        assert f"\n{number}. {name}（{spoken(name)}，{amounts}）\n" in player.asked[0]
    assert f"“{words}”" in player.asked[0]
    player.says("下单")
    assert [have for have, *_ in game.placed] == left


@pytest.mark.parametrize("reply", ["", "都卖", "1,4", "7"])
def test_an_answer_of_no_use_changes_nothing(game: Game, reply: str) -> None:
    player = Player(game, reply)
    player.says(SELL)
    assert "没听懂" in player.says("最便宜的别卖")
    player.says("下单")
    assert len(game.placed) == 3


@pytest.mark.parametrize(
    "words, amounts",
    [
        ("每种留一个", [(HATRED, 11), (WOE, 2), (HORROR, 1)]),
        ("只卖一半", [(HORROR, 1), (HATRED, 6), (WOE, 2)]),
        ("每种卖两个", [(HORROR, 2), (HATRED, 2), (WOE, 2)]),
        ("单价两个混沌石以上的才卖", [(HORROR, 2), (HATRED, 12)]),
        ("一半能换多少", [(HORROR, 1), (HATRED, 6), (WOE, 2)]),
    ],
)
def test_the_amounts_of_a_plan_can_be_changed(
    game: Game, words: str, amounts: list
) -> None:
    game.market[WOE] = [(1.5, 1000)]
    player = Player(game)
    player.says(SELL)
    # The prices are asked for again, and nothing is placed without another yes.
    assert player.says(words).endswith(trade.CONFIRM) and not game.placed
    player.says("下单")
    assert sorted((have, give) for have, give, *_ in game.placed) == sorted(amounts)
    assert not player.asked


def test_what_was_too_cheap_can_be_sold_after_all(game: Game) -> None:
    game.owned |= {"Ambush Scarab": 4, "Breach Scarab of Splintering": 9}
    game.market["Ambush Scarab"] = [(6, 100)]
    game.market["Breach Scarab of Splintering"] = [(0.5, 100)]
    player = Player(game)
    assert "有 1 种太便宜" in player.says("把单价一个混沌石以上的圣甲虫换掉")
    assert "9 个 Ambush" not in player.says("便宜的也卖了")
    player.says("下单")
    assert [(have, give) for have, give, *_ in game.placed] == [
        ("Ambush Scarab", 4),
        # Eight of them bring as much as nine.
        ("Breach Scarab of Splintering", 8),
    ]


def test_a_plan_can_become_empty_or_something_else(game: Game) -> None:
    player = Player(game, "0")
    player.says(SELL)
    assert player.says("这些别卖") == trade.NOTHING_LEFT
    assert player.says("下单") == trade.NO_PLAN and not game.placed
    # The plan has none of these, so they are a new request.
    player.says(SELL)
    assert "40 个 悲痛之咆哮精华 能换 8 个混沌石" in player.says("只卖咆哮精华")


def test_something_is_added_and_something_else_taken_out(more: Game) -> None:
    player = Player(more)
    player.says("把破空精华换成混沌石")
    said = player.says("把圣甲虫也换了，憎恨的别卖")
    assert f"4 个 Ambush Scarab 能换 24 个混沌石，3 个 {spoken(WOE)}" in said
    assert spoken(HATRED) not in said


def test_more_can_be_added_to_a_plan(game: Game) -> None:
    game.owned |= {"Ambush Scarab": 4, "Gilded Fossil": 2}
    game.market |= {"Ambush Scarab": [(6, 100)], "Gilded Fossil": [(3, 100)]}
    player = Player(game)
    player.says(SELL)
    assert "4 种一共 21 个，能换 98 个混沌石" in player.says("圣甲虫也换了")
    # Without such a word it is a new plan.
    assert "2 个 Gilded Fossil 能换 6 个" in player.says("把化石换成混沌石")
    # If there is nothing to add, the plan stays as it was.
    game.owned.pop("Ambush Scarab")
    assert "没看到能换的圣甲虫" in player.says("圣甲虫也换了")
    game.owned["Ambush Scarab"] = 4
    assert "换好了，1 单" in player.says("下单")
    # And another item that is wanted needs another plan.
    player.says(SELL)
    game.market[DIVINE] = [(2, 1000)]
    said = player.says("还有，把圣甲虫换成神圣石")
    assert "4 个 Ambush Scarab 能换 12 个神圣石" in said


@pytest.fixture
def more(game: Game) -> Game:
    """The same player with scarabs, fossils and Divine Orbs."""
    game.owned |= {"Ambush Scarab": 4, "Gilded Fossil": 2, DIVINE: 5}
    game.market |= {"Ambush Scarab": [(6, 100)], "Gilded Fossil": [(3, 100)]}
    return game


@pytest.mark.parametrize(
    "words, sold",
    [
        ("把高价值精华、圣甲虫和化石都换成混沌石", [HORROR, HATRED, "Ambush Scarab", "Gilded Fossil", WOE]),
        ("把精华都换成混沌石，咆哮精华别卖", [HORROR, HATRED, WOE]),
        ("精华和圣甲虫换成混沌石，破空的留着", [HORROR, "Ambush Scarab", SCREAMING]),
        ("除了破空精华都换成混沌石", [HORROR, SCREAMING]),
        ("把神圣石和圣甲虫换成混沌石", [DIVINE, "Ambush Scarab"]),
    ],
)  # fmt: skip
def test_several_kinds_and_what_stays(more: Game, words: str, sold: list) -> None:
    player = Player(more)
    player.says(words)
    player.says("下单")
    # No model is needed for any of it.
    assert [have for have, *_ in more.placed] == sold and not player.asked


def test_what_was_not_found_or_understood_is_told(more: Game) -> None:
    player = Player(more)
    said = player.says("把化石和圣油换成混沌石")
    assert "2 个 Gilded Fossil 能换 6 个" in said and "没看到能换的圣油。" in said
    said = player.says("把神圣石跟绿帽子换成混沌石")
    assert "5 个 神圣石 能换 787 个" in said and "“绿帽子”我没听懂" in said


@pytest.mark.parametrize("words", ["除了神圣石都换成混沌石", "都换成混沌石"])
def test_not_everything_is_sold_at_once(more: Game, words: str) -> None:
    player = Player(more, "1,2,3,4,5,6")
    assert "要拿什么换混沌石？" in player.says(words) and not player.asked
    # Nobody has gone to Faustus for this.
    assert more.shown == "world" and not player.begun


def test_what_is_given_can_be_said_afterwards(more: Game) -> None:
    player = Player(more)
    assert "要拿什么换神圣石？" in player.says("帮我换十个神圣石")
    more.owned[CHAOS] = 2000
    said = player.says("混沌石")
    assert "1575 个 混沌石 能换 10 个神圣石" in said
    # With a plan at hand, this can only be about that.
    assert player.says("帮我批量兑换通货") == said
    assert player.says("算了") == "好，不换了。"
    assert "要拿什么换混沌石？" in player.says("帮我批量兑换通货")
    # Something else was said in between.
    assert player.says("这个怪怎么打") is None
    assert "2 个 Gilded Fossil 能换 6 个混沌石" in player.says("拿化石换")
    assert player.says("算了") == "好，不换了。" and player.says("化石") is None


@pytest.mark.parametrize(
    "words, sold",
    [
        ("憎恨和悲痛", [HATRED, SCREAMING, WOE]),
        ("破空的", [HATRED, WOE]),
        ("除了憎恨的精华都换", [HORROR, SCREAMING, WOE]),
        ("圣甲虫，还有化石", ["Ambush Scarab", "Gilded Fossil"]),
    ],
)
def test_an_answer_of_a_few_words(more: Game, words: str, sold: list) -> None:
    player = Player(more)
    assert "要拿什么换混沌石？" in player.says("帮我批量兑换通货")
    # Words that name nothing are no answer.
    assert player.says("前面有好多怪啊") is None and more.shown == "world"
    player.says("帮我批量兑换通货")
    assert player.says(words).endswith(trade.CONFIRM)
    player.says("下单")
    assert [have for have, *_ in more.placed] == sold and not player.asked


@pytest.mark.parametrize(
    "words, sold",
    [
        # One Divine Orb is worth 157.5 Chaos Orbs, and 90 pieces at 6 of these are worth three.
        ("把单价两个混沌石以上的圣甲虫换成神圣石", ["Ambush Scarab"]),
        ("把高价值圣甲虫换成神圣石", ["Ambush Scarab"]),
        ("把圣甲虫换成神圣石", ["Ambush Scarab", "Breach Scarab of Splintering"]),
        ("把单价九个混沌石以上的圣甲虫换成神圣石", []),
    ],
)
def test_a_price_is_named_in_chaos_orbs(more: Game, words: str, sold: list) -> None:
    more.owned |= {"Ambush Scarab": 90, "Breach Scarab of Splintering": 900}
    more.market |= {
        "Ambush Scarab": [(6, 100000)],
        "Breach Scarab of Splintering": [(0.5, 100000)],
    }
    player = Player(more)
    said = player.says(words)
    assert (f"有 {2 - len(sold)} 种太便宜" in said) == (len(sold) < 2)
    if sold:
        # The price still counts when the plan is asked for again.
        assert "能换" in player.says("每种留十个")
        player.says("下单")
    assert [have for have, *_ in more.placed] == sold
    assert {want for *_, want, _ in more.placed} <= {DIVINE}


def test_nothing_is_compared_with_an_unknown_price(more: Game) -> None:
    more.market[DIVINE] = []
    player = Player(more)
    assert "神圣石的价钱没看清" in player.says("把高价值圣甲虫换成神圣石")
    assert not player.trader.plan


def test_valuable_essences_are_sold_even_if_they_bring_little(game: Game) -> None:
    game.owned, game.market[WOE] = {WOE: 9}, [(0.5, 1000)]
    said = Player(game).says(SELL)
    assert f"{spoken(WOE)} 能换 4 个混沌石" in said
    assert "高价值的精华我按破空和没有等级的算。" in said
    assert "我按" not in Player(game).says("把破空精华换成混沌石")


@pytest.mark.parametrize(
    "words, placed",
    [
        ("用混沌石换两个神圣石", [(CHAOS, 315, DIVINE, 2)]),
        ("把混沌石换成 9 个神圣石", [(CHAOS, 945, DIVINE, 6)]),
        ("把精华换成五十个混沌石", [(HATRED, 12, CHAOS, 30), (HORROR, 1, CHAOS, 20)]),
        ("把一半混沌石换成神圣石", [(CHAOS, 473, DIVINE, 3)]),
        ("把 2 个神圣石换成 310 个混沌石", [(DIVINE, 2, CHAOS, 315)]),
        ("把 2 个神圣石换成 330 个混沌石", []),
    ],
)  # fmt: skip
def test_so_many_as_are_wanted(more: Game, words: str, placed: list) -> None:
    more.owned |= {CHAOS: 1000}
    more.owned.pop(SCREAMING), more.owned.pop(WOE)
    player = Player(more)
    said = player.says(words)
    assert ("凑不够 9 个" in said) == ("9 个" in words)
    assert ("太便宜" in said) == (not placed)
    player.says("下单")
    assert more.placed == placed


def test_the_plan_can_be_made_for_another_item(more: Game) -> None:
    more.owned |= {"Ambush Scarab": 90}
    more.market["Ambush Scarab"] = [(6, 1000)]
    player = Player(more)
    player.says("把圣甲虫换成混沌石")
    # What is wanted is said once more: this is not taken for a yes.
    assert "540 个混沌石" in player.says("都换成混沌石吧") and not more.placed
    assert "3 个神圣石" in player.says("不要换成混沌石，换成神圣石")
    # Whoever names nothing means the same item as before.
    player.reply = "1"
    assert "3 个神圣石" in player.says("只卖伏击的")
    player.says("下单")
    assert [(have, want) for have, _, want, _ in more.placed] == [
        ("Ambush Scarab", DIVINE)
    ]


def test_some_are_taken_out_and_the_rest_is_for_another_item(more: Game) -> None:
    more.owned |= {HATRED: 1200, WOE: 900}
    player = Player(more)
    player.says("把破空和特殊精华换成混沌石")
    said = player.says("憎恨的不要换，其他的换成神圣石")
    assert "神圣石" in said and spoken(HATRED) not in said and not player.asked
    player.says("下单")
    assert [(have, want) for have, _, want, _ in more.placed] == [(WOE, DIVINE)]


def test_a_waiting_plan_does_not_keep_from_other_things(game: Game) -> None:
    player = Player(game)
    game.owned[DIVINE] = 1
    assert "换好了" not in player.says("直接把神圣石换成混沌石，留一个")
    player.says(SELL)
    assert player.says("打开浮士德的交易所") == "交易所打开了。"
    assert player.says("收一下浮士德那里换好的") == "现在没有换好的订单。"
    assert "157" in player.says("浮士德那里神圣石能换多少混沌石")
    # What is to be ordered was last said some time ago, so it is said again.
    assert "3 种一共 17 个" in player.says("下单") and not game.placed
    assert "换好了，3 单" in player.says("下单")


def test_what_was_taken_out_stays_out(game: Game) -> None:
    player = Player(game)
    player.says(SELL)
    assert spoken(HATRED) not in player.says("憎恨的别卖")
    # This would bring back what has just been taken out, if it were a new request.
    said = player.says("只卖破空精华")
    assert said.startswith(f"3 个 {spoken(WOE)} 能换 4 个混沌石。")
    assert spoken(HATRED) not in said and not player.asked


def test_what_is_not_in_the_plan_is_a_new_request(game: Game) -> None:
    player = Player(game, "1")
    player.says(SELL)
    # The rules know all of this, so the model does not choose from the plan.
    said = player.says("把精华都换成混沌石，破空的别卖")
    assert spoken(SCREAMING) in said and spoken(HORROR) in said and not player.asked
    # And here it chooses from everything there is.
    player.says("把裂隙碎片换成混沌石")
    assert HATRED in player.asked[0] and SCREAMING in player.asked[0]


def test_a_new_request_takes_the_place_of_a_plan(more: Game) -> None:
    player = Player(more)
    player.says("把圣甲虫换成混沌石")
    # None of these is about the plan alone, so the model is not asked what is left of it.
    said = player.says("不换圣甲虫了，把化石换成混沌石")
    assert "2 个 Gilded Fossil 能换 6 个混沌石" in said and "Scarab" not in said
    said = player.says("把精华都换成混沌石，咆哮的别卖")
    assert "3 种一共 17 个" in said and not player.asked


def test_the_model_does_not_choose_from_what_is_wanted(game: Game) -> None:
    game.shows_both, game.counts_shown = True, False
    game.owned |= {CHAOS: 500}
    player = Player(game, "1")
    player.says("把所有垃圾换成混沌石")
    assert HATRED in player.asked[0]
    assert CHAOS not in player.asked[0].partition("物品：")[2].partition("挑出")[0]


def test_the_model_chooses_if_no_rule_knows_the_words(game: Game) -> None:
    player = Player(game, "2")
    said = player.says("把加冰伤的精华换成混沌石")
    listed = player.asked[0]
    assert "把加冰伤的精华换成混沌石" in listed and "Deafening 破空" in listed
    names = re.findall(r"^\d+\. (.*)（(.*)）$", listed, re.MULTILINE)
    assert dict(names) == {it: spoken(it) for it in (HATRED, WOE, HORROR, SCREAMING)}
    assert names[1][1] in said


def test_without_a_yes_only_what_is_certain_is_sold(game: Game) -> None:
    player = Player(game, "1")
    said = player.says("直接把加冰伤的精华换成混沌石")
    assert said.endswith(trade.NOT_SURE + trade.CONFIRM) and not game.placed
    player.says("算了")
    # Neither does a rule know what else is worth a lot.
    said = player.says("直接把值钱的换成混沌石")
    assert said.endswith(trade.NOT_SURE + trade.CONFIRM) and not game.placed
    player.says("算了")
    # The name of what is wanted is the model's choice here.
    player.reply = CHAOS
    said = player.says("直接把破空憎恨换成那个灰的")
    assert said.endswith(trade.NOT_SURE + trade.CONFIRM) and not game.placed
    player.says("算了")
    # But the rules know all of this.
    assert "换好了，1 单" in player.says("直接把破空憎恨换成混沌石")
    assert game.placed == [(HATRED, 12, CHAOS, 30)]


def test_what_was_left_out_is_told_without_a_yes_too(more: Game) -> None:
    more.owned["Breach Scarab of Splintering"] = 1
    more.market["Breach Scarab of Splintering"] = [(0.5, 1000)]
    said = Player(more).says("直接把圣甲虫和圣油换成混沌石")
    assert said.startswith("换好了，1 单至少换到 24 个混沌石")
    assert "有 1 种太便宜，留着不动。" in said and "没看到能换的圣油。" in said


def test_other_kinds_are_found_beside_some_essences(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In a long list these essences are looked for by their tier, which no scarab has."""
    scarabs = KINDS["圣甲虫"]
    monkeypatch.setattr(faustus, "ITEMS", ITEMS | dict.fromkeys(scarabs, "scarabs"))
    last = scarabs[-1]
    game.owned = {"Shrieking Essence of Woe": 3, last: 2}
    game.owned_tab = False
    game.market = {name: [(5, 1000)] for name in game.owned}
    player = Player(game)
    player.says("把尖啸精华和圣甲虫换成混沌石")
    player.says("下单")
    assert {have for have, *_ in game.placed} == {"Shrieking Essence of Woe", last}


def test_a_few_essences_need_no_other_word(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    scarabs = KINDS["圣甲虫"]
    monkeypatch.setattr(faustus, "ITEMS", ITEMS | dict.fromkeys(scarabs, "scarabs"))
    game.owned |= dict.fromkeys(scarabs, 1)
    player = Player(game)
    assert "2 种一共 15 个" not in player.says("把破空精华换成混沌石")
    # All essences of the player are on one page, once these are all that is listed.
    assert game.searched & {"essence", "deafening"} == {"essence"}


@pytest.mark.parametrize("letters_arrive", [False, True])
def test_single_essences_are_found_among_many(game: Game, letters_arrive: bool) -> None:
    game.letters_arrive = letters_arrive
    essences = [name for name in ITEMS if "Essence of" in name]
    game.owned = dict.fromkeys(essences, 3)
    game.market = {name: [(5, 1000)] for name in essences}
    player = Player(game)
    player.says("把破空憎恨和尖啸悲痛还有极恐换成混沌石")
    # Each mood fits on a page, so nothing has to be scrolled.
    scrolled = any(event["kind"] == "Scroll" for event in game.events)
    assert scrolled != letters_arrive
    if letters_arrive:
        assert {"hatred", "woe", "horror"} <= game.searched
    player.says("下单")
    assert {have for have, *_ in game.placed} == {
        HATRED,
        "Shrieking Essence of Woe",
        HORROR,
    }
    assert not player.asked


@pytest.mark.parametrize(
    "reply, said", [("Exalted Orb", "崇高石"), ("0", "英文名"), ("不知道", "英文名")]
)
def test_the_wanted_item_can_have_another_name(
    game: Game, reply: str, said: str
) -> None:
    game.market["Exalted Orb"] = [(12, 1000)]
    player = Player(game, reply)
    assert said in player.says("把破空精华换成那个金色的")
    assert "那个金色的" in player.asked[0]


def test_what_the_model_has_chosen_stays(game: Game) -> None:
    game.market["Exalted Orb"] = [(12, 1000)]
    player = Player(game, "Exalted Orb")
    player.says("把破空精华换成那个金色的")
    # It is not asked again if only the amounts change.
    assert "10 个 憎恨之破空精华 能换 2 个崇高石" in player.says("每种留两个")
    assert len(player.asked) == 1
    player.reply = "1"
    player.says("把加冰伤的精华换成混沌石")
    said = player.says("每种留一个")
    assert "能换" in said and "没听懂" not in said and len(player.asked) == 2


def test_so_many_kinds_at_once(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trade, "MOST_KINDS", 2)
    said = Player(game).says(SELL)
    assert "这次只看了 2 种" in said


# ---- Prices


@pytest.mark.parametrize(
    "words, said",
    [
        ("浮士德那里神圣石能换多少混沌石", "1 个神圣石现在能换 157.5 个混沌石。"),
        ("浮士德那里混沌石能换多少神圣石", "157.5 个混沌石现在换 1 个神圣石。"),
        ("浮士德那里后悔石现在什么价", "后悔石的价钱没看清。"),
    ],
)
def test_a_price_can_be_asked_for(game: Game, words: str, said: str) -> None:
    player = Player(game)
    assert player.says(words) == said
    assert not game.placed and not player.asked


def test_without_his_name_a_question_is_only_for_faustus_if_the_exchange_is_open(
    game: Game,
) -> None:
    player, words = Player(game), "神圣石现在能换多少混沌石？"
    assert player.says(words) is None and not player.begun
    game.shown = "exchange"
    assert player.says(words) == "1 个神圣石现在能换 157.5 个混沌石。"


def test_the_check_shows_what_is_read(
    game: Game, monkeypatch: pytest.MonkeyPatch, tmp_path, capsys
) -> None:
    check = the_check(monkeypatch, tmp_path)

    def shown() -> str:
        check.check_exchange(game.capture(0))
        return capsys.readouterr().out

    assert shown().startswith("✓ 浮士德：认出了头顶的名字\n→ 想知道")
    game.names_shown = False
    assert shown().startswith("→ 想知道")
    game.shown, game.chosen = "exchange", {"want": CHAOS, "have": HATRED}
    game.typed = {"want": "30", "have": "12"}
    game.place()
    game.chosen["have"], game.typed["have"] = WOE, "9"
    said = shown()
    assert said.startswith("✓ 浮士德的交易所：想要 Chaos Orb 12（游戏填的），")
    assert f"拥有 {WOE} 9（红字）" in said and "，订单 1/10，30←12 completed。" in said
    picture = Image.open(tmp_path / "exchange.jpg").convert("RGB")
    game.shown, game.side = "list", "have"
    said = shown()
    assert "：拥有列表（搜索“”）：Divine Orb，" in said and f"{WOE} ×3，" in said
    assert Image.open(tmp_path / "exchange.jpg").convert("RGB") != picture
    monkeypatch.setattr(ocr, "ready", lambda: False)
    assert shown() == f"✗ 浮士德的交易所：{ocr.MISSING}\n"


def test_the_boxes_of_the_check_are_where_it_reads(game: Game) -> None:
    game.shown = "exchange"
    game.capture(0)
    image = Image.new("RGB", (864, 500))
    place = game.where(image)._replace(height=486, middle=(432, 91))
    marked = exchange.mark(image, game.read(image)._replace(place=place))
    for left, top, right, bottom in (exchange.TITLE_LINE, exchange.BUTTON_BOX):
        for spot in ((left, 0.0), (right, 0.0), (0.0, top), (0.0, bottom)):
            x, y = place.at((spot[0], spot[1] or (top + bottom) / 2))
            x, y = round(x * image.width), round(y * image.height)
            near = [
                marked.getpixel((x + i, y + j)) for i in (-1, 0, 1) for j in (-1, 0, 1)
            ]
            assert (0, 255, 0) in near


# ---- From the held key to the last sentence


class Voice:
    busy = False

    def __init__(self) -> None:
        self.said: list[str] = []
        self.shown: list[str] = []

    def say(self, sentence: str, text: str = "") -> None:
        self.said.append(sentence)

    def show(self, text: str) -> None:
        self.shown.append(text)

    def stop(self) -> None:
        pass


class Evening:
    """A player who asks the companion one thing after the other. The model repeats one reply."""

    def __init__(self, game: Game, reply: str = "能打。", **options) -> None:
        self.game, self.reply, self.words, self.voice = game, reply, "", Voice()
        self.asked: list[dict] = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.serve))
        self.journal = Journal(":memory:")
        settings = Settings(
            executor_base_url="http://model/v1",
            executor_model="some-model",
            asr_base_url="http://model/v1",
            **{"companion_control": True, **options},
        )
        self.companion = Companion(
            settings, self.journal, self.http, game, self.voice, None
        )
        self.companion.now = lambda: datetime(2026, 12, 24, 20)
        self.heard = asyncio.Event()
        self.companion.show = lambda text: self.heard.set()

    def serve(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("transcriptions"):
            return httpx.Response(200, json={"text": self.words})
        self.asked.append(json.loads(request.read()))
        data = {"choices": [{"delta": {"content": self.reply}}]}
        return httpx.Response(200, content=f"data: {json.dumps(data)}\n\n".encode())

    async def ask(self, words: str) -> str:
        """What is said to these words."""
        self.words, before = words, len(self.voice.said)
        self.companion.press()
        question = self.companion.question
        # The key is held until this is no tap any more, however busy the computer is.
        self.heard.clear()
        async with asyncio.timeout(20):
            await self.heard.wait()
        self.companion.hear((2000).to_bytes(2, "little") * 2048)
        self.companion.release()
        await asyncio.gather(question, return_exceptions=True)
        return "".join(self.voice.said[before:])

    def statuses(self) -> list[tuple]:
        return self.journal.db.execute(
            "SELECT question, status FROM questions"
        ).fetchall()


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "TAP_SECONDS", 0.005)
    monkeypatch.setattr(app, "TAIL_SECONDS", 0)


def test_a_spoken_request_is_carried_out(
    game: Game, quick: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An exchange takes longer than anything else the companion does, so there is no time limit any more.
    limits, begin = [], app.Companion.begin_trade

    def begins(companion: app.Companion, *said: str) -> None:
        begin(companion, *said)
        limits.append(companion.limit.when())

    monkeypatch.setattr(app.Companion, "begin_trade", begins)

    async def play() -> None:
        evening = Evening(game)
        plan = await evening.ask(SELL)
        assert plan.startswith(trade.START) and plan.endswith(trade.CONFIRM)
        assert "3 种一共 17 个，能换 74 个混沌石" in plan and not game.placed
        said = await evening.ask("下单。")
        assert (
            said
            == f"{trade.START}换好了，3 单至少换到 74 个混沌石，都在背包里。说“放回仓库”我就去放。"
        )
        assert len(game.placed) == 3 and not evening.asked
        assert any(text.startswith("问价 2/3") for text in evening.voice.shown)
        assert [tuple(row) for row in evening.statuses()] == [
            (SELL, "answered"),
            ("下单。", "answered"),
        ]
        assert limits == [None, None]

    asyncio.run(play())


def test_other_questions_are_still_answered_by_the_model(
    game: Game, quick: None
) -> None:
    async def play() -> None:
        evening = Evening(game)
        assert await evening.ask("这张图能打吗") == "能打。"
        await evening.ask(SELL)
        assert await evening.ask("那这张图呢") == "能打。"
        # What was said about the plan is known to the model.
        assert "74 个混沌石" in json.dumps(evening.asked[-1], ensure_ascii=False)
        assert not game.placed

    asyncio.run(play())


def test_the_model_is_asked_which_ones_are_meant(game: Game, quick: None) -> None:
    async def play() -> None:
        evening = Evening(game, "1")
        await evening.ask(SELL)
        said = await evening.ask("只卖第一种")
        assert f"2 个 {spoken(HORROR)} 能换 40 个混沌石" in said
        messages = evening.asked[-1]["messages"]
        assert messages[0] == {"role": "system", "content": trade.CHOOSE_SYSTEM}
        assert "只卖第一种" in json.dumps(messages[-1], ensure_ascii=False)

    asyncio.run(play())


def test_a_tap_stops_an_exchange_and_a_word_goes_on_with_it(
    game: Game, quick: None
) -> None:
    async def play() -> None:
        evening, loop = Evening(game), asyncio.get_running_loop()
        await evening.ask(SELL)

        def touch() -> None:
            evening.companion.press()
            evening.companion.release()

        def tap(seen):
            if len(game.placed) == 1:
                game.blur = lambda seen: seen
                loop.call_soon_threadsafe(touch)
            return seen

        game.blur = tap
        await evening.ask("下单")
        assert len(game.placed) == 1 and not game.held
        await evening.ask("继续换")
        assert [have for have, *_ in game.placed] == [HORROR, HATRED, WOE]

    asyncio.run(play())


def test_without_leave_to_control_nothing_is_exchanged(game: Game, quick: None) -> None:
    async def play() -> None:
        evening = Evening(game, "你自己换吧。", companion_control=False)
        assert await evening.ask(SELL) == "你自己换吧。"
        assert game.shown == "world"

    asyncio.run(play())


def test_english_request_trades_at_faustus(game: Game) -> None:
    player = Player(game)
    plan = player.says(
        "Help me trade high-tier essences for chaos orbs through Faustus."
    )
    assert "3 种一共 17 个，能换 74 个混沌石" in plan and plan.endswith(trade.CONFIRM)
    assert (
        player.says("order")
        == "换好了，3 单至少换到 74 个混沌石，都在背包里。说“放回仓库”我就去放。"
    )
    assert game.bag == {CHAOS: 74} and game.placed


def test_english_trade_words_without_a_target_use_chaos(game: Game) -> None:
    player = Player(game)
    report = player.says("Trade all the high-tier essences.")
    assert report.startswith("换好了") and len(game.placed) == 3
    # A direct bulk trade does not query each item's market table first.
    assert not any("别人的出价" in line for line in player.log)


def test_deafening_tier_essences_in_english(game: Game) -> None:
    player = Player(game)
    report = player.says("Trade all the deafening tier essences to chaos orbs.")
    assert report.startswith("换好了") and len(game.placed) == 2
    assert (HATRED, 12, CHAOS, 30) in game.placed
    assert (WOE, 3, CHAOS, 4) in game.placed


def page(names: list[str], typed: str = "deafening") -> Choices:
    """A page of the list with three names in a row."""
    here = exchange.Place((800, 200), 1000, (1700, 1000))
    entries = [
        Entry(name, 4, (0.4 + 0.12 * (place % 3), 0.2 + 0.0436 * (place // 3)))
        for place, name in enumerate(names)
    ]
    return Choices(here, here, "have", entries, {}, typed, True)


def test_a_misread_letter_is_no_other_page() -> None:
    names = [f"Deafening Essence of {mood}" for mood in faustus.MOODS]
    shown = page(names)
    misread = [
        *names[:3],
        "Deafening Essence o Anger",
        *names[4:12],
        "Deafeni",
        *names[13:],
    ]
    assert page(misread).like(shown) and page(names[:-1]).like(shown)
    assert page(names, "deafening|").like(shown) and page([]).like(page([]))
    # A row further down, another tier, another word in the search field, and a page that is not there yet.
    assert not page([*names[3:], "Essence of Horror"]).like(shown)
    assert not page([name.replace("Deafening", "Wailing") for name in names]).like(
        shown
    )
    assert not page(names, "wrath").like(shown) and not page([]).like(shown)


def test_only_a_number_on_an_icon_says_where_the_others_are() -> None:
    found = page([f"Deafening Essence of {mood}" for mood in faustus.MOODS[:6]])

    def numbered(*spots: tuple[float, float]) -> exchange.Beside | None:
        """The place of the numbers, if they begin so far from the middles of the first icons, in pixels."""
        entries = list(found.entries)
        for index, (x, y) in enumerate(spots):
            entry = entries[index]
            left, middle = entry.icon[0] * 1700 + x, entry.icon[1] * 1000 + y
            figure = left, middle - 7, left + 17, middle + 7
            entries[index] = entry._replace(figure=figure)
        return found._replace(entries=entries).beside

    assert numbered((-18, -12), (-17, -11), (-18, -12)) == (-18, -12, 14)
    # To the right of the name, on the lower part of the icon, and nowhere.
    assert numbered((150, 0)) is numbered((-18, 9)) is numbered() is None
    assert numbered((150, 0), (-18, -12)) == (-18, -12, 14)


# ---- What went wrong in the real game

ALL = "Trade all the deafening tier essences to chaos orbs."


def stocked(game: Game, kinds: int) -> None:
    game.owned = {CHAOS: 100}
    for number, mood in enumerate(faustus.MOODS[:kinds]):
        name = f"Deafening Essence of {mood}"
        game.owned[name] = 3 + number
        game.market[name] = [(1.5 + number / 10, 100000)]


@pytest.mark.parametrize("older", [0, 1, 4, 9])
@pytest.mark.parametrize("takes_over", [False, True])
def test_many_kinds_are_sold_whatever_is_listed_already(
    game: Game, older: int, takes_over: bool
) -> None:
    # A click beside the numbers once hit the fourth order. From then on, no list opened any more.
    stocked(game, 12)
    game.takes_over = takes_over
    mine = [Listing("Exalted Orb", "Vaal Orb", 3, 40) for _ in range(older)]
    game.orders = list(mine)
    said = Player(game).says(ALL)
    assert said.startswith("换好了，12 单") and "没" not in said
    assert len(game.placed) == 12 and game.orders == mine and not game.carried
    assert game.bag == {CHAOS: sum(get for *_, get in game.placed)}


def test_nothing_is_where_the_pointer_rests() -> None:
    x, y = exchange.PARKED
    left, top, right, bottom = faustus.WINDOW
    assert left + 0.01 < x < right - 0.01 and top + 0.05 < y < bottom - 0.05
    parts = [
        *exchange.NAMES.values(),
        *exchange.AMOUNTS.values(),
        *(exchange.MARKET_LINE, exchange.OWN_LINE, exchange.GOLD_LINE),
        *(exchange.COUNT_LINE, exchange.BUTTON_BOX),
    ]
    # An order with its frame, and the cross beside it.
    for column, row in faustus.PLACES:
        parts.append((column - 0.154, row - 0.03, column + 0.154, row + 0.066))
        cross = column + exchange.ORDER_CLOSE[0], row + exchange.ORDER_CLOSE[1]
        parts.append(
            (cross[0] - 0.01, cross[1] - 0.013, cross[0] + 0.01, cross[1] + 0.013)
        )
    for left, top, right, bottom in parts:
        aside, above = max(left - x, 0, x - right), max(top - y, 0, y - bottom)
        assert max(aside, above) > 0.016, (left, top, right, bottom)


@pytest.mark.parametrize("bag_open", [True, False])
def test_the_pointer_rests_above_the_items_of_the_list(
    game: Game, bag_open: bool
) -> None:
    # In the lower left corner it was on a flask, and what the game says of it covered a part of the list.
    game.shown, game.side, game.inventory = "list", exchange.HAVE, bag_open
    for spot, explained in ((exchange.LIST_PARKED, False), ((-0.31, 0.705), True)):
        game.pointer = faustus.both(spot, faustus.OFF)
        assert game.snapshot().explains == explained
    left, _, right, _ = exchange.LIST_BOX
    x, y = exchange.LIST_PARKED
    assert left < x < exchange.LIST_CLOSE[0] - 0.05 < right
    assert exchange.LIST_BOX[1] < y < exchange.LIST_TOP


def test_a_page_of_the_list_may_take_longer_than_anything_else(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    # It took more than a second on the Mac, and two readings have to show the same.
    stocked(game, 3)
    clock, read, choices = [0.0], collections.Counter(), game.choices
    monkeypatch.setattr(trade, "SOON", 3)
    monkeypatch.setattr(trade.time, "monotonic", lambda: clock[0])

    def slow(image, known=None):
        clock[0] += 1.2
        found = choices(image, known)
        if known and found and found.entries:
            read[page := (found.typed, found.entries[0].name)] += 1
            if read[page] < 3:
                # It is still being drawn.
                return found._replace(entries=found.entries[: read[page] - 1])
        return found

    monkeypatch.setattr(exchange, "choices", slow)
    assert Player(game).says(ALL).startswith("换好了，3 单")


def test_strokes_that_look_like_a_number_only_cost_a_try(game: Game) -> None:
    stocked(game, 3)
    game.owned_tab = False
    game.streaked = {f"Deafening Essence of {mood}" for mood in faustus.MOODS[5:7]}
    player = Player(game)
    assert player.says(ALL).startswith("换好了，3 单")
    assert not game.streaked & {have for have, *_ in game.placed}
    assert all(f"拥有 {name}" in "\n".join(player.log) for name in game.streaked)


@pytest.mark.parametrize("chosen", [CHAOS, "", HATRED])
def test_what_hangs_on_the_pointer_goes_into_the_inventory(
    game: Game, chosen: str
) -> None:
    # As long as it hangs there, a click on a box chooses it, and its list does not open.
    game.shown, game.carried = "exchange", (CHAOS, 20)
    game.chosen["want"] = chosen
    player = Player(game)
    assert "3 种一共 17 个，能换 74 个" in player.says(SELL)
    assert not game.carried and game.bag == {CHAOS: 20} and not game.inventory
    assert player.says("下单").startswith("换好了，3 单") and game.bag == {CHAOS: 94}


def test_a_stack_that_was_taken_onto_the_pointer_is_not_lost(game: Game) -> None:
    game.keyless = 2
    player = Player(game)
    player.says(SELL)
    assert player.says("下单").startswith("换好了，3 单") and not game.keyless
    assert not game.carried and game.bag == {CHAOS: 74}


def test_what_cannot_be_put_down_is_told(game: Game) -> None:
    # The inventory does not open with that key.
    game.shown, game.carried, game.bag_key = "exchange", (CHAOS, 20), "b"
    assert Player(game).says(SELL) == trade.CARRIED
    assert game.carried == (CHAOS, 20) and not game.placed


@pytest.mark.parametrize("seed", range(4))
def test_small_letters_are_misread_now_and_then(game: Game, seed: int) -> None:
    stocked(game, 20)
    game.misread, game.dice = 0.03, faustus.random.Random(seed)
    said = Player(game).says(ALL)
    assert "看不清" not in said and "没打开" not in said and "没选上" not in said
    assert len(game.placed) == 20 and said.startswith("换好了，20 单"), said


@pytest.mark.parametrize("shown", [True, False])
def test_an_item_is_not_forgotten_because_its_number_cannot_be_read(
    game: Game, monkeypatch: pytest.MonkeyPatch, shown: bool
) -> None:
    # The numbers of the others were taken to mean that there are none of it.
    stocked(game, 5)
    game.counts_shown, game.owned_tab = shown, False
    unread = [f"Deafening Essence of {mood}" for mood in faustus.MOODS[1:3]]
    choices = game.choices

    def dim(image, known=None):
        found = choices(image, known)
        if found is None:
            return None
        entries = [
            entry._replace(count=None, figure=None) if entry.name in unread else entry
            for entry in found.entries
        ]
        return found._replace(entries=entries)

    monkeypatch.setattr(exchange, "choices", dim)
    player = Player(game)
    assert player.says(ALL).startswith("换好了，5 单")
    # A kind the player has none of costs a single try, and only if the list says nothing about it.
    tried = re.findall(
        r"拥有 Deafening Essence of (\w+) 1（红字", "\n".join(player.log)
    )
    assert len(set(tried)) == (0 if shown else len(faustus.MOODS) - 5)


def test_a_number_that_is_seen_once_tells_where_the_others_stand(game: Game) -> None:
    # The player has none of what is asked for, and nothing has to be tried.
    game.owned, game.owned_tab = {CHAOS: 100, "Vaal Orb": 3}, False
    player = Player(game)
    assert "没看到能换的精华" in player.says(ALL)
    assert player.trader.beside and "红字" not in "\n".join(player.log)
