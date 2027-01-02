"""Clearing a map with a character that helps a mercenary to fight."""

from __future__ import annotations

import asyncio
import json
import math
from types import SimpleNamespace

import pytest

pytest.importorskip("cv2")


from companion import bars, chart, clearing, essences, loot, wander  # noqa: E402
from companion.loot import Drop  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from tests.battle import (
    GREEN,
    LOST,
    RED,
    SHIELD,
    Battle,
    Monster,
    Prisoner,
)  # noqa: E402
from tests.hideout import HEIGHT, WIDTH, eyes, plugged_in  # noqa: E402
from tests.test_companion_play import Played, request  # noqa: E402
from tests.wilds import CELL, Land  # noqa: E402

MAP = "MapWorldsStrand"
FIELD = """
S....
.....
 ....
 ...........
 ...........
     .......
"""


class NoLoot:
    """Nothing lies on the ground."""

    taste, on, task = None, False, None

    def __init__(self, *drops: Drop) -> None:
        self.drops, self.cleared = list(drops), 0
        self.trader = SimpleNamespace(attach=lambda process: None)

    async def answer(self, words: str, process: int, begin) -> None:
        return None

    async def look(self, hands, taste) -> list[Drop]:
        return self.drops

    async def clear(self, taste) -> str:
        self.cleared += 1
        self.drops = []
        return loot.PICKED.format(what="1 个 Chaos Orb")


@pytest.fixture
def field(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Battle:
    game = plugged_in(Battle({MAP: Land("Strand", FIELD)}, MAP), monkeypatch, tmp_path)
    for module in (wander, clearing):
        monkeypatch.setattr(module, "clock", game.clock)
    monkeypatch.setattr(clearing, "LINKS", 0.4)
    monkeypatch.setattr(clearing, "LINK_AGAIN", 0.1)
    monkeypatch.setattr(clearing, "ARRIVES", 0.5)
    monkeypatch.setattr(clearing, "ALONE", 3.0)
    eyes(game, monkeypatch)
    monkeypatch.setattr(clearing.ocr, "read", game.read)
    return game


def at(game: Battle, x: float, y: float, **more) -> None:
    """Puts a monster on a letter of the plan."""
    first = game.land.spots["S"]
    game.monsters.append(Monster((first[0] + x * CELL, first[1] + y * CELL), **more))


def clear(
    game: Battle, words: str = "把怪打光", looter: NoLoot | None = None
) -> Played:
    looter = looter or NoLoot()
    return request(
        game,
        words,
        area=game.area,
        before=lambda companion: setattr(companion, "looter", looter),
    )


# ---- The whole way


def test_the_sign_of_the_link_is_found_behind_many_others(field: Battle) -> None:
    field.sign_at = round(1.07 * HEIGHT)
    clear(field)
    assert field.links == 1


def profile() -> dict:
    path = wander.PICTURE.with_name("clear-profiles.jsonl")
    return json.loads(path.read_text(encoding="utf8"))


def test_profile_write_failure_does_not_hide_stop(field: Battle, monkeypatch) -> None:
    attempts = []

    async def stop(work):
        raise clearing.Stopped("测试中断")

    def fail(path, row):
        attempts.append(row["status"])
        raise OSError("disk full")

    monkeypatch.setattr(clearing.Clearing, "go", stop)
    monkeypatch.setattr(clearing.profiling, "save", fail)
    assert clear(field).said.endswith("测试中断")
    assert attempts == ["中断"]


def test_a_map_is_cleared(field: Battle) -> None:
    for x, y in ((3, 1), (3.4, 1.2), (8, 3), (8.3, 3.5), (9, 4)):
        at(field, x, y, life=0.8, bite=0.05)
    played = clear(field)
    row = profile()
    assert row["area"] == "Strand" and row["status"] == "完成"
    assert row["total_ms"] == sum(row["phases_ms"].values())
    assert row["phases_ms"]["combat"] > 0 and row["phases_ms"]["travel"] > 0
    assert field.killed == 5 and not field.monsters
    assert field.linked and field.links == 1
    assert "0 monsters remain." in field.chat
    assert "能走到的地方都走过了" in played.said and "一只怪也没剩" in played.said
    # Nothing stays down, and no model was asked.
    assert not field.right and not field.leading and not field.held and not played.asked


@pytest.mark.parametrize("words", ["清图", "打怪，清图", "clear the map"])
def test_only_what_is_of_value(field: Battle, words: str) -> None:
    """One monster is in the way."""
    at(field, 2, 1, life=0.8)
    held(field, 9, 3, "Wailing Essence of Fear")
    played = clear(field, words)
    assert not field.prisoners and "放出来 1 只精华怪" in played.said
    assert field.killed == 2
    assert clearing.ALL_OF_VALUE in played.said and clearing.FOR_VALUE in played.said


@pytest.mark.parametrize(
    "words, every",
    [
        ("清图", False),
        ("打怪清图", False),
        ("只打精华和坩埚", False),
        ("clear the map", False),
        ("清图 别打首领", False),
        ("把怪打光", True),
        ("把这张图清干净", True),
        ("全清", True),
        ("打光所有怪", True),
        ("clear the whole map", True),
        ("kill all monsters", True),
    ],
)
def test_the_words_for_both(words: str, every: bool) -> None:
    plain = wander.NOT_THE_BOSS.sub("", words)
    assert wander.FIGHTS.fullmatch(plain)
    assert bool(wander.ALL_OF_IT.search(plain)) == every


@pytest.mark.parametrize("words", ["打开地图", "洗地图", "把精华放回仓库"])
def test_that_is_something_else(words: str) -> None:
    assert not wander.FIGHTS.fullmatch(words)


@pytest.mark.parametrize("begins", [wander.SPEED, wander.FASTEST])
def test_the_speed_is_measured_right(monkeypatch, begins: float) -> None:
    """The character jumps every few seconds, and what was much too fast comes down again."""
    now, at = [100.0], [0.0]
    monkeypatch.setattr(wander, "clock", lambda: now[0])
    monkeypatch.setattr(wander.chart, "square", lambda corner: None)
    monkeypatch.setattr(wander.chart, "read", lambda square: None)
    monkeypatch.setattr(wander.chart, "shown", lambda square, marks: True)
    walk = wander.Walk.__new__(wander.Walk)
    walk.known, walk.down, walk.free_since, walk.planned = None, True, 0.0, 1e9
    walk.speed, walk.moments, walk.counted = begins, [], 0.0

    class Known:
        @property
        def at(self) -> tuple[float, float]:
            return at[0], 0.0

        def add(self, marks, steps) -> bool:
            at[0] += moved[0]
            return True

    walk.chart, moved, speeds = Known(), [0.0], []
    for look in range(100):
        now[0] += 0.3
        moved[0] = wander.SPEED * wander.UNIT * 0.3
        if look % 12 == 5:
            walk.free_since = now[0]
            moved[0] += 0.5 * wander.UNIT
        walk.steps = walk.speed * wander.UNIT * 0.3, 0.0
        walk.take(None)
        speeds.append(walk.speed)
    assert speeds[-1] < 1.2 * wander.SPEED and max(speeds) <= begins + 0.01


def test_outside_of_a_map_nobody_fights(field: Battle) -> None:
    field.lands["1_1_2"] = Land("The Coast", FIELD)
    field.enter("1_1_2")
    field.loaded = 0.0
    assert clear(field).said.endswith(clearing.NOT_HERE)
    assert not field.links and not field.done


# ---- Shrines


def shrine(game: Battle, x: float, y: float, name: str = "Acceleration Shrine") -> None:
    first = game.land.spots["S"]
    game.shrines[first[0] + x * CELL, first[1] + y * CELL] = name


def test_shrines_are_activated_while_a_map_is_cleared(field: Battle) -> None:
    shrine(field, 3, 1)
    shrine(field, 9, 4, "Lightning Shrine")
    at(field, 3.4, 1.2, life=1.0)
    played = clear(field)
    assert field.taken == ["Acceleration Shrine", "Lightning Shrine"]
    assert "激活了 2 座神龛（Acceleration Shrine、Lightning Shrine）" in played.said
    assert field.killed == 1 and "能走到的地方都走过了" in played.said


def test_a_shrine_is_clicked_until_its_sign_is_gone(field: Battle) -> None:
    shrine(field, 3, 1)
    field.misses = 2
    assert "激活了 1 座神龛" in clear(field).said and not field.shrines


def test_a_shrine_can_guard_the_monsters(field: Battle) -> None:
    shrine(field, 3, 1, "Divine Shrine")
    at(field, 3.4, 1.2, life=0.8)
    field.guarded = True
    clear(field)
    assert not field.shrines and field.killed == 1


def test_a_shrine_that_cannot_be_clicked_ends_nothing(field: Battle) -> None:
    shrine(field, 3, 1)
    field.misses = 1000
    said = clear(field).said
    assert "还有 1 座神龛没激活成" in said and "能走到的地方都走过了" in said


@pytest.mark.parametrize("words", ["激活神龛", "activate the shrine"])
def test_only_the_shrines(field: Battle, words: str) -> None:
    shrine(field, 1.5, 1)
    at(field, 9, 4)
    played = clear(field, words)
    assert field.taken == ["Acceleration Shrine"] and not field.killed
    assert "激活了 1 座神龛" in played.said and "清图" not in played.said
    assert not field.right and not field.leading and not played.asked


def test_there_is_no_shrine(field: Battle) -> None:
    assert clearing.NO_SHRINES in clear(field, "去开附近的神龛").said


@pytest.mark.parametrize(
    "words, name",
    [
        (["Acceleration Shrine"], "Acceleration Shrine"),
        (["Lightning", "Shrine"], "Lightning Shrine"),
        (["AccelerationShrine"], "Acceleration Shrine"),
        (["Gloomtalon the Broken Cliff"], ""),
        ([], ""),
    ],
)
def test_the_name_of_a_shrine(monkeypatch, words: list[str], name: str) -> None:
    said = [SimpleNamespace(text=word) for word in words]
    monkeypatch.setattr(clearing.ocr, "read", lambda image: said)
    image = Image.new("RGB", (2560, 1440))
    assert clearing.Clearing.shrine_named(image) == name


# ---- Monsters that essences hold


def held(game: Battle, x: float, y: float, *names: str, **more) -> Prisoner:
    first = game.land.spots["S"]
    one = Prisoner((first[0] + x * CELL, first[1] + y * CELL), *names, **more)
    game.prisoners.append(one)
    return one


def test_a_monster_that_essences_hold_is_freed_and_killed(field: Battle) -> None:
    held(field, 3, 1, "Shrieking Essence of Woe", "Wailing Essence of Contempt")
    field.vaal_orbs = 2
    played = clear(field, "清图")
    assert not field.prisoners and not field.monsters and field.killed == 1
    assert "放出来 1 只精华怪" in played.said
    # These are not worth a Vaal Orb.
    assert not field.vaal_orbs_used and not played.asked


@pytest.mark.parametrize("becomes", [None, ["Shrieking Essence of Hysteria"]])
def test_a_vaal_orb_is_used_on_purple_ones(field: Battle, becomes) -> None:
    held(field, 3, 1, "Shrieking Essence of Misery", becomes=becomes)
    field.vaal_orbs = 2
    played = clear(field, "清图")
    assert field.vaal_orbs_used == 1
    assert not field.prisoners and field.killed == 1
    assert "用了 1 颗瓦尔宝珠" in played.said


@pytest.mark.parametrize("many, hurt_for", [(6, 14.0), (2, 14.0), (6, 999.0)])
def test_one_with_very_many_essences_waits_for_the_shield(
    field: Battle, monkeypatch, capsys, many: int, hurt_for: float
) -> None:
    kinds = "Woe", "Contempt", "Fear", "Greed", "Hatred", "Anger"
    monkeypatch.setattr(clearing, "PREPARES", 25.0 if hurt_for < 99 else 4.0)
    monkeypatch.setattr(clearing, "FULL", 0.95)
    held(field, 3, 1, *(f"Wailing Essence of {kind}" for kind in kinds[:many]))
    begun, freed, advance, let_out = field.clock(), [], field.advance, field.let_out

    def hurt() -> None:
        advance()
        if 1 < field.clock() - begun < hurt_for:
            field.shield = min(field.shield, 0.85)

    def out(one: Prisoner) -> None:
        freed.append(field.shield)
        let_out(one)

    field.advance, field.let_out = hurt, out
    clear(field, "清图")
    said = capsys.readouterr().out
    if hurt_for > 99:
        # The mercenary is there, and that is enough after a while.
        assert freed[0] < 0.9 and "不再等了" in said
    elif many == 6:
        assert freed[0] > 0.9 and said.count("等护盾满") == 1
    else:
        assert freed[0] < 0.9


def test_without_a_vaal_orb_it_is_freed_as_it_is(field: Battle) -> None:
    held(field, 3, 1, "Shrieking Essence of Misery")
    played = clear(field, "清图")
    assert field.killed == 1 and "没有瓦尔宝珠的图标" in played.said


def test_essences_hold_it_until_its_sign_is_gone(field: Battle) -> None:
    held(field, 3, 1, "Wailing Essence of Fear")
    # That is one time at each place where the monster can be.
    field.unreadable = len(clearing.ON_HELD)
    played = clear(field, "清图")
    assert not field.unreadable and not field.prisoners and field.killed == 1
    assert "放出来 1 只精华怪" in played.said


def test_what_the_game_says_about_them_can_cover_the_small_map(field: Battle) -> None:
    field.then[25] = lambda: setattr(field, "covered", True)
    assert clearing.ALL_OF_VALUE in clear(field, "清图").said
    assert not field.covered and not field.tabs_pressed


@pytest.mark.parametrize("wish", ["清图", "清图，别用宝珠"])
def test_no_orb_is_used_by_a_click_on_the_monster(
    field: Battle, monkeypatch: pytest.MonkeyPatch, wish: str
) -> None:
    """The picture of the orb is over the monster, where the first click would be."""
    over_it = 0, -0.13 + clearing.ORB_BELOW
    monkeypatch.setattr(clearing, "ON_HELD", (over_it, *clearing.ON_HELD))
    held(field, 3, 1, "Wailing Essence of Fear")
    field.vaal_orbs = 2
    clear(field, wish)
    assert field.killed == 1 and not field.vaal_orbs_used


@pytest.mark.parametrize("wish", ["清图，别用宝珠", "清图，别用瓦尔宝珠"])
def test_the_player_can_keep_the_vaal_orbs(field: Battle, wish: str) -> None:
    held(field, 3, 1, "Shrieking Essence of Misery")
    field.vaal_orbs = 2
    played = clear(field, wish)
    assert field.killed == 1 and not field.vaal_orbs_used
    assert "瓦尔宝珠" not in played.said


def test_the_monsters_around_it_come_first(field: Battle) -> None:
    held(field, 3, 1, "Wailing Essence of Fear")
    at(field, 3.4, 1.2, life=1.5)
    left = []
    field.let_out, out = lambda one: (left.append(len(field.monsters)), out(one)), (
        field.let_out
    )
    clear(field, "清图")
    assert left == [0] and field.killed == 2


@pytest.mark.parametrize(
    "lines, found, worth",
    [
        (
            [
                "NOBLE DEAD",
                "SHRIEKING ESSENCE OF MISERY",
                "WAILINGESSENCEOFSORROW",
                "THE MONSTER IS IMPRISONED BY POWERFUL ESS",
            ],
            [("Shrieking", "Misery"), ("Wailing", "Sorrow")],
            True,
        ),
        (
            ["DEAFENING ESSENCE OF 5CORN", "ESSENCE OF HORROR", "IS IMPRISONED BY"],
            [("Deafening", "Scorn"), ("", "Horror")],
            False,
        ),
        (
            ["SCREAMING ESSENCE OF SPITE", "MONSTER IS IMPRISONED"],
            [("Screaming", "Spite")],
            False,
        ),
        # This one lies on the ground.
        (["SHRIEKING ESSENCE OF MISERY"], None, False),
    ],
)
def test_what_the_game_says_about_them(lines, found, worth) -> None:
    assert essences.told(lines) == found
    assert essences.worth_a_vaal_orb(essences.told(lines) or []) == worth


def test_two_readings_have_more_than_one() -> None:
    first = essences.told(["ESSENCE OF ANGER", "MONSTER IS IMPRISONED"])
    second = essences.told(
        ["SCREAMING ESSENCE OF ANGER", "SHRIEKING ESSENCE OF MISERY", "IS IMPRISONED"]
    )
    both = essences.together(first, second)
    assert both == [("Screaming", "Anger"), ("Shrieking", "Misery")]
    assert essences.worth_a_vaal_orb(both) and not essences.worth_a_vaal_orb(first)


def test_a_purple_one_that_was_missed_at_first(field: Battle, monkeypatch) -> None:
    """The first reading lacks a line, the larger picture has it."""
    held(field, 3, 1, "Shrieking Essence of Misery", "Wailing Essence of Fear")
    field.vaal_orbs = 1
    above = clearing.Clearing.said_above
    monkeypatch.setattr(
        clearing.Clearing,
        "said_above",
        staticmethod(
            lambda image, at: [w for w in above(image, at) if "MISERY" not in w.text]
        ),
    )
    clear(field, "清图")
    assert field.vaal_orbs_used == 1 and field.killed == 1


class Dropped(NoLoot):
    """The essences lie where the monster has died, a moment later, and can only be seen from close by."""

    def __init__(self, field: Battle, at, many: int) -> None:
        super().__init__(
            Drop(SimpleNamespace(at=(0.55, 0.5)), "currency", "Wailing Essence of Fear")
        )
        self.field, self.at, self.lying, self.died = field, at, many, None

    async def look(self, hands, taste) -> list[Drop]:
        if self.field.killed and self.died is None:
            self.died = self.field.clock()
        close = self.field.off(self.at) < 0.6 * wander.UNIT
        there = self.died is not None and self.field.clock() - self.died > 1.5
        return self.drops if self.lying and close and there else []

    async def clear(self, taste) -> str:
        self.cleared += 1
        self.lying -= 1
        return loot.PICKED.format(what="1 个恐惧之哀嚎精华")


@pytest.mark.parametrize("words", ["清图", "把怪打光"])
def test_nobody_leaves_before_the_essences_are_there(field: Battle, words) -> None:
    """The monster gets away from the character, and there is another one to go to."""
    held(field, 3, 1, "Wailing Essence of Fear", "Wailing Essence of Rage")
    held(field, 9, 4, "Wailing Essence of Woe")
    first = field.land.spots["S"]
    away = first[0] + 1.2 * CELL, first[1] + 1 * CELL
    left = []

    def let_out(one: Prisoner) -> None:
        left.append(looter.lying)
        field.prisoners.remove(one)
        at = away if len(left) == 1 else one.at
        field.monsters.append(Monster(at, life=0.8, moves=False))

    field.let_out, looter = let_out, Dropped(field, away, 2)
    clear(field, words, looter)
    assert not looter.lying and left == [2, 0] and field.killed == 2
    row = profile()
    assert row["essences"] == row["released"] == 2
    assert row["pickups"] >= 2 and row["phases_ms"]["release"] > 0


class Apart(Dropped):
    """One of the essences lies where the monster has died, and the others lie farther away."""

    async def look(self, hands, taste) -> list[Drop]:
        if self.cleared == 1:
            first = self.field.land.spots["S"]
            self.at = first[0] + 2.5 * CELL, first[1] + 3.2 * CELL
        return await super().look(hands, taste)


def test_the_essences_that_are_missing_are_looked_for(field: Battle, tmp_path) -> None:
    held(
        field, 3, 1, *(f"Wailing Essence of {what}" for what in ("Fear", "Rage", "Woe"))
    )
    looter = Apart(field, field.prisoners[0].at, 3)
    clear(field, "清图", looter)
    assert not looter.lying and not [*tmp_path.rglob("essences/*.jpg")]


def test_a_picture_is_kept_if_essences_are_missing(field: Battle, tmp_path) -> None:
    held(
        field, 3, 1, *(f"Wailing Essence of {what}" for what in ("Fear", "Rage", "Woe"))
    )
    clear(field, "清图", Dropped(field, field.prisoners[0].at, 1))
    assert len([*tmp_path.rglob("essences/*.jpg")]) == 1


def test_a_monster_out_of_sight_is_looked_for(field: Battle, monkeypatch) -> None:
    """Nothing of it can be seen from where it was."""
    held(field, 3, 1, "Wailing Essence of Fear")
    first = field.land.spots["S"]
    away = first[0] + 5.5 * CELL, first[1] + 3 * CELL

    def let_out(one: Prisoner) -> None:
        field.prisoners.remove(one)
        field.monsters.append(Monster(away, life=0.8, moves=False))

    field.let_out, looter = let_out, Dropped(field, away, 1)
    clear(field, "清图", looter)
    assert not looter.lying


def test_the_picture_of_an_orb_can_be_hidden_for_a_moment(
    field: Battle, monkeypatch
) -> None:
    held(field, 3, 1, "Shrieking Essence of Misery")
    field.vaal_orbs, looks, glows = 1, [], clearing.Clearing.glows
    monkeypatch.setattr(
        clearing.Clearing,
        "glows",
        staticmethod(
            lambda image, at: (looks.append(at), len(looks) > 1 and glows(image, at))[1]
        ),
    )
    clear(field, "清图")
    assert field.vaal_orbs_used == 1 and len(looks) == 2


def test_something_in_the_way_does_not_end_a_retreat(
    field: Battle, monkeypatch
) -> None:
    """The small map does not show it, and the character cannot slide along it."""
    for x in (7.4, 7.8):
        at(field, x, 3.2, life=2.5, bite=0.45, moves=False)
    free, post, went = field.land.free, [], []

    def hurt(x: float, y: float) -> bool:
        if not post and field.lowest < 0.5:
            post.append((*field.place, field.clock()))
        if post:
            left, middle, since = post[0]
            if not went and math.dist(field.place, (left, middle)) > 0.6 * wander.UNIT:
                went.append(field.clock() - since)
            off, down = math.hypot(x - left, y - middle), y - middle
            # It is only open below.
            if 8 < off < 14 and down < 0.7 * off:
                return False
        return free(x, y)

    monkeypatch.setattr(field.land, "free", hurt)
    clear(field)
    assert went and went[0] < 3


def test_a_death_is_noticed_while_it_gets_away(field: Battle, monkeypatch) -> None:
    for x in (7.4, 7.8):
        at(field, x, 3.2, life=9, bite=0.6, moves=False)
    shown, died = field.shown, []

    def dead() -> dict[str, tuple[float, float]]:
        if field.lowest > 0.45:
            return shown()
        died.append(field.clock())
        field.pace, field.shield = 0.0, 0.05
        return {"RESURRECT AT CHECKPOINT": (WIDTH / 2, HEIGHT / 2)}

    monkeypatch.setattr(field, "shown", dead)
    assert "角色死了" in clear(field).said
    assert profile()["status"] == "死亡"
    # It does not try to walk for long.
    assert field.clock() - died[0] < 6


def bare(monkeypatch) -> clearing.Clearing:
    """Only what these tests need of it."""
    monkeypatch.setattr(clearing, "clock", lambda: 100.0)
    work = clearing.Clearing.__new__(clearing.Clearing)
    work.p = SimpleNamespace(note=lambda text: None)
    work.no_room, work.tried, work.prize, work.low = [], {}, None, 0
    return work


def test_what_there_is_no_room_for_is_not_tried_again(monkeypatch) -> None:
    work, label = bare(monkeypatch), SimpleNamespace(at=(0.5, 0.5))
    divine = Drop(label, "currency", "Divine Orb")
    chaos = Drop(label, "currency", "Chaos Orb")
    map_ = Drop(label, "map", "Map (Tier 7)")
    one = loot.STAYED.format(what=loot.called("currency", "Divine Orb"))
    work.find_no_room([divine, map_], one)
    assert work.worth_a_try(divine) and not work.no_room
    both = "、".join(loot.called(drop.kind, drop.name) for drop in (divine, map_))
    work.find_no_room([divine, map_], loot.STAYED.format(what=both))
    assert len(work.no_room) == 2
    assert not work.worth_a_try(divine) and not work.worth_a_try(map_)
    assert work.worth_a_try(chaos)


@pytest.mark.parametrize("many, low", [(0, 0), (5, 0), (6, 1)])
def test_who_has_many_essences_is_dangerous(monkeypatch, many: int, low: int) -> None:
    work = bare(monkeypatch)
    work.best = bars.Own(1.0, 1.0)
    work.prize = clearing.Prize((0, 0), many, 90.0, (0, 0), 90.0)
    work.feel(bars.Own(1.0, 0.45))
    assert work.low == low


def test_how_many_essences_were_picked_up() -> None:
    said = "捡起来的有：2 个恐惧之尖啸精华、1 个Coreaming Essence of Zeal、1 张 T6 地图、1 个幻色石"
    assert clearing.essences_in(said) == 3


# ---- The link


def test_a_link_that_breaks_is_made_again(field: Battle) -> None:
    at(field, 8, 3, life=1.0)
    field.then[40] = lambda: setattr(field, "linked", False)
    clear(field)
    assert field.linked and field.links == 2 and not field.monsters


@pytest.mark.parametrize("back", [True, False])
def test_a_link_that_cannot_be_made_again_does_not_end_the_map(
    field: Battle, monkeypatch, tmp_path, back: bool
) -> None:
    """The mana can be used up for a while, for example."""
    monkeypatch.setattr(wander, "PICTURE", tmp_path / "chart.png")
    monkeypatch.setattr(clearing, "LINK_LATER", 2.0, raising=False)

    def breaks() -> None:
        field.linked = field.mana = False

    field.then[40] = breaks
    if back:
        at(field, 8, 3, life=1.0)
        # There is some again after the first tries.
        for views in range(50, 3000, 10):
            field.then[views] = lambda: setattr(
                field, "mana", field.links > clearing.MOST_LINKS
            )
    played = clear(field)
    assert "用了大约" in played.said and "一时接不上" in played.said
    assert field.linked == back and not field.monsters
    assert field.links > clearing.MOST_LINKS and (tmp_path / "unlinked.jpg").exists()


def test_a_mercenary_who_is_gone_for_a_moment_does_not_end_the_map(
    field: Battle, monkeypatch
) -> None:
    monkeypatch.setattr(clearing, "ALONE", 1.0)
    follow = field.follow

    def goes() -> None:
        field.mercenary, field.linked, field.follow = None, False, lambda to: None

    field.then[40] = goes
    field.then[90] = lambda: setattr(field, "follow", follow)
    assert "用了大约" in clear(field).said


def test_the_character_goes_to_a_mercenary_who_is_too_far_away(
    field: Battle, capsys
) -> None:
    """In the real game the same try was repeated from where it had failed, until the character died."""

    def far(to: tuple[float, float]) -> None:
        # They stop where they are when the character tries it.
        if field.links == 1:
            field.mercenary = to[0] + 0.5 * wander.UNIT, to[1]

    def stays() -> None:
        field.linked, field.follow, field.reaches = False, far, 0.35

    field.then[40] = stays
    clear(field)
    assert "走近一点再链接" in capsys.readouterr().out and field.linked


def test_nobody_can_be_linked_to_a_pet(field: Battle) -> None:
    field.pet = True
    clear(field)
    assert field.linked and field.links == 2


def test_without_mana_it_stops(field: Battle) -> None:
    field.mana = False
    played = clear(field)
    assert played.said.endswith(clearing.NOT_LINKED)
    assert field.links == clearing.MOST_LINKS


def test_without_a_mercenary_it_stops(field: Battle) -> None:
    field.mercenary = None
    field.follow = lambda to: None
    assert clear(field).said.endswith(clearing.NOBODY)
    assert not field.links


# ---- Trouble


def test_who_is_hurt_gets_away_first(field: Battle) -> None:
    # They stay where they are, and so the shield comes back.
    for x in (7.4, 7.8):
        at(field, x, 3.2, life=2.5, bite=0.45, moves=False)
    played = clear(field)
    assert 0.1 < field.lowest < clearing.WEAK
    assert "能走到的地方都走过了" in played.said or "你来" in played.said
    assert not field.right and not field.leading


def test_it_stops_if_that_does_not_help(field: Battle, monkeypatch) -> None:
    # With the usual numbers this takes very many retreats; fewer are enough to see that it does stop.
    monkeypatch.setattr(clearing, "MOST_RETREATS", 2)
    at(field, 4, 1, life=60, bite=0.12)
    played = clear(field)
    assert played.said.endswith((clearing.IN_TROUBLE, clearing.TOO_HARD))
    assert not field.right and not field.leading


class Retreat:
    """A character getting away, with time passing only when it looks at its bars."""

    def __init__(self, monkeypatch, shield, fled: int = 0) -> None:
        self.now, self.shield, self.headed = 1000.0, shield, []
        monkeypatch.setattr(clearing, "clock", lambda: self.now)
        monkeypatch.setattr(clearing, "TICK", 0)
        work = clearing.Clearing.__new__(clearing.Clearing)
        work.p = SimpleNamespace(
            note=lambda text: None,
            companion=SimpleNamespace(show=lambda text: None),
        )
        work.prize, work.best, work.low = None, bars.Own(1.0, 1.0), 2
        work.fled = [self.now - number for number in range(fled)]
        work.shown, work.dashed, work.planned = "", 1.0, 1.0
        work.goal, work.down = None, False
        unit = clearing.UNIT
        work.chart = SimpleNamespace(
            at=(0.0, 0.0), trail=[(-5 * unit, 0.0), (0.0, 0.0)]
        )
        work.seen = SimpleNamespace(own=bars.Own(1.0, shield(self.now)))
        work.halt = lambda: None
        work.check_area = lambda: None
        work.stands = lambda: False
        work.wanted = lambda: []
        work.head_for = self.headed.append
        work.look = self.nothing
        work.glance = self.glance
        self.work = work

    async def nothing(self) -> None:
        return None

    async def glance(self) -> bool:
        self.now += 0.5
        self.work.seen = SimpleNamespace(own=bars.Own(1.0, self.shield(self.now)))
        self.work.feel(self.work.seen.own)
        return True

    def flee(self) -> float:
        began = self.now
        asyncio.run(self.work.flee())
        return self.now - began


def test_retreating_again_and_again_is_no_reason_to_leave_the_map(monkeypatch) -> None:
    # The shield comes back at once and five retreats are already lately, and still it only stays away longer
    # and goes farther back, instead of giving the map up.
    retreat = Retreat(monkeypatch, lambda now: 0.9, fled=5)
    assert retreat.flee() >= clearing.AWAY_MOST
    assert math.dist(retreat.headed[0], (0.0, 0.0)) > clearing.BACK * clearing.UNIT


def test_it_gives_up_only_after_very_many_retreats(monkeypatch) -> None:
    retreat = Retreat(monkeypatch, lambda now: 0.9, fled=clearing.MOST_RETREATS)
    with pytest.raises(clearing.Stopped) as stopped:
        retreat.flee()
    assert str(stopped.value) == clearing.TOO_HARD


def test_waiting_goes_on_while_the_shield_is_still_down(monkeypatch) -> None:
    # It comes back only after the usual time away is up, and that is waited for instead of giving up.
    retreat = Retreat(
        monkeypatch,
        lambda now: 0.3 if now - 1000.0 < clearing.RETREATS + 2 else 0.9,
    )
    assert clearing.RETREATS < retreat.flee() < clearing.WAITS


def test_it_stops_if_the_shield_never_comes_back(monkeypatch) -> None:
    retreat = Retreat(monkeypatch, lambda now: 0.3)
    with pytest.raises(clearing.Stopped) as stopped:
        retreat.flee()
    assert str(stopped.value) == clearing.IN_TROUBLE
    assert retreat.now - 1000.0 >= clearing.WAITS


def test_a_monster_that_cannot_be_hurt_is_left_alone(field: Battle) -> None:
    at(field, 3, 1, life=1e9, moves=False)
    at(field, 9, 4)
    played = clear(field)
    assert field.killed == 1
    assert "还剩 1 只怪" in played.said


def test_the_player_can_stop_it_during_a_fight(field: Battle) -> None:
    at(field, 2, 1, life=1e9)

    def pull() -> None:
        assert field.right
        field.pointer = 1500.0, 300.0

    field.then[25] = pull
    assert clear(field).said.endswith("你动了鼠标，我先停手。")
    assert profile()["status"] == "中断"
    assert not field.right


# ---- What lies on the ground


def test_things_are_picked_up_on_the_way(field: Battle) -> None:
    label = SimpleNamespace(at=(0.55, 0.5))
    looter = NoLoot(Drop(label, "currency", "Chaos Orb"))
    clear(field, looter=looter)
    assert looter.cleared == 1


class Pile(NoLoot):
    """So many essences with one name, of which one can be picked up at a time. Then something comes in between."""

    def __init__(self, lying: int, says: str) -> None:
        label = SimpleNamespace(at=(0.55, 0.5))
        super().__init__(Drop(label, "currency", "Wailing Essence of Rage"))
        self.lying, self.says = lying, says

    async def look(self, hands, taste) -> list[Drop]:
        return self.drops if self.lying else []

    async def clear(self, taste) -> str:
        self.cleared += 1
        self.lying -= 1
        return self.says


def test_all_of_a_pile_is_picked_up_although_monsters_come(field: Battle) -> None:
    pile = Pile(5, clearing.MONSTERS_COME)
    clear(field, looter=pile)
    assert pile.lying == 0


def test_what_cannot_be_picked_up_is_left_for_a_while(field: Battle) -> None:
    pile = Pile(99, loot.STAYED.format(what="狂怒之哀嚎精华"))
    clear(field, looter=pile)
    assert 2 <= pile.cleared <= 6


def test_loot_interrupted_by_monsters_is_tried_again(field: Battle) -> None:
    class Interrupted(NoLoot):
        async def clear(self, taste) -> str:
            self.cleared += 1
            if self.cleared < 3:
                return "有怪来了，先不捡"
            self.drops = []
            return loot.PICKED.format(what="1 个 Chaos Orb")

    label = SimpleNamespace(at=(0.55, 0.5))
    looter = Interrupted(Drop(label, "currency", "Chaos Orb"))
    clear(field, looter=looter)
    # Two interruptions do not use up the tries for this name.
    assert looter.cleared == 3


# ---- The bars


def drawn(*those, size=(2560, 1440)) -> bars.Seen:
    """Bars as the game draws them: the place of the middle, the colour, and how much is left."""
    image = Image.new("RGB", size, (60, 70, 90))
    pen = ImageDraw.Draw(image)
    unit = size[1] / 1440
    for x, y, colour, left in those:
        x, y = x - 46 * unit, y - 5 * unit
        end = x + 92 * unit
        pen.rectangle((x - 3, y - 2, end + 3, y + 12 * unit), fill=(25, 14, 10))
        pen.rectangle((x, y, end, y + 10 * unit), fill=LOST)
        pen.rectangle((x, y, x + 92 * unit * left, y + 10 * unit), fill=colour)
    return bars.read(image)


@pytest.mark.parametrize("size", [(2560, 1440), (1920, 1080), (3440, 1440)])
def test_bars_are_told_apart(size) -> None:
    seen = drawn(
        (600, 500, RED, 0.4), (900, 300, GREEN, 1), (1100, 700, RED, 1), size=size
    )
    assert [round(bar.left, 1) for bar in seen.monsters] == [0.4, 1.0]
    assert len(seen.allies) == 1
    x, y = seen.monsters[0].at
    assert abs(x * size[0] - 600) < 5 and abs(y * size[1] - 500) < 5


def test_bars_that_lie_over_each_other(field: Battle) -> None:
    assert len(drawn((600, 500, RED, 0.6), (650, 515, RED, 0.6)).monsters) == 2


def test_blood_is_no_bar() -> None:
    image = Image.new("RGB", (2560, 1440), (60, 70, 90))
    pen = ImageDraw.Draw(image)
    pen.rectangle((300, 300, 700, 700), fill=(120, 20, 20))
    pen.rectangle((900, 300, 992, 310), fill=RED)
    assert not bars.read(image).monsters


@pytest.mark.parametrize("share", [0.2, 0.5, 0.9])
def test_the_shield_of_the_character_is_read(share: float) -> None:
    image = Image.new("RGB", (2560, 1440), (60, 70, 90))
    pen = ImageDraw.Draw(image)
    pen.rectangle((1211, 466, 1349, 477), fill=(70, 160, 85))
    pen.rectangle((1211, 466, 1211 + 138 * share, 468), fill=SHIELD)
    own = bars.read(image).own
    assert own.life > 0.95 and own.shield == pytest.approx(share, abs=0.03)


def test_no_fight_goes_on_for_ever(monkeypatch) -> None:
    """In the game bars came and went for minutes, so that there was always a change, and the log told nothing."""
    now, notes = [0.0], []
    monkeypatch.setattr(clearing, "clock", lambda: now[0])
    work = clearing.Clearing.__new__(clearing.Clearing)
    work.p = SimpleNamespace(note=notes.append)
    work.chart, work.seen = SimpleNamespace(at=(0.0, 0.0)), SimpleNamespace(
        monsters=[1]
    )
    work.fight, work.told_fight, work.inside, work.tough_until = None, 0.0, False, 0.0

    def lasts(seconds: int, walks: float = 0.0) -> int:
        for second in range(seconds):
            work.last_prey, now[0] = now[0], now[0] + 1
            work.chart.at = work.chart.at[0] + walks, 0.0
            if work.endless(now[0]):
                return second
        return seconds

    assert 58 <= lasts(100) <= 63
    assert sum("还在打" in note for note in notes) >= 2
    # Someone who goes on through a crowd, or fights the boss, has a reason.
    work.fight = None
    assert lasts(200, walks=chart.UNIT / 20) == 200
    work.fight, work.inside = None, True
    assert lasts(200) == 200
