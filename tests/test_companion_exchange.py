"""Reading the Currency Exchange: ratios that have lost a sign, and drawn windows with the sizes of the real ones."""

from __future__ import annotations

import asyncio
import itertools
import os
import sys

import pytest
from companion import exchange, landmarks, ocr, trade
from companion.exchange import FILLED, HAVE, SHORT, TYPED, WANT, Amount
from companion.ocr import same
from companion.trade import Trader
from PIL import Image
from tests import faustus
from tests.faustus import (
    CATEGORY_PITCH,
    CATEGORY_TOP,
    CHAOS,
    DIVINE,
    FIELD_OFF,
    FRAME,
    GAME,
    HEIGHT,
    MIDDLE,
    OFF,
    Game,
    Listing,
    both,
    draw,
    share,
)
from tests.items import REAL

HATRED, WOE = "Deafening Essence of Hatred", "Deafening Essence of Woe"


@pytest.mark.parametrize(
    "text, near, each",
    [
        ("12.50:1", 12, 12.5),
        ("1:28.95", 1 / 28, 1 / 28.95),
        ("157:1", 157, 157),
        ("1,425:1", 1400, 1425),
        ("1.425:1", 1400, 1425),
        # The point has been overlooked, or the colon taken for another sign.
        ("1250:1", 12, 12.5),
        ("1250:1", 1300, 1250),
        ("181", 1, 1),
        ("40-1", 40, 40),
        ("1：7.90", 1 / 8, 1 / 7.9),
    ],
)
def test_a_ratio_is_what_the_amounts_say(text: str, near: float, each: float) -> None:
    assert exchange.meant(text, near) == pytest.approx(each)


@pytest.mark.parametrize("text", ["", "N/A", "Select currency...", "42", "0:1", "a:b"])
def test_some_texts_are_no_ratio(text: str) -> None:
    assert exchange.meant(text, 1) is None


def test_a_ratio_has_to_agree_with_the_amounts() -> None:
    assert exchange.agrees("2.50:1", 12, 30)
    # The game leaves out what is less than a whole piece.
    assert exchange.agrees("2.50:1", 3, 7) and not exchange.agrees("2.50:1", 3, 8)
    assert exchange.agrees("1:28.95", 550, 19) and not exchange.agrees(
        "1:28.95", 550, 20
    )
    # The amount is still the one from before.
    assert not exchange.agrees("2.50:1", 120, 30)
    # It is written with two decimals.
    assert exchange.agrees("1.33:1", 3000, 4000)
    # Nobody takes a single one.
    assert exchange.agrees("1:28.95", 10, 0) and not exchange.agrees("N/A", 10, 0)


@pytest.mark.parametrize(
    "text, number",
    [("1,425", 1425), ("1.425", 1425), ("-250", 250), ("x", None), ("", None)],
)
def test_whole_numbers(text: str, number: int | None) -> None:
    assert exchange.number(text) == number


def test_different_items_are_not_the_same() -> None:
    assert same("Deafening Essence of Hatred", "Deafening Essence of Hatred ")
    assert same("Gemcutter's Prism", "Gemcutters Prlsm")
    assert same("Screaming Essence of Woe", "Screarning Essence ofWoe")
    # A letter that is wrong, one too many, and one too few.
    for other in ("Orb of Altoration", "Orb of Altersation", "Orb of Alteratin"):
        assert same("Orb of Alteration", other) and same(other, "Orb of Alteration")
    # Every word can have one, but none can have two. The small words can be missing.
    assert same("Deafening Essence of Hatred", "Deafeninq Essense Hatrad")
    assert not same("Deafening Essence of Hatred", "Deafening Essence of Hotrad")
    assert same("Deafening Essence of Hatred", "Deafening Essence o体 Hatred")
    for name, other in itertools.combinations(REAL, 2):
        assert not same(name, other), (name, other)
    for name, other in (
        ("Deafening Essence of Rage", "Deafening Essence of Anger"),
        ("Deafening Essence of Zeal", "Deafening Essence of Fear"),
        ("Orb of Alteration", "Orb of Alchemy"),
        ("Timeless Karui Splinter", "Timeless Maraketh Splinter"),
        ("Splinter of Xoph", "Splinter of Tul"),
        ("Chaos Orb", "Eldritch Chaos Orb"),
        ("Screaming Essence of Woe", "Shrieking Essence of Woe"),
        ("Deafening Essence of Scorn", "Deafening Essence of Sorrow"),
    ):
        assert not same(name, other)


@pytest.mark.parametrize("scale", [0.75, 1, 2])
def test_what_hangs_on_the_pointer_is_noticed(scale: float) -> None:
    pytest.importorskip("numpy")
    game = opened()
    for orders in range(11):
        game.orders = [Listing(CHAOS, HATRED, 30, 12, 0, 12)] * orders
        for carried in ((), (CHAOS, 20), (HATRED, 1)):
            game.pointer, game.carried = exchange.PARKED, carried
            game.capture(GAME[0])
            image = draw(game.seen)
            image = image.resize(
                (round(image.width * scale), round(image.height * scale))
            )
            middle = MIDDLE[0] * scale, MIDDLE[1] * scale
            place = exchange.Place(middle, HEIGHT * scale, image.size)
            covered = exchange.covered(image, game.read(image)._replace(place=place))
            assert (covered > 4 * exchange.HANGS) == bool(carried), (orders, covered)
            assert carried or covered < exchange.HANGS / 2


# ---- With the text recognition itself


@pytest.fixture(scope="module")
def reader() -> None:
    pytest.importorskip("rapidocr")
    if "PYTEST_XDIST_WORKER" in os.environ:
        # Other tests are running on the other cores.
        ocr.THREADS = 1
    assert ocr.ready()


def opened(want: str = CHAOS, have: str = HATRED, owned: int = 137) -> Game:
    """The exchange with two items in it."""
    game = Game()
    game.shown, game.pointer = "exchange", (0.5, 0.5)
    game.owned[have] = owned
    game.market[HATRED] = [(2.5, 100), (2.4, 5000), (2, 99999)]
    game.chosen = {WANT: want, HAVE: have}
    return game


def is_read_as(game: Game, image: Image.Image) -> exchange.Exchange:
    """What is read has to be what the stand-in shows."""
    seen, found = game.snapshot(), exchange.read(image)
    assert found is not None
    for side in (WANT, HAVE):
        assert same(found.names[side], seen.names[side]) or not seen.names[side]
    assert found.amounts == seen.amounts and found.gold == seen.gold
    assert (found.lit, found.count) == (seen.lit, len(seen.orders))
    # Where it has been found, it is read again in the same way.
    assert exchange.read(image, found.place) == found
    return found


@pytest.mark.parametrize(
    "want, have", [("", ""), ("7", ""), ("", "138"), ("342", "137")]
)
def test_amounts_and_their_colours(reader: None, want: str, have: str) -> None:
    game = opened()
    game.typed = {WANT: want, HAVE: have}
    found = is_read_as(game, draw(game.snapshot()))
    states = {"7": TYPED, "342": TYPED, "138": SHORT, "137": TYPED, "": FILLED}
    assert found.amounts[WANT].state == states[want]
    assert found.amounts[HAVE].state == states[have]
    give, get = found.amounts[HAVE].number, found.amounts[WANT].number
    assert exchange.agrees(found.own, give, get)
    assert exchange.agrees(found.market, give, get) or want


def test_an_empty_exchange(reader: None) -> None:
    game = opened("", "")
    game.chosen = {WANT: "", HAVE: ""}
    found = exchange.read(draw(game.snapshot()))
    assert found.names == {WANT: "", HAVE: ""}
    assert found.amounts == {WANT: Amount(), HAVE: Amount()} and not found.lit


@pytest.mark.parametrize("scale, bar", [(0.75, True), (1.5, True), (1.0, False)])
def test_windows_of_other_sizes(reader: None, scale: float, bar: bool) -> None:
    game = opened()
    game.typed[HAVE] = "11"
    image = draw(game.snapshot())
    if not bar:
        # The whole screen, without a title bar.
        image = image.crop((0, 28, *image.size))
    size = round(image.width * scale), round(image.height * scale)
    is_read_as(game, image.resize(size, Image.Resampling.LANCZOS))


def test_the_orders_and_where_to_collect_them(reader: None) -> None:
    game = opened()
    game.orders = [
        Listing(CHAOS, have, get, left, bought, give=give)
        for have, get, left, bought, give in (
            (HATRED, 30, 12, 0, 12),
            (WOE, 1250, 0, 1250, 892),
            (DIVINE, 157, 1, 0, 1),
            (DIVINE, 7, 0, 7, 1),
        )
    ]
    seen, image = game.snapshot(), draw(game.snapshot())
    found = is_read_as(game, image)
    rows = exchange.orders(image, found)
    assert [(row.want, row.have, row.state) for row in rows] == [
        (order.want, order.have, order.state) for order in seen.orders
    ]
    for row, order in zip(rows, seen.orders, strict=True):
        assert row.buying == pytest.approx(order.buying, abs=0.004)
        assert row.selling == pytest.approx(order.selling, abs=0.004)


def test_what_others_offer(reader: None) -> None:
    game = opened()
    game.pointer = exchange.RATIO_SPOTS[0]
    image = draw(game.snapshot())
    found = exchange.read(image)
    listed = exchange.offers(image, found, 2.5)
    assert [(round(price, 2), stock) for price, stock in listed] == [(2.5, 100), (2.4, 5000), (2, 99999)]  # fmt: skip
    game.pointer = (0.5, 0.5)
    assert exchange.offers(draw(game.snapshot()), found, 2.5) == []


def is_listed_as(game: Game, known: exchange.Choices | None) -> exchange.Choices:
    """The list that is read has to be what the stand-in shows."""
    seen, image = game.snapshot(), draw(game.snapshot())
    found = exchange.choices(image, known)
    assert exchange.unfolded(image, known or found) == bool(seen.tabs or not seen.word)
    for spot, place, off in (
        (exchange.LIST_CLOSE, found.place, OFF),
        (exchange.SEARCH, found.field, both(OFF, FIELD_OFF)),
    ):
        assert place.at(spot) == pytest.approx(share(spot, off), abs=0.008)
    assert (found.side, found.typed, found.full) == (seen.side, seen.word, seen.full)
    for entry, (name, (x, y)) in zip(found.entries, seen.cells, strict=True):
        assert same(entry.name, name)
        assert entry.at[1] == pytest.approx(share((x, y), OFF)[1], abs=0.006)
        assert share((x, y), OFF)[0] < entry.at[0] < share((x + 0.16, y), OFF)[0]
    assert set(found.categories) == set(seen.tabs)
    for line, tab in enumerate(seen.tabs):
        middle = share((0, CATEGORY_TOP + CATEGORY_PITCH * line), OFF)[1]
        assert found.categories[tab][1] == pytest.approx(middle, abs=0.006)
    beside = found.beside or (known.beside if known else None)
    counted = exchange.counted(image, found.entries, found.place, beside)
    return found._replace(entries=counted)


@pytest.mark.parametrize("side", [WANT, HAVE])
def test_the_list_of_items(reader: None, side: str) -> None:
    game = opened("", "")
    game.shown, game.side = "list", side
    game.owned = {HATRED: 137, WOE: 25, "Deafening Essence of Rage": 7, "Vaal Orb": 40}
    # It is looked for in the whole window at first, and then read where it is.
    listed = is_listed_as(game, None)
    game.word = "deafening"
    found = is_listed_as(game, listed)
    # The word says where the search field is, if the hint in it was not seen, or if the last word is still there.
    image, lost = draw(game.snapshot()), listed._replace(field=listed.place)
    for field in (
        exchange.arrived(image, listed, "deafening"),
        exchange.arrived(image, lost, "deafening"),
        exchange._search_field(image, listed.place),
    ):
        assert field.at(exchange.SEARCH) == pytest.approx(listed.field.at(exchange.SEARCH), abs=0.01)  # fmt: skip
    assert exchange.arrived(image, listed, "chaos") is None
    counts = {entry.name: entry.count for entry in found.entries}
    if side == HAVE:
        assert (counts.pop(HATRED), counts.pop(WOE)) == (137, 25)
        assert counts.pop("Deafening Essence of Rage") in (7, None)
        # The strokes of an icon can look like a number, which costs a try. Most of them do not.
        assert sum(count == 0 for count in counts.values()) > 0.7 * len(counts)
    else:
        # Nobody knows where the numbers would be, so none of them is certainly missing.
        assert 0 not in counts.values()
    # The game could hide the categories while there is a word.
    game.tabs_stay = False
    is_listed_as(game, listed)


def test_the_search_field_and_its_caret(reader: None) -> None:
    game = opened("", "")
    game.shown, game.side, game.focus = "list", HAVE, "search"
    image = draw(game.snapshot())
    found = exchange.choices(image)
    # The hint is gone, the caret is no letter, and the name of a thing in the world right below the list is no word.
    assert found.typed == "" and exchange.has_caret(image, found.place)
    x, y = share(exchange.SEARCH, both(OFF, FIELD_OFF))
    assert found.field.at(exchange.SEARCH) == pytest.approx((x, y), abs=0.012)
    game.focus = ""
    assert not exchange.has_caret(draw(game.snapshot()), found.place)
    game.focus, game.word = "search", "deafening"
    image = draw(game.snapshot())
    assert exchange.has_caret(image, found.place)
    assert exchange.arrived(image, found, "deafening")


def test_the_list_is_found_again_after_it_has_moved(reader: None) -> None:
    game = opened("", "")
    game.shown, game.side, game.inventory = "list", HAVE, True
    beside = exchange.choices(draw(game.snapshot()))
    # A window on the left puts it into the middle again.
    game.social = True
    image = draw(game.snapshot())
    middle = exchange.choices(image, beside)
    assert middle.place.near(exchange.choices(image).place)
    assert not middle.place.near(beside.place)
    # The inventory covers the last column now.
    names = [{entry.name for entry in found.entries} for found in (middle, beside)]
    assert len(names[0]) >= 30 and names[0] <= names[1]
    assert exchange.choices(draw(Game().snapshot()), beside) is None


def test_faustus_and_what_he_offers(reader: None) -> None:
    game = Game()
    name, option, _ = exchange.outside(draw(game.snapshot()))
    assert name == pytest.approx((0.62, 0.45 - 0.07 * 972 / FRAME[3]), abs=0.01)
    assert option is None
    game.shown = "talk"
    name, option, _ = exchange.outside(draw(game.snapshot()))
    assert option == pytest.approx(share((0, 0.3)), abs=0.01)


@pytest.mark.parametrize("shown", ["world", "list", "exchange"])
def test_nothing_is_taken_for_something_else(reader: None, shown: str) -> None:
    game = opened()
    game.shown, game.side, game.names_shown = shown, WANT, False
    image = draw(game.snapshot())
    assert bool(exchange.read(image)) == (shown == "exchange")
    assert bool(exchange.choices(image)) == (shown == "list")
    assert exchange.outside(image).name is None


def test_a_whole_exchange_is_read_from_the_screen(
    reader: None, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The way to Faustus, the list, the prices, the order and what it brings, with nothing but pictures to go by."""
    game = Game()
    game.drawn = True
    game.owned |= {"Ambush Scarab": 25, WOE: 7}
    game.market["Ambush Scarab"] = [(3.25, 40), (3.2, 5000)]
    # A short list is read faster.
    few = [CHAOS, DIVINE, "Eldritch Chaos Orb", WOE, HATRED, "Ambush Scarab"]
    monkeypatch.setattr(faustus, "ITEMS", {name: faustus.ITEMS[name] for name in few})
    monkeypatch.setitem(sys.modules, "Quartz", game)
    for module in (landmarks, trade):
        monkeypatch.setattr(module, "FOLDER", tmp_path / module.__name__)
    log: list[str] = []
    trader = Trader(game, None, log.append, log.append)
    words = "直接把圣甲虫换成混沌石"
    said = asyncio.run(trader.answer(words, GAME[0], lambda: None))
    assert (
        said == "换好了，1 单至少换到 80 个混沌石，都在背包里。说“放回仓库”我就去放。"
    ), "\n".join(log)
    assert game.placed == [("Ambush Scarab", 25, CHAOS, 80)]
    assert game.bag == {CHAOS: 80} and not game.orders and not game.stray
