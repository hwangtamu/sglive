"""The way to what cannot be seen: on foot by the small map, and home where a waypoint is the only way out."""

from __future__ import annotations

import asyncio
import itertools
import json
import math
from types import SimpleNamespace

import pytest
from companion import (
    control,
    exchange,
    navigation,
    ocr,
    places,
    play,
    scene,
    trade,
)
from companion.icons import Icons, Known
from companion.landmarks import FAUSTUS, MAP_DEVICE, STASH
from companion.navigation import Navigator
from companion.ocr import Word
from tests.hideout import GAME, Hideout, Item
from tests.test_companion_play import drawn, game, request  # noqa: F401

pytest.importorskip("cv2")

HOME, MINE = "HideoutCoastal", "Delve_Main"
# Friends of the player, as the small map of the stand-in shows them.
PEOPLE = {"Niko": (900.0, -700.0), "Alva": (-700.0, 300.0), "Cassia": (300.0, 900.0)}


def sent_to(game: Hideout, goal: str, area: str = HOME, steps: int = 6):
    """Lets the trader or the stower ask for the way to what they do not see. Gives the companion and the trouble."""
    played = request(game, "附近有什么", "没什么。", area=area, steps=steps)
    companion, game.done[:] = played.companion, []
    companion.trader.attach(GAME[0])
    try:
        asyncio.run(companion.walk_to(goal))
    except Exception as trouble:
        return companion, str(trouble)
    return companion, ""


def places_of(events: list[dict]) -> list[tuple[float, float]]:
    return [event["at"] for event in events if event["kind"] == "LeftMouseUp"]


@pytest.mark.parametrize("at", [(-1700.0, 200.0), (200.0, -1100.0), (1500.0, 800.0)])
def test_the_small_map_leads_to_faustus(game: Hideout, at: tuple[float, float]) -> None:
    game.things["FAUSTUS"] = game.people["Faustus"] = at
    _, trouble = sent_to(game, FAUSTUS)
    assert not trouble and not game.held
    assert navigation.find(FAUSTUS, scene.arrange(game.draw(False)[1], (1728, 1000)))
    # Every step went there, and the first one was a long one.
    assert 1 <= len(game.done) <= 4 and set(game.done) == {"ground"}
    x, y = places_of(game.events)[0]
    step = x - 40 - 1728 / 2, y - 60 - 500
    assert math.hypot(*step) > 350
    assert (step[0] * at[0] + step[1] * at[1]) / math.hypot(*step) / math.hypot(
        *at
    ) > 0.85


@pytest.mark.parametrize(
    ("shown", "presses"),
    [
        # Nothing, a window that is slow, one that needs the key again, and one behind which a conversation comes back.
        ([""], 0),
        (["window"] * 3 + [""], 1),
        (["window"] * 6 + [""], 2),
        (["window"] * 2 + ["words"] * 2 + [""], 2),
        # What nobody can close: loose words in the world do not matter.
        (["words"] * 50, 1),
        (["window"] * 50, 3),
    ],
)
def test_windows_take_a_while_to_go_away(
    monkeypatch, shown: list[str], presses: int
) -> None:
    looks, pressed = iter(shown), []

    def view() -> SimpleNamespace:
        return SimpleNamespace(scene=next(looks), words=(), size=(1920, 1080))

    async def press(key: str) -> None:
        pressed.append(key)
        player.view = view()

    async def look() -> SimpleNamespace:
        return view()

    player = SimpleNamespace(
        companion=SimpleNamespace(places=None), in_front=lambda: None
    )
    player.view, player.press, player.look = view(), press, look
    monkeypatch.setattr(scene, "covered", bool)
    monkeypatch.setattr(scene, "titled", lambda seen: seen == "window")
    monkeypatch.setattr(scene, "menu", lambda seen: None)
    monkeypatch.setattr(navigation, "LABEL_DELAY", 0)
    closing = navigation.Navigator(player).clear()
    if shown[-1] == "window":
        with pytest.raises(play.Stopped, match="窗口挡住了路"):
            asyncio.run(closing)
    else:
        asyncio.run(closing)
        assert player.view.scene == shown[-1]
    assert pressed == ["space"] * presses


def test_faustus_who_is_not_here(game: Hideout) -> None:
    _, trouble = sent_to(game, FAUSTUS, steps=2)
    assert "没找到浮士德" in trouble and game.done == ["ground", "ground"]
    assert not game.held


def test_the_way_leads_around_people(game: Hideout) -> None:
    game.things["STASH"] = (-1040.0, -120.0)
    # The first step to the left would hit the one who stands there.
    game.hirelings = {"Edric, the Bold": (-290.0, -130.0)}
    request(game, "打开仓库", area=HOME)
    assert game.stash_open and set(game.done) == {"ground", "STASH"}


def test_the_pointer_leads_over_somebody_without_a_word(game: Hideout) -> None:
    game.things["STASH"] = (-1040.0, -120.0)
    # The name cannot be read. A click on the ground there would open a window.
    game.hirelings, game.nameless = {"Edric, the Bold": (-290.0, -130.0)}, True
    request(game, "打开仓库", area=HOME)
    assert game.stash_open and set(game.done) == {"ground", "STASH"}


def test_nobody_clicks_on_the_waypoint_that_it_stands_on() -> None:
    """The character comes into the hideout there. Only the name in the middle of the disc can be read."""
    plate = scene.Thing("WAYPOINT", (0.473, 0.433, 0.526, 0.453))
    view = SimpleNamespace(size=(2560, 1440), scene=SimpleNamespace(things=[plate]))
    player = SimpleNamespace(view=view)
    for angle in range(0, 360, 15):
        x, y = play.Player.beside(
            player, math.radians(angle), lambda at: not play.Player.taken(player, at)
        )
        assert not (0.426 < x < 0.584 and 0.389 < y < 0.542)
        # It is not farther away than it has to be.
        assert math.hypot((x - 0.5) * 16 / 9, y - 0.5) < 0.25


def test_somebody_who_was_hit_is_sent_away(game: Hideout) -> None:
    game.things["STASH"] = (-1040.0, -120.0)
    # Nobody can read the name of the one who stands beside the character.
    game.hirelings, game.nameless = {"Edric, the Bold": (-110.0, -50.0)}, True
    played = request(game, "打开仓库", area=HOME)
    assert game.done[0] == "Edric, the Bold", played.said
    assert game.done[-1] == "STASH" and game.stash_open and not game.held
    # Nobody was hired or dismissed.
    assert not game.hired and "somebody" not in game.done


def test_nobody_is_talked_to_for_ever(game: Hideout) -> None:
    del game.things["STASH"]
    # There is a crowd, and no name can be read.
    game.nameless, game.hirelings = True, {
        f"{x}, the {y}": (x * 90.0, y * 190.0)
        for x in range(-12, 13)
        for y in range(-6, 6)
    }
    played = request(game, "打开仓库", area=HOME, steps=8)
    assert "窗口" in played.said and not game.held
    assert len(game.done) == 1 + navigation.MOST_WINDOWS


def at_the_mine(game: Hideout) -> None:
    """Where neither a portal nor the command helps, but there is a waypoint."""
    game.things = {"WAYPOINT": (200.0, -150.0), "NIKO THE MAD": (-250.0, -160.0)}
    game.refusals["/hideout"] = "You can't go to this area from here."
    game.bag = {0: Item("Portal Scroll", 30)}

    things = {"STASH": (-1040.0, -120.0), "MAP DEVICE": (330.0, 120.0)}
    game.home = lambda: game.travel(HOME, things)


@pytest.mark.parametrize("names_shown", [True, False])
def test_the_waypoint_leads_home(game: Hideout, names_shown: bool) -> None:
    at_the_mine(game)
    game.names_shown = names_shown
    played = request(game, "打开仓库", area=MINE)
    way = ["WAYPOINT", "Click to travel to your Hideout", "ground", "STASH"]
    assert game.done == way, played.said
    assert game.stash_open and not game.held and "仓库已打开" in played.said
    # That has cost nothing.
    assert game.bag[0].count == 30 and not game.sent and not played.asked


@pytest.mark.parametrize("wish", ["回藏身处", "带我回家", "take me back to my hideout"])
def test_the_program_goes_home_by_itself(game: Hideout, wish: str) -> None:
    at_the_mine(game)
    played = request(game, wish, area=MINE)
    assert played.said == "到藏身处了。" and not played.asked
    assert game.journal.state.area_id == HOME and not game.world_open
    game.done.clear()
    assert request(game, wish, area=HOME).said == "已经在藏身处了。"
    assert not game.done


def test_the_model_leaves_the_known_ways_to_the_program(game: Hideout) -> None:
    at_the_mine(game)
    played = request(
        game,
        "回藏身处看看仓库里有什么",
        "# 先回去\ngoto 藏身处",
        "goto #2 仓库",
        "done 仓库是空的。",
        area=MINE,
    )
    assert game.stash_open and played.said == "仓库是空的。"
    # The log says where the character is now, and the model hears of it.
    assert "goto 藏身处（" in played.text(1)
    assert "换了地方，现在在 Hideout Coastal" in played.text(1)
    assert "打开了窗口「STASH」" in played.text(2) and not game.sent


def test_the_model_clicks_on_a_stash_that_is_not_in_the_list(game: Hideout) -> None:
    """A small model copies that from the example in its rules."""
    game.things = {"STASH": (-1040.0, -120.0), "MAP DEVICE": (330.0, 120.0)}
    wish = "我想看看仓库里 Dump 页有什么"
    played = request(
        game,
        wish,
        "goto Hideout",
        '# 先开仓库\nclick #3 STASH\nclick "Dump"',
        "done Dump 页是空的。",
        area=HOME,
    )
    assert "人已经在藏身处了" in played.text(1)
    assert "goto 仓库（" in played.text(2) and "打开了窗口「STASH」" in played.text(2)
    assert game.stash_open and game.page == "Dump"
    # From elsewhere the way can cost a portal, so it is not done without being said.
    game.stash_open = game.bag_open = False
    at_the_mine(game)
    del game.things["WAYPOINT"]
    played = request(game, wish, 'click "STASH"', "这里没有仓库。", area=MINE)
    assert "清单里没有仓库。要走过去就写 goto 仓库" in played.text(1)
    assert game.bag[0].count == 30 and not game.sent


def test_the_model_can_only_go_to_places_the_program_knows(game: Hideout) -> None:
    played = request(game, "去公会仓库", "goto 公会仓库", "点不到。", area=HOME)
    assert "goto 去不了「公会仓库」" in played.text(1) and not game.done
    # Without the log nobody knows whether this is the hideout already.
    played = request(game, "回家看看背包", "goto 藏身处", "不行。")
    assert "type /hideout" in played.text(1) and not game.events


def test_the_model_is_not_believed_that_it_is_home(game: Hideout) -> None:
    at_the_mine(game)
    del game.things["WAYPOINT"]
    typed = "key enter\ntype /hideout\nkey enter"
    played = request(
        game,
        "回藏身处看看背包",
        typed,
        "done 已经回到藏身处了。",
        "这里不让回去。",
        area=MINE,
    )
    assert "游戏说：You can't go to this area from here" in played.text(1)
    assert "人还在 Delve Main，不在藏身处" in played.text(2)
    assert played.said == "这里不让回去。"


@pytest.mark.parametrize(
    ("wish", "homeward"),
    [
        ("先回藏身处，再打开仓库", True),
        ("回一趟家看看仓库", True),
        ("到我的藏身处去开图", True),
        ("go back to my hideout and open a map", True),
        ("去找商家卖东西", False),
        ("看看大家在说什么", False),
        ("去公会的藏身处", False),
        ("go to the guild hideout", False),
    ],
)
def test_who_wants_to_be_at_home(wish: str, homeward: bool) -> None:
    assert bool(play.HOMEWARD.search(wish)) == homeward


def test_the_hideout_of_the_guild_is_another_one(
    game: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    at_the_mine(game)
    across, icons = 573, {
        490: "Click to travel to your Guild Hideout",
        452: "Click to travel to Kingsmarch",
        414: "Click to travel to your Hideout",
    }
    monkeypatch.setattr("tests.hideout.ICONS", (across, icons))
    request(game, "回藏身处", area=MINE)
    assert game.done == ["WAYPOINT", "Click to travel to your Hideout"]
    # Nobody clicks on what was not read.
    at_the_mine(game)
    del icons[414]
    game.done.clear()
    played = request(game, "回藏身处", area=MINE)
    assert "没找到自己的藏身处" in played.said and game.done == ["WAYPOINT"]


def test_an_exchange_begins_with_the_way_to_faustus(
    game: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    at_the_mine(game)
    faustus = 1500.0, 300.0

    def home() -> None:
        game.people["Faustus"] = faustus
        game.travel(HOME, {"FAUSTUS": faustus, "MAP DEVICE": (330.0, 120.0)})

    async def shut(trader) -> bool:
        return False

    async def opens(trader) -> bool:
        return game.done[-1:] == ["FAUSTUS"]

    def outside(image) -> exchange.Outside:
        names = {word.text: word.centre for word in [*game.words.values()][-1]}
        x, y = names.get("FAUSTUS", (0, 0))
        return exchange.Outside((x / 1728, y / 1000) if x else None, None, None)

    game.home = home
    monkeypatch.setattr(ocr, "ready", lambda: True)
    monkeypatch.setattr(exchange, "outside", outside)
    monkeypatch.setattr(trade.Trader, "is_open", shut)
    monkeypatch.setattr(trade.Trader, "arrive", opens)
    monkeypatch.setattr(trade.Trader, "park", lambda trader: None)
    for name in ("SOON", "NAMES_SHOWN"):
        monkeypatch.setattr(trade, name, 0.05)
    played = request(game, "去浮士德那里", area=MINE, steps=8)
    assert played.said == f"{trade.START}交易所打开了。" and not played.asked
    assert game.done[:2] == ["WAYPOINT", "Click to travel to your Hideout"]
    assert set(game.done[2:-1]) == {"ground"} and game.done[-1] == "FAUSTUS"
    assert not game.held and not game.sent and game.bag[0].count == 30


def test_a_place_that_lets_nobody_out(
    game: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    at_the_mine(game)
    del game.things["WAYPOINT"]
    # From an earlier try. It says nothing about this one.
    game.chat.append("Failed to use item: Portals are disabled here.")
    post = game.CGEventPost

    def event(tap, message) -> None:
        post(tap, message)
        if message["kind"] == "RightMouseUp":
            game.chat.append("Failed to use item: Portals are disabled here.")

    monkeypatch.setattr(game, "CGEventPost", event)
    played = request(game, "打开仓库", area=MINE)
    assert "传送点" in played.said and not game.held and not game.bag_open
    assert sum(e["kind"] == "RightMouseUp" for e in game.events) == 1
    # Monsters can be around, so nobody walks about.
    assert not game.done and not played.asked


@pytest.mark.parametrize("trouble", ["", "lost", "opens", "another language", "missed"])
def test_a_portal_leads_to_a_town_and_the_command_home(
    game: Hideout, monkeypatch: pytest.MonkeyPatch, trouble: str
) -> None:
    """In the real game the command was typed while the old area was still to be seen."""
    game.things = {"ROCK": (-200.0, -200.0)}
    game.bag = {0: Item("Portal Scroll", 30)}
    post, click, tries, clicks = game.CGEventPost, game.click, [], []
    if trouble == "missed":
        monkeypatch.setattr(navigation, "ENTERS", 1.0)

    def event(tap, message) -> None:
        post(tap, message)
        if message["kind"] == "RightMouseUp":
            game.things = {"THE FOREST ENCAMPMENT": (100.0, -80.0)}

    def through(ctrl: bool) -> None:
        if game.target() == "THE FOREST ENCAMPMENT":
            clicks.append(True)
            if trouble != "missed" or len(clicks) == 2:
                game.travel("1_2_town", {"SILK": (100.0, -200.0)})
        else:
            click(ctrl)

    def home() -> None:
        tries.append(game.journal.state.area_id)
        if trouble == "opens" and len(tries) == 1:
            # The letters were taken for keys.
            game.bag_open = True
        elif trouble != "lost" or len(tries) == 2:
            game.travel(HOME, {"MAP DEVICE": (330.0, 120.0)})

    monkeypatch.setattr(game, "CGEventPost", event)
    monkeypatch.setattr(game, "click", through)
    monkeypatch.setattr(navigation, "SURELY", 0.6)
    game.home, game.english = home, trouble != "another language"
    played = request(game, "回藏身处", area="1_2_3")
    assert played.said == "到藏身处了。" and not played.asked
    assert tries == ["1_2_town"] * (2 if trouble in ("lost", "opens") else 1)
    assert not game.bag_open and not game.held


def test_the_scroll_is_known_by_its_icon(
    game: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    visited, move = [], control.move_pointer

    def moved(x: float, y: float) -> None:
        move(x, y)
        visited.append(game.cell())

    def used(tap, message) -> None:
        post(tap, message)
        if message["kind"] == "RightMouseUp":
            game.used.append(game.cell())

    def go_back(bag: dict[int, Item], said: str, *cells: int) -> None:
        """The cells are those that the pointer has rested on, and the last one is what was used."""
        game.things, game.bag, game.used = {"ROCK": (-200.0, -200.0)}, bag, []
        visited.clear()
        played = request(game, "回藏身处", area="1_2_3")
        assert said in played.said and not game.bag_open
        seen = [cell for cell, _ in itertools.groupby(visited) if cell in bag]
        assert [cell for cell, _ in itertools.groupby(seen)] == [*cells], visited

    post = game.CGEventPost
    monkeypatch.setattr(game, "CGEventPost", used)
    monkeypatch.setattr(control, "move_pointer", moved)
    monkeypatch.setattr(navigation, "PORTAL_WAIT", 0.1)
    portal, orbs = Item("Portal Scroll", 24), Item("Chaos Orb", 7)
    wisdom, ring = Item("Scroll of Wisdom", 9), Item(
        "Woe Band", lines=("RARITY: RARE",)
    )
    no_portal, no_scroll = "不再使用卷轴", "没在背包里认出回城卷轴"
    go_back({0: orbs, 1: wisdom, 2: portal}, no_portal, 0, 1, 2)
    assert game.used == [2]
    # They lie elsewhere on the next day, and there are not as many of them. Most of them are known now.
    fewer = Item("Portal Scroll", 3)
    go_back({0: ring, 1: Item("Chaos Orb", 2), 5: wisdom, 7: fewer}, no_portal, 7)
    assert game.used == [7]
    go_back({0: ring, 1: orbs, 5: wisdom}, no_scroll, 0)
    go_back({1: orbs, 5: wisdom}, no_scroll)
    assert not game.used


def test_a_scroll_that_was_not_read_is_looked_for_again(
    game: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks, lies_at, used, post = [], Navigator.lies_at, [], game.CGEventPost

    async def nothing_at_first(self, wanted, origin):
        looks.append(True)
        return await lies_at(self, wanted, origin) if len(looks) > 1 else None

    def event(tap, message) -> None:
        post(tap, message)
        if message["kind"] == "RightMouseUp":
            used.append(game.cell())

    monkeypatch.setattr(Navigator, "lies_at", nothing_at_first)
    monkeypatch.setattr(navigation, "PORTAL_WAIT", 0.1)
    monkeypatch.setattr(game, "CGEventPost", event)
    game.things = {"ROCK": (-200.0, -200.0)}
    game.bag = {0: Item("Portal Scroll", 30)}
    request(game, "回藏身处", area="1_2_3")
    assert used == [0] and len(looks) == 2 and not game.bag_open


def test_a_wrong_memory_of_the_scroll_does_no_harm(
    game: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    learned = []
    monkeypatch.setattr(Icons, "find", lambda icons, icon: Known("Portal Scroll"))
    monkeypatch.setattr(Icons, "learn", lambda icons, *what: learned.append(what[1]))
    game.things, game.bag = {"ROCK": (-200.0, -200.0)}, {0: Item("Chaos Orb", 7)}
    played = request(game, "回藏身处", area="1_2_3")
    assert "没在背包里认出回城卷轴" in played.said and learned == [Known("Chaos Orb")]
    assert not any(event["kind"] == "RightMouseUp" for event in game.events)


def test_a_town_that_does_not_know_the_command(game: Hideout) -> None:
    at_the_mine(game)
    del game.things["WAYPOINT"]
    played = request(game, "回家", area="1_1_town")
    assert game.sent == ["/hideout"] and "不让" in played.said
    # A scroll is of no use here.
    assert not game.bag_open and not game.done


def in_a_town(game: Hideout) -> None:
    """In a town, from which the command leads home."""
    game.things = {"SILK": (100.0, -200.0)}
    game.home = lambda: game.travel(HOME, {"MAP DEVICE": (330.0, 120.0)})


@pytest.mark.parametrize("trouble", ["terminal", "menu", "draft", "chat open"])
def test_the_command_home_survives_what_blocks_it(game: Hideout, trouble: str) -> None:
    """Another window in front, the menu that Escape opens, and a chat that is open already have all kept the
    command from landing. It is only sent once the chat's input line shows it."""
    in_a_town(game)
    if trouble == "terminal":
        game.front = 999, "WindowsTerminal.exe"
    elif trouble == "menu":
        game.menu_open = True
    elif trouble == "draft":
        game.focus, game.draft = "chat", "/hideout"
    else:
        game.focus = "chat"
    played = request(game, "回藏身处", area="1_1_town")
    assert played.said == "到藏身处了。" and not played.asked
    assert game.journal.state.area_id == HOME and game.front == GAME
    assert not game.menu_open and not game.bag_open and not game.held
    # What was sent: the command, and before it at most the empty line that shut an open chat.
    assert game.sent[-1] == "/hideout" and game.sent.count("/hideout") == 1
    if trouble == "menu":
        assert "CONTINUE" in game.done


def test_the_escape_menu_and_the_chat_line_are_seen() -> None:
    words = [Word("CONTINUE", 800, 390, 928, 410), Word("OPTIONS", 810, 440, 918, 460)]
    seen = scene.arrange(words, (1728, 1000))
    assert scene.menu(seen).text == "CONTINUE"
    # One entry alone is a name in the world, and no menu.
    assert scene.menu(scene.arrange(words[:1], (1728, 1000))) is None
    # The command in the chat's input line, and the same word higher up or on the right.
    assert scene.draft([Word("/hideout", 20, 750, 110, 770)], (1728, 1000), "/hideout")
    assert not scene.draft(
        [Word("hideout", 20, 600, 110, 620)], (1728, 1000), "/hideout"
    )
    assert not scene.draft(
        [Word("/hideout", 1400, 750, 1490, 770)], (1728, 1000), "/hideout"
    )


def test_what_was_seen_once_is_found_from_elsewhere(game: Hideout) -> None:
    game.people = dict(PEOPLE)
    companion, _ = sent_to(game, STASH)
    assert game.done == ["STASH"]
    assert json.loads(places.FILE.read_text(encoding="utf-8"))[HOME][STASH]
    # Far away from it, another companion knows the way.
    game.place, game.stash_open, game.bag_open = (1300.0, 700.0), False, False
    game.events.clear()
    companion, trouble = sent_to(game, STASH)
    assert not trouble and game.stash_open and len(game.done) <= 6
    x, y = places_of(game.events)[0]
    assert x < 40 + 864 and y < 60 + 500


def test_the_map_device_is_found_like_the_stash(game: Hideout) -> None:
    game.people = dict(PEOPLE)
    # It is seen on the way to something else.
    sent_to(game, STASH)
    assert json.loads(places.FILE.read_text(encoding="utf-8"))[HOME][MAP_DEVICE]
    game.place, game.stash_open, game.bag_open = (-1100.0, -600.0), False, False
    game.events.clear()
    _, trouble = sent_to(game, MAP_DEVICE)
    # Nothing is clicked there.
    assert not trouble and set(game.done) == {"ground"} and len(game.done) <= 6
    assert "MAP DEVICE" in game.shown() and not game.held
    x, y = places_of(game.events)[0]
    assert x > 40 + 864 and y > 60 + 500


def test_a_place_is_only_known_as_long_as_the_names_agree(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(places, "FILE", tmp_path / "places.json")
    known, names = places.Places(), {"niko": (1.0, 0.0), "alva": (0.0, 2.0)}
    known.learn(HOME, STASH, (0.5, -0.5), names)
    # The character went one to the left and two up, and there is somebody else now.
    moved = {"niko": (2.0, 2.0), "alva": (1.1, 4.0), "einhar": (9.0, 9.0)}
    x, y = places.Places().find(HOME, STASH, moved)
    assert x == pytest.approx(1.55) and y == pytest.approx(1.5)
    assert known.find(HOME, FAUSTUS, moved) is None
    assert known.find("HideoutShapersRealm", STASH, moved) is None
    # One name can belong to anybody, and here the furniture was moved.
    assert known.find(HOME, STASH, {"niko": (2.0, 2.0)}) is None
    assert known.find(HOME, STASH, {"niko": (2.0, 2.0), "alva": (5.0, -4.0)}) is None
    # Nothing is known without names around it.
    known.learn(HOME, FAUSTUS, (1.0, 1.0), {"niko": (2.0, 2.0)})
    assert not known.knows(HOME, FAUSTUS)


def test_the_small_map_tells_ways(monkeypatch) -> None:
    side, share = places.READ_SIDE, places.READ_SIDE / scene.MAP_WIDTH

    def written(text: str, right: float, down: float) -> Word:
        """A name over an icon that is so many heights of the window away from the character."""
        x = side - places.CHARACTER[0] * share + right * places.SCALE * share
        y = places.CHARACTER[1] + down * places.SCALE - places.ABOVE_ICON
        return Word(text, x - 20, y * share - 6, x + 20, y * share + 6)

    words = [written("Faustus", -1, 0.5), written("Niko", 1, 1), written("Dan", 2, -2)]
    words += [written("Rin", 0, 1), written("Rin", 0, 2), written("40", 1, 0)]
    monkeypatch.setattr(places, "corner", lambda jpeg: words)
    ways = places.on_map(b"")
    assert ways.keys() == {"faustus", "niko", "dan"}
    assert ways["faustus"] == pytest.approx((-1, 0.5))
    assert places.direction(ways["faustus"]) in ("左", "左下")
    assert places.direction(ways["dan"]) == "右上"


def test_the_ground_is_seen_at_an_angle() -> None:
    wide = 16 / 9
    # A name below the character's own place stands over the ground right there.
    assert places.ground((0.5, 0.4), wide) == pytest.approx((0, 0))
    near = places.ground((0.6, 0.6), wide)
    away = places.ground((0.6, 0.1), wide)
    # What is higher up is farther away than it looks, to the side too.
    assert near[0] < 0.1 * wide < away[0] and -away[1] > 0.3 * 1.1 and near[1] < 0.2


def test_the_map_of_the_world_is_a_window() -> None:
    title = Word("WORLD", 290, 58, 375, 78)
    names = [Word("STASH", 900, 300, 960, 320), Word("The Coast", 300, 500, 380, 520)]
    seen = scene.arrange([title, *names], (1920, 1080))
    assert seen.left == "WORLD" and scene.covered(seen)
    # Somebody can stand where the title would be.
    seen = scene.arrange([title._replace(text="NIKO"), *names], (1920, 1080))
    assert not seen.left


@pytest.mark.parametrize(
    "said",
    [
        "Failed to use item: Portals are disabled here.",
        "You can't go to this area from here.",
        "Failed to use item: Porta1s are disabIed here",
    ],
)
def test_the_game_says_no(said: str) -> None:
    assert scene.refusals([Word("STASH", 0, 0, 1, 1), Word(said, 0, 0, 1, 1)])
    assert not scene.refusals([Word("#Rin: portals please", 0, 0, 1, 1)])


@pytest.mark.parametrize(
    "words, home",
    [
        ("回藏身处", True),
        ("帮我回到我的藏身处去。", True),
        ("先回家吧", True),
        ("go home", True),
        ("Go back to my hideout.", True),
        ("回藏身处然后打开仓库", False),
        ("藏身处在哪", False),
        ("不要回藏身处", False),
        ("去朋友的藏身处", False),
        ("go to his hideout", False),
        ("回去", False),
    ],
)
def test_only_the_own_hideout_is_home(words: str, home: bool) -> None:
    assert bool(navigation.HOME.fullmatch(words)) == home


@pytest.mark.parametrize("above", [0.0, places.ABOVE_GROUND])
def test_a_place_in_the_window_and_one_on_the_ground_are_the_same(above: float) -> None:
    for at in ((0.5, 0.5), (0.1, 0.3), (0.85, 0.7), (0.4, 0.15)):
        way = places.ground(at, 16 / 9, above)
        assert places.window(way, 16 / 9, above) == pytest.approx(at)
    # What is farther up is farther away than it looks.
    up, down = (places.ground((0.5, y), 16 / 9, 0)[1] for y in (0.2, 0.8))
    assert -up > down > 0


def test_an_open_chat_is_emptied_and_closed_on_the_way(monkeypatch) -> None:
    """The space bar would only write into it, and its line would be sent with the next command."""
    done = []

    async def press_key(key: str) -> None:
        done.append(key)

    async def press_button(action, at) -> None:
        done.append(at)
        player.view.words = ()

    async def settle(before) -> None:
        pass

    player = SimpleNamespace(
        companion=SimpleNamespace(places=None),
        in_front=lambda: None,
        note=lambda text: None,
        press_button=press_button,
        settle=settle,
        chatting=True,
        view=SimpleNamespace(scene="", words=("chat",), size=(1920, 1080)),
    )
    monkeypatch.setattr(navigation.control, "press_key", press_key)
    monkeypatch.setattr(
        scene, "chat_button", lambda words, size: (0.7, 0.37) if words else None
    )
    monkeypatch.setattr(scene, "covered", bool)
    monkeypatch.setattr(scene, "menu", lambda seen: None)
    asyncio.run(navigation.Navigator(player).clear())
    assert done == ["ctrl+a", "backspace", (0.7, 0.37)] and not player.chatting
