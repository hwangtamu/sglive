"""The small map in the corner, put together to a chart."""

from __future__ import annotations

import math

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from companion import chart  # noqa: E402
from companion.chart import (  # noqa: E402
    EXIT,
    MIDDLE,
    PORTAL,
    SURE,
    UNIT,
    WAYPOINT,
    Chart,
    Marks,
)
from tests.wilds import HIDEOUT, Land, Wilds  # noqa: E402

PLAN = """
E.......   ....
........   ....
...W...........
........   ....
........   ...X
"""
LONG = "E" + "." * 70 + "X\n" + "." * 72 + "\n" + ".." * 36


def wilds(plan: str = PLAN) -> Wilds:
    leads = {"E": ("LIONEYE'S WATCH", "1_1_town"), "X": ("THE MUD FLATS", "1_1_3")}
    return Wilds({"1_1_2": Land("The Coast", plan, **leads)}, "1_1_2", "E")


def look(game: Wilds) -> Marks:
    game.loaded = 0.0
    return chart.read(chart.square(game.corner(0, 0.27)[0]))


def lead(game: Wilds, across: float, down: float) -> tuple[float, float]:
    """Moves the character, and gives how far it has come."""
    x, y = game.place
    game.go(across, down, math.hypot(across, down))
    return game.place[0] - x, game.place[1] - y


def near(one, two) -> float:
    return math.dist(one, two)


@pytest.fixture
def game() -> Wilds:
    return wilds()


# ---- What the small map shows


def test_walls_and_the_edge_of_what_was_seen_are_told_apart(game: Wilds) -> None:
    lead(game, 60, 40)
    marks, land = look(game), game.land
    left, top = (round(at - x) for at, x in zip(game.place, MIDDLE, strict=True))
    part = slice(top, top + chart.SIDE), slice(left, left + chart.SIDE)
    inside = np.zeros((chart.SIDE, chart.SIDE), bool)
    inside[chart.TOP : chart.BOTTOM, chart.LEFT : chart.RIGHT] = True
    seen = land.seen[part] > 0
    edge = cv2.morphologyEx(land.seen[part], cv2.MORPH_GRADIENT, np.ones((3, 3)))
    walls = (land.line[part] > 0) & seen & inside
    rim = (edge > 0) & (cv2.erode(land.ground[part], np.ones((9, 9))) > 0) & inside
    hidden = marks.hidden > 0
    for found, true in ((marks.walls, walls), (marks.rim, rim)):
        away = cv2.distanceTransform(1 - true.astype(np.uint8), cv2.DIST_L2, 5)
        assert (away[found > 0] <= 4).mean() > 0.97
        away = cv2.distanceTransform(1 - found, cv2.DIST_L2, 5)
        assert (away[true & ~hidden] <= 4).mean() > 0.9


def test_the_map_is_there_or_not(game: Wilds) -> None:
    def shown() -> bool:
        return chart.shown(chart.square(game.corner(0, 0.27)[0]))

    game.loaded = 0.0
    assert shown()
    game.has_map = False
    assert not shown()


def test_signs_are_known_by_their_colours(game: Wilds) -> None:
    game.place = game.land.spots["W"][0] - 30, game.land.spots["W"][1] - 25
    game.portal = game.place[0] + 10, game.place[1] - 45
    lead(game, 1, 0)
    marks = look(game)

    def truth(name: str) -> tuple[float, float]:
        spot = game.spots()[name]
        return tuple(a - b + c for a, b, c in zip(spot, game.place, MIDDLE))

    assert near(marks.signs[WAYPOINT][0], truth("WAYPOINT")) < 3
    assert near(marks.signs[PORTAL][0], truth(HIDEOUT)) < 3
    assert near(marks.signs[EXIT][0], truth("LIONEYE'S WATCH")) < 3
    assert [len(places) for places in marks.signs.values()] == [1, 1, 1]


def test_letters_that_shine_through_are_no_signs(game: Wilds) -> None:
    game.loaded = 0.0
    picture = chart.square(game.corner(0, 0.27)[0]).copy()
    cv2.rectangle(picture, (60, 240), (340, 285), (20, 40, 90), -1)
    for words, y in (("WAYPOINT", 260), ("PORTAL TO TOWN", 282)):
        cv2.putText(picture, words, (70, y), 3, 0.8, (225, 225, 245), 2, cv2.LINE_AA)
    marks = chart.read(picture)
    assert not marks.signs[WAYPOINT] and not marks.signs[PORTAL]


def test_what_is_farther_away_has_its_sign_at_the_edge(game: Wilds) -> None:
    game.land.seen[:] = 1
    game.place = game.land.spots["W"]
    lead(game, 60, 0)
    marks = look(game)
    assert not marks.signs[EXIT] and len(marks.far[EXIT]) == 2
    truth = [game.spots()[name] for name in ("LIONEYE'S WATCH", "THE MUD FLATS")]
    for spot in truth:
        way = math.atan2(spot[1] - game.place[1], spot[0] - game.place[0])
        signs = [math.atan2(y - MIDDLE[1], x - MIDDLE[0]) for x, y in marks.far[EXIT]]
        assert min(abs(way - angle) for angle in signs) < 0.1


# ---- Putting it together


def follow(game: Wilds, known: Chart, steps, wrong=(0.0, 0.0)) -> float:
    """Walks, and gives the largest error of the place on the chart. `wrong` is by how much the expected way is off."""
    off = known.at[0] - game.place[0], known.at[1] - game.place[1]
    worst = 0.0
    for across, down in steps:
        came = lead(game, across, down)
        assert known.add(look(game), (came[0] + wrong[0], came[1] + wrong[1]))
        true = game.place[0] + off[0], game.place[1] + off[1]
        worst = max(worst, near(known.at, true))
    return worst


@pytest.mark.parametrize("wrong", [(0.0, 0.0), (6.0, -4.0), (-15.0, 10.0)])
def test_the_chart_knows_where_the_character_is(game: Wilds, wrong) -> None:
    known = Chart()
    known.add(look(game))
    steps = [(9, 4)] * 12 + [(9, 0)] * 14 + [(8, 6)] * 10 + [(-9, 0)] * 6
    assert follow(game, known, steps, wrong) < 3
    assert known.fit > 0.5 and not known.misfits


def test_nothing_can_be_told_along_a_corridor_but_what_was_expected() -> None:
    """Between two straight walls every place looks the same. The speed of the character tells how far it has come."""
    game, known = wilds(LONG), Chart()
    lead(game, 20, 20)
    known.add(look(game))
    # This is also farther than the chart was made for at first.
    assert follow(game, known, [(20, 0)] * 100) < 20
    assert len(known.walls) > chart.FIRST_SIZE and len(known.trail) == 101


def test_walls_are_not_forgotten_on_light_ground(game: Wilds) -> None:
    """Snow can shine through so brightly that most of a line cannot be told from it."""
    known = explored(game)
    before = int((known.walls > SURE).sum())
    for _ in range(12):
        came = lead(game, -6, -1)
        picture = chart.square(game.corner(0, 0.27)[0])
        light = np.clip(95 + picture * 0.12, 0, 255).astype(np.uint8)
        marks = chart.read(light)
        assert marks.walls.sum() < 0.3 * before
        assert known.add(marks, came)
    assert (known.walls > SURE).sum() > 0.85 * before


def test_a_look_from_somewhere_else_does_not_fit(game: Wilds) -> None:
    known, other = Chart(), wilds("E..\n ...\n  ...\n   ...\n    ..X")
    known.add(look(game))
    follow(game, known, [(9, 5)] * 12)
    lead(other, 70, 70)
    before, foreign = known.at, look(other)
    assert not known.still(foreign) and known.still(look(game))
    fits = [known.add(foreign) for _ in range(3)]
    assert not all(fits) or known.at != before


def test_a_sign_is_noted_once(game: Wilds) -> None:
    known = Chart()
    known.add(look(game))
    follow(game, known, [(9, 5)] * 12 + [(-9, -5)] * 12)
    assert len(known.seen(EXIT)) == 1 and len(known.seen(WAYPOINT)) == 1
    assert not known.seen(PORTAL)


# ---- Ways


def explored(game: Wilds) -> Chart:
    """The chart after the character has walked to the right side."""
    known = Chart()
    known.add(look(game))
    follow(game, known, [(9, 5)] * 14 + [(9, 0)] * 24)
    return known


def test_a_way_stays_away_from_the_walls(game: Wilds) -> None:
    known = explored(game)
    off = known.at[0] - game.place[0], known.at[1] - game.place[1]
    ways, exits = known.ways(), known.seen(EXIT)
    back = min(exits, key=lambda sign: near(sign.at, known.trail[0]))
    goal = ways.to(back.at)
    room = cv2.distanceTransform(game.land.ground, cv2.DIST_L2, 5)
    rooms = [room[round(y - off[1]), round(x - off[0])] for x, y in goal.way[:-6]]
    assert min(rooms) > 4 and np.mean(rooms) > 10
    # It is not much longer than the straight line.
    assert goal.distance < 1.5 * near(known.at, back.at)
    ahead = ways.ahead(goal.way, known.at)
    assert 15 < near(ahead, known.at) <= 0.55 * UNIT
    assert ways.straight(known.at, ahead)


def test_the_places_where_nobody_has_been_are_goals(game: Wilds) -> None:
    known = Chart()
    known.add(look(game))
    goals = known.ways().goals()
    assert goals and not any(goal.ends for goal in goals)
    for goal in goals:
        # From where the character stands it has seen everything up to there.
        across, down = (a - b for a, b in zip(goal.at, known.at, strict=True))
        far = math.hypot(across / (1.2 * UNIT), down / (0.98 * UNIT))
        assert 0.85 < far < 1.15


def test_what_was_seen_only_once_is_doubted() -> None:
    """Pictures on the ground can look like the edge of what was seen for a moment."""
    game, known = wilds(LONG), Chart()
    game.land.seen[:] = 1
    lead(game, 400, 30)
    known.add(look(game))
    came = lead(game, 3, 0)
    marks, (x, y) = look(game), map(round, MIDDLE)
    cv2.line(marks.rim, (x + 140, y - 12), (x + 140, y + 12), 1, 5)
    known.add(marks, came)
    false = known.at[0] + 140, known.at[1]
    (goal,) = (goal for goal in known.ways().goals() if not goal.ends)
    assert near(goal.at, false) < 10 and not goal.sure
    # The next look tells that there is nothing.
    follow(game, known, [came] * 3)
    assert all(goal.ends for goal in known.ways().goals())


def test_the_map_of_a_known_area_goes_on_where_it_ends() -> None:
    game, known = wilds(LONG), Chart()
    game.land.seen[:] = 1
    lead(game, 400, 30)
    known.add(look(game))
    goals = known.ways().goals()
    assert goals and all(goal.ends for goal in goals)
    # There is one on each side at least.
    sides = [goal.at[0] - known.at[0] for goal in goals]
    assert min(sides) < -2 * UNIT and max(sides) > 2 * UNIT


def test_what_stands_in_the_way_is_gone_around(game: Wilds) -> None:
    known = explored(game)
    back = min(known.seen(EXIT), key=lambda sign: near(sign.at, known.trail[0]))
    straight = known.ways().to(back.at)
    ahead = known.ways().ahead(straight.way, known.at)
    way = ahead[0] - known.at[0], ahead[1] - known.at[1]
    known.block(way, 0.15)
    around = known.ways().to(back.at)
    assert around.distance > straight.distance
    x, y = (
        at + 0.19 * UNIT * step / math.hypot(*way) for at, step in zip(known.at, way)
    )
    assert min(near((x, y), place) for place in around.way) > 0.1 * UNIT


def test_who_stands_in_front_of_an_exit_can_leave(game: Wilds) -> None:
    """The sign of the exit is so large that it covers the character, and the wall on both sides."""
    known = Chart()
    known.add(look(game))
    x, y = (a - b for a, b in zip(game.land.signs["E"], game.place, strict=True))
    follow(game, known, [(x / 8, y / 8)] * 12)
    assert near(game.land.signs["E"], game.place) < 5
    goals = known.ways().goals()
    assert goals and max(goal.length for goal in goals) > UNIT


def test_a_very_narrow_gap_can_be_a_piece_of_the_wall_that_was_not_seen() -> None:
    game = wilds("E..... ....\n...... ...X\n...... ....")
    # A passage of 9 pixels in the column of rock.
    middle = 300 + round(1.5 * 32)
    game.land.ground[middle - 4 : middle + 5, 300 + 170 : 300 + 250] = 1
    game.land.line = cv2.morphologyEx(
        game.land.ground, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)
    )
    known = Chart()
    known.add(look(game))
    follow(game, known, [(9, 1)] * 10)
    beyond = known.at[0] + 1.2 * UNIT, known.at[1]
    assert not known.ways().to(beyond, 0.1)
    assert known.ways(narrow=True).to(beyond, 0.1)


def test_the_lines_of_a_door_are_forgotten(game: Wilds) -> None:
    known = explored(game)
    rows, columns = np.nonzero(known.walls > SURE)
    at = columns[0] + known.origin[0], rows[0] + known.origin[1]
    known.clear(at)
    assert known.walls[rows[0], columns[0]] == 0


def test_the_chart_can_be_looked_at(game: Wilds) -> None:
    image = chart.picture(explored(game))
    colours = {colour for _, colour in image.getcolors(1 << 24)}
    assert (230, 230, 230) in colours and (0, 150, 255) in colours
