"""The player's item filter: which one is in use, and what its colours mean."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from companion import filters
from companion.filters import CURRENCY, MAP, NONE, OTHER, UNIQUE, Reader, chosen, parse
from tests.ground import (
    BEST,
    BLACK,
    BROWN,
    DIM,
    GOOD_MAP,
    LOW_MAP,
    FILTER,
    MONEY,
    ORANGE,
    SCRAP,
    SETTINGS,
    THREAD,
    WHITE,
)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "production_Config.ini").write_text(
        SETTINGS.format(name="mine"), "utf-8"
    )
    (tmp_path / "mine.filter").write_text(FILTER, "utf-8")
    return tmp_path


def test_each_look_says_what_it_is_for() -> None:
    looks = {}
    for rule in parse(FILTER).rules:
        looks.setdefault(rule.look, []).append(rule.kind)
    assert looks == {
        BEST: [UNIQUE],
        # The iron ring is hidden, so its colours are not there.
        (WHITE, BROWN): [UNIQUE],
        MONEY: [CURRENCY],
        # This rule names no class, but all that it names is currency.
        (WHITE, ORANGE): [CURRENCY],
        SCRAP: [CURRENCY, OTHER],
        (DIM[0], BLACK): [CURRENCY],
        # Maps, and what goes into the map device with them. Some armour looks like the latter, and gold like low maps.
        GOOD_MAP: [MAP],
        (LOW_MAP[0], BLACK): [MAP, OTHER],
        THREAD: [CURRENCY, OTHER],
        ((255, 255, 119), BLACK): [OTHER],
        # The world shines through the ground of the last one.
        None: [CURRENCY],
    }


def test_names_of_currency_are_collected() -> None:
    assert parse(FILTER).money == {
        "Chaos Orb",
        "Orb of Alchemy",
        # The sign for a remark is a part of this one.
        "Orb # of Tests",
        "Armourer's Scrap",
        "Scroll of Wisdom",
        "Legion Thread",
        "Sacred Blossom",
    }


@pytest.mark.parametrize(
    "condition, kind",
    [
        ("Rarity Unique", UNIQUE),
        ("Rarity = Unique", UNIQUE),
        ("Rarity == unique", UNIQUE),
        ("Rarity >= Unique", UNIQUE),
        ("Rarity > Rare", UNIQUE),
        ("Rarity >= Rare", OTHER),
        ("Rarity <= Unique", OTHER),
        ("Rarity < Unique", OTHER),
        ("Rarity Rare Unique", OTHER),
        ("Rarity != Normal", OTHER),
        ("Rarity ! Normal Magic Rare", UNIQUE),
        ('Class "Currency"', CURRENCY),
        ('Class "Stackable Currency" "Delve Stackable Socketable Currency"', CURRENCY),
        ('Class "Stackable Currency" "Map Fragments"', CURRENCY),
        ('Class "Maps"', MAP),
        ('Class == "Maps"', MAP),
        ('Class "Maps" "Map Fragments"', CURRENCY),
        ('Class == "Vault Keys"', CURRENCY),
        ('Class "Stackable Currency" "Rings"', OTHER),
        ('Class != "Stackable Currency"', OTHER),
        ('BaseType "Chaos Orb"', CURRENCY),
        ('BaseType "Chaos Orb" "Iron Ring"', OTHER),
        ('BaseType != "Chaos Orb"', OTHER),
        ("ItemLevel >= 80", OTHER),
        ("", OTHER),
    ],
)
def test_conditions_say_what_a_rule_is_for(condition: str, kind: str) -> None:
    known = 'Hide\n Class "Currency"\n BaseType "Chaos Orb"\n'
    rules = parse(f"{known}Show\n {condition}\n SetFontSize 40").rules
    assert [rule.kind for rule in rules] == [kind]


def test_a_rule_without_colours_of_its_own() -> None:
    [unique, orb] = parse(
        "Show\n Rarity Unique\n SetBackgroundColor 1 2 3\n"
        "Minimal\n Class Currency\n SetTextColor 9 9 9\n"
    ).rules
    # The letters of a unique item have the usual colour then.
    assert unique.look == (BROWN, (0, 0, 0))
    # And here the world shines through the ground.
    assert orb.ink == (9, 9, 9) and orb.look is None


@pytest.mark.parametrize("text", ["", "nothing", "Show", "\n\nHide\n", "Show\n Rarity"])
def test_nonsense_is_no_error(text: str) -> None:
    assert all(rule.look is None for rule in parse(text).rules)


def test_the_filter_in_use_is_found(folder: Path) -> None:
    assert chosen([folder / "nowhere", folder]) == folder / "mine.filter"
    # One that somebody else keeps up to date has no ending.
    online = folder / "OnlineFilters"
    online.mkdir()
    (online / "AbCdEf").write_text(FILTER, "utf-8")
    settings = folder / "production_Config.ini"
    settings.write_text(SETTINGS.format(name="AbCdEf"), "utf-8")
    assert chosen([folder]) == online / "AbCdEf"
    # The name says where the file is only within these folders.
    (folder.parent / "secret").write_text("Show", "utf-8")
    for name in ("../secret", "..\\secret", "/etc/passwd", "gone", "", ".."):
        settings.write_text(f"[UI]\nitem_filter={name}\n", "utf-8")
        assert chosen([folder]) is None, name
    settings.unlink()
    assert chosen([folder]) is None


def test_only_what_was_loaded_last_is_known(folder: Path) -> None:
    settings = "[UI]\r\nitem_filter_loaded_successfully=mine\r\nother=1\r\n"
    (folder / "production_Config.ini").write_bytes(settings.encode())
    assert chosen([folder]) == folder / "mine.filter"


def test_a_changed_filter_is_read_again(folder: Path) -> None:
    reader = Reader([folder])
    first = reader.now()
    assert first.rules and reader.now() is first
    file = folder / "mine.filter"
    file.write_text("Show\n Rarity Unique\n SetBackgroundColor 1 2 3", "utf-8")
    os.utime(file, (1, 1))
    assert [rule.ground for rule in reader.now().rules] == [(1, 2, 3)]
    file.unlink()
    assert reader.now() is NONE and reader.now() is NONE
    file.write_text(FILTER, "utf-8")
    assert reader.now() == first


def test_places_of_the_settings(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    found = filters.places()
    assert tmp_path / "Documents/My Games/Path of Exile" in found
    assert all(tmp_path in place.parents for place in found)
    # None of them is there.
    assert Reader().now() is NONE


def test_colours_of_letters_on_black() -> None:
    assert parse("Show\n Class Currency\n SetBackgroundColor 0 0 0 200").rules[
        0
    ].look == ((170, 158, 130), BLACK)
