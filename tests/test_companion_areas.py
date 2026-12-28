"""The table of the campaign's areas: which are beside each other, and which one somebody speaks of."""

from __future__ import annotations

import pytest
from companion import areas
from companion.journal import CAMPAIGN, TOWN


def names(found: list[areas.Area]) -> list[str]:
    return [area.name for area in found]


def test_every_exit_leads_somewhere_and_back() -> None:
    for area in areas.known().values():
        assert area.near and CAMPAIGN.match(area.id)
        assert area.town == bool(TOWN.match(area.id))
        for one in areas.beside(area.id):
            assert area in areas.beside(one.id)


def test_nobody_is_shut_in() -> None:
    for area in areas.known():
        assert area == areas.FIRST or areas.route(areas.FIRST, area)
        assert area == areas.FIRST or areas.route(area, areas.FIRST)
        assert areas.onward(area) or len(areas.beside(area)) <= 2


@pytest.mark.parametrize(
    "area, ahead",
    [
        ("1_1_town", ["The Coast"]),
        # The Tidal Island is a dead end.
        ("1_1_2", ["The Mud Flats"]),
        ("1_1_2a", []),
        ("1_1_3", ["The Submerged Passage"]),
        ("1_1_11_2", ["The Southern Forest"]),
    ],
)
def test_the_story_goes_on(area: str, ahead: list[str]) -> None:
    assert names(areas.onward(area)) == ahead


def test_a_route_has_every_area_on_the_way() -> None:
    assert names(areas.route("1_1_2", "1_1_5")) == [
        "The Mud Flats",
        "The Submerged Passage",
        "The Ledge",
    ]
    assert areas.route("1_1_2", "1_1_2") == []
    assert areas.route("MapWorldsStrand", "1_1_2") == []


def test_the_next_place_to_travel_from() -> None:
    # Here the character can travel already.
    assert areas.refuge("1_1_2") == [] == areas.refuge("1_1_town")
    assert len(areas.refuge("1_1_3")) == 1
    assert names(areas.refuge("1_1_7_2"))[-1] in ("The Lower Prison", "Prisoner's Gate")
    assert areas.refuge("MapWorldsStrand") == []


@pytest.mark.parametrize(
    "plate, area, read",
    [
        ("THE MUD FLATS", "1_1_2", "1_1_3"),
        ("THE MUD FIATS", "1_1_2", "1_1_3"),
        ("THEMUDFLATS", "1_1_2", "1_1_3"),
        ("LIONEYE'S WATCH", "1_1_2", "1_1_town"),
        # The same names come again in the second half of the campaign.
        ("THE COAST", "1_1_3", "1_1_2"),
        ("THE COAST", "2_6_town", "2_6_2"),
        ("STASH", "1_1_2", None),
        ("CHAOS ORB", "1_1_2", None),
        ("...", "1_1_2", None),
    ],
)
def test_a_plate_is_known(plate: str, area: str, read: str | None) -> None:
    found = areas.read(plate, area)
    assert (found and found.id) == read


@pytest.mark.parametrize(
    "words, area, meant",
    [
        ("The Ledge", "1_1_2", "1_1_5"),
        ("ledge", "1_1_2", "1_1_5"),
        ("mudflats", "1_1_2", "1_1_3"),
        ("the coast", "1_1_3", "1_1_2"),
        ("the coast", "2_6_4", "2_6_2"),
        ("prisoners gate", "1_1_6", "1_1_8"),
        # Any level will do, but not the one where the character is.
        ("crypt", "1_2_3", "1_2_5_1"),
        ("the crypt", "1_2_5_1", "1_2_5_2"),
        ("the crypt level 2", "1_2_3", "1_2_5_2"),
        ("the moon", "1_1_2", None),
        ("coastal hideout", "1_1_2", None),
    ],
)
def test_an_area_is_meant(words: str, area: str, meant: str | None) -> None:
    found = areas.named(words, area)
    assert (found and found.id) == meant


def test_the_licence_of_the_table_is_with_it() -> None:
    text = areas.FILE.read_text(encoding="utf-8")
    assert "MIT" in text and "Copyright" in text and "poe-log-events" in text
