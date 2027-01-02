"""The small map in the corner, put together to a chart."""

from __future__ import annotations

import itertools
import math

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from companion import chart  # noqa: E402
from companion.chart import (  # noqa: E402
    CELL,
    ESSENCE,
    FATE,
    EXIT,
    HELD,
    MIDDLE,
    PORTAL,
    SHRINE,
    SURE,
    UNIT,
    WAYPOINT,
    Chart,
    Marks,
)
from tests.wilds import (
    BORDER,
    HIDEOUT,
    RIM,
    WALL,
    Land,
    Wilds,
    _bowl,
    _crystals,
    _pot,
    _paint,
)  # noqa: E402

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


@pytest.mark.parametrize("fog", [False, True])
def test_walls_and_the_edge_of_what_was_seen_are_told_apart(
    game: Wilds, fog: bool
) -> None:
    """The edge has light borders. High above a sea of fog the ground of the map is blue, and there they are easier to
    see than the edge itself."""
    if fog:
        game.ground, game.scenery = (49.0, 61.0, 77.0), 0 * game.scenery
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


def painted(*lines) -> Marks:
    """What is read of a small map that shows only these lines, each from here to there, so thick and in this colour."""
    picture = np.full((chart.SIDE, chart.SIDE, 3), (8.0, 12.0, 14.0))
    for one, two, thick, colour in lines:
        mask = cv2.line(np.zeros(picture.shape[:2], np.uint8), one, two, 1, thick)
        _paint(picture, mask, colour, 1)
    return chart.read(picture.astype(np.uint8))


@pytest.mark.parametrize("door", [True, False])
def test_the_mark_of_a_door_hides_no_line(door: bool) -> None:
    """The line is pink there, and right beside it there is a way. Without such a mark something pink is only sand."""
    amber, pink = (133, 88, 20), (147, 115, 118)
    mark = [((128, 95), (128, 107), 9, amber)] if door else []
    line = ((120, 40), (120, 90), 3, WALL), ((120, 112), (120, 160), 3, WALL)
    marks = painted(*mark, *line, ((120, 92), (120, 110), 3, pink))
    rows = marks.walls[45:155, 117:124].any(1)
    assert rows.all() == door
    assert not marks.walls[45:155, 126:140].any()
    assert not marks.hidden[45:155, 110:140].any()


def test_the_side_of_a_door_is_no_line() -> None:
    """Between its amber and the grey of the ground there is something as pink as a line on a mark. But a line is lighter
    than what is beside it. This would shut the door."""
    picture = np.full((chart.SIDE, chart.SIDE, 3), (8, 12, 14), np.uint8)
    ground = [(59, 56, 45), (63, 59, 47), (76, 70, 61), (83, 78, 75)]
    side = [(105, 85, 61), (141, 94, 31)]
    for x, colour in enumerate(ground + side + 9 * [(142, 98, 17)], 120):
        picture[95:112, x] = colour
    assert not chart.read(picture).walls.any()


@pytest.mark.parametrize("bridge", [True, False])
def test_a_line_in_short_pieces_is_the_side_of_a_bridge(bridge: bool) -> None:
    """It is lilac and pink there by turns. A door has such pieces around it too, but there one gets through."""
    ground, pink = (157, 126, 16) if bridge else (133, 88, 20), (147, 115, 118)
    pieces = [
        ((x, 106 + n % 2), (x + 4, 106 + n % 2), 2, WALL if n % 2 else pink)
        for n, x in enumerate(range(100, 160, 7))
    ]
    marks = painted(((98, 100), (164, 100), 9, ground), *pieces)
    seen = marks.walls[103:111, 102:158].any(0)
    assert seen.mean() > 0.6 if bridge else not seen.any()


def test_the_way_out_over_a_bridge_is_seen() -> None:
    """There is no other way out of a room, and the thick line lies over it. On the yellow of a bridge that is grey, and
    what lies between the two is as pink as a wall that goes over a mark. These are the colours of the game.
    """
    x, y = map(round, MIDDLE)
    left, top, low, end = x - 30, y - 40, y + 25, y + 80
    yellow, grey, faded = (141, 104, 18), (118, 124, 126), (73, 57, 32)
    colours = [yellow] * (end - low - 3) + [(138, 116, 93), (124, 122, 112)]
    colours += [grey] * 3 + [(105, 90, 67), faded, (39, 32, 16)]
    rows = enumerate(colours, low)
    ground = [((x - 4, row), (x + 4, row), 1, colour) for row, colour in rows]
    turns = [(x - 7, end + 8), (x - 7, low), (left, low), (left, top)]
    turns += [(2 * x - across, down) for across, down in reversed(turns)]
    walls = [(one, two, 2, WALL) for one, two in itertools.pairwise(turns)]
    ends = [((at, end), (at, end + 2), 2, (4, 102, 129)) for at in (x - 6, x + 6)]
    known, marks = Chart(), painted(*ground, *walls, *ends)
    assert marks.rim[end - 2 : end + 4, x - 3 : x + 4].any(0).all()
    assert not marks.walls[low + 5 : end + 4, x - 4 : x + 5].any()
    for _ in range(3):
        known.take_in(marks)
    (goal,) = known.ways().goals()
    assert math.dist(goal.at, (known.at[0], known.at[1] + end - y)) < 8


def test_the_stones_beside_a_door_are_no_edge() -> None:
    """They are as grey as the thick line is on a mark. But no line goes on from there."""
    amber, stones = (133, 88, 20), (112, 114, 112)
    line = ((120, 40), (120, 160), 3, WALL)
    marks = painted(
        ((128, 95), (128, 107), 9, amber), ((138, 80), (138, 120), 5, stones), line
    )
    assert not marks.rim.any()
    assert marks.walls[45:155, 117:124].any(1).all()


@pytest.mark.parametrize(
    "turns, rock",
    [
        ([(100, 45), (105, 49), (90, 56), (104, 63)], False),
        ([(100, 45), (95, 67), (105, 89), (98, 92), (114, 104)], False),
        ([(100, 45), (90, 69), (104, 74), (89, 79)], True),
    ],
)
def test_a_wall_that_turns_sharply_is_one_line(turns: list, rock: bool) -> None:
    """There it bends as much along the line as across it, but has more colour than anything else."""
    rocks = [((111, 62), (113, 88), 7, (118, 112, 92))] if rock else []
    walls = painted(
        *rocks, *((one, two, 3, WALL) for one, two in itertools.pairwise(turns))
    ).walls
    assert cv2.connectedComponents(walls)[0] == 2
    near = cv2.dilate(walls, np.ones((3, 3), np.uint8))
    assert all(near[y, x] for x, y in turns)


@pytest.mark.parametrize("missing", [0, 16])
def test_the_edge_of_what_was_seen_ends_at_the_walls(missing: int) -> None:
    """Close to its light borders no wall can be told from them, and rocks can hide a little more of it. But nobody gets
    through there."""
    left, right, top, bottom = 90, 250, 50, 130
    edge = (left + 2, bottom), (right - 2, bottom)
    marks = painted(
        (*edge, 7, BORDER),
        (*edge, 3, RIM),
        ((left, bottom), (left, top), 3, WALL),
        ((left, top), (right, top), 3, WALL),
        ((right, top), (right, bottom - missing), 3, WALL),
    )
    free = ((marks.walls | marks.rim) == 0).astype(np.uint8)
    _, labels = cv2.connectedComponents(free, connectivity=4)
    assert labels[90, 170] != labels[170, 170]


def test_the_map_is_there_or_not(game: Wilds) -> None:
    def shown() -> bool:
        return chart.shown(chart.square(game.corner(0, 0.27)[0]))

    game.loaded = 0.0
    assert shown()
    game.has_map = False
    assert not shown()


def test_the_character_is_seen_on_a_bridge_and_behind_a_name(game: Wilds) -> None:
    game.loaded, game.land.seen[:] = 0.0, 1
    x, y = map(round, MIDDLE)
    on_bridge = chart.square(game.corner(0, 0.27)[0]).copy()
    ground = on_bridge[y - 12 : y + 13, x - 12 : x + 13]
    ground[ground.max(axis=2) < 140] = 157, 120, 16
    assert chart.shown(on_bridge)
    behind = chart.square(game.corner(0, 0.27)[0]).copy()
    marks = chart.read(behind)
    behind[y - 9 : y + 3, x - 30 : x + 30] = 190
    assert chart.shown(behind, marks) and not chart.shown(behind)
    # The large map has lines too, but there is nothing in its middle.
    behind[y : y + 9, x - 30 : x + 30] = 190
    assert not chart.shown(behind, marks)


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
    assert [len(places) for places in marks.signs.values()] == [1, 1, 1, 0, 0, 0, 0]


@pytest.mark.parametrize("ground", [(8.0, 12.0, 30.0), (60.0, 50.0, 40.0)])
@pytest.mark.parametrize(
    "kind, draw", [(ESSENCE, _crystals), (SHRINE, _bowl), (FATE, _pot)]
)
def test_signs_that_are_known_by_their_shape(
    game: Wilds, kind: str, draw, ground
) -> None:
    game.ground = ground
    picture = chart.square(game.corner(0, 0.27)[0]).copy()
    draw(picture, 160, 230)
    draw(picture, round(MIDDLE[0]) - chart.HELD, 200)
    marks = chart.read(picture)
    assert near(marks.signs[kind][0], (160, 230)) < 2
    # That one is farther away.
    assert near(marks.far[kind][0], (MIDDLE[0] - chart.HELD, 200)) < 2
    assert len(marks.signs[kind]) == len(marks.far[kind]) == 1
    for other in {ESSENCE, SHRINE, FATE} - {kind}:
        assert not marks.signs[other] and not marks.far[other]


@pytest.mark.parametrize(
    "kind, draw", [(ESSENCE, _crystals), (SHRINE, _bowl), (FATE, _pot)]
)
def test_signs_are_known_when_the_map_is_zoomed_in(
    game: Wilds, kind: str, draw
) -> None:
    # Zoomed in a notch, every sign is about a fifth larger and fits none of the shapes at its own size.
    picture = chart.square(game.corner(0, 0.27)[0]).copy()
    patch = np.zeros((80, 80, 3), np.uint8)
    patch[:] = picture[230, 160]
    draw(patch, 40, 40)
    large = cv2.resize(patch, None, fx=1.2, fy=1.2, interpolation=cv2.INTER_LINEAR)
    picture[230 - 48 : 230 + 48, 160 - 48 : 160 + 48] = large
    marks = chart.read(picture)
    assert len(marks.signs[kind]) == 1
    assert near(marks.signs[kind][0], (160, 230)) < 3
    for other in {ESSENCE, SHRINE, FATE} - {kind}:
        assert not marks.signs[other] and not marks.far[other]


def test_letters_that_shine_through_are_no_signs(game: Wilds) -> None:
    game.loaded = 0.0
    picture = chart.square(game.corner(0, 0.27)[0]).copy()
    cv2.rectangle(picture, (60, 240), (340, 285), (20, 40, 90), -1)
    for words, y in (("WAYPOINT", 260), ("PORTAL TO TOWN", 282)):
        cv2.putText(picture, words, (70, y), 3, 0.8, (225, 225, 245), 2, cv2.LINE_AA)
    marks = chart.read(picture)
    assert not marks.signs[WAYPOINT] and not marks.signs[PORTAL]


def test_a_waypoint_is_no_portal_though_its_ring_is_a_little_blue(game: Wilds) -> None:
    """And a portal is one although the character stands in it, so that its sign covers that of the portal."""
    game.place = game.land.spots["W"][0] - 40, game.land.spots["W"][1] - 30
    game.portal = game.place
    marks = look(game)
    assert len(marks.signs[WAYPOINT]) == 1
    (portal,) = marks.signs[PORTAL]
    assert near(portal, MIDDLE) < 3


def test_what_is_farther_away_has_its_sign_at_the_edge(game: Wilds) -> None:
    """Each of its coordinates is the right one, or else as far out as signs can be."""
    # The character has been close to everything before.
    game.land.noticed.update(game.spots().values())
    game.place = game.land.spots["W"]
    lead(game, 60, 0)
    marks = look(game)
    assert not marks.signs[EXIT] and len(marks.far[EXIT]) == 2
    for name in ("LIONEYE'S WATCH", "THE MUD FLATS"):
        way = (a - b for a, b in zip(game.spots()[name], game.place, strict=True))
        held = [max(-HELD, min(HELD, step)) for step in way]
        spot = tuple(a + b for a, b in zip(MIDDLE, held, strict=True))
        assert min(near(spot, place) for place in marks.far[EXIT]) < 3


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
    assert follow(game, known, [(20, 0)] * 100) < 25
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


def drawn(rim=(), walls=(), thick: int = 3) -> Marks:
    """A look that shows only these lines."""
    empty = [np.zeros((chart.SIDE, chart.SIDE), np.uint8) for _ in range(3)]
    for mask, lines in zip(empty, (walls, rim)):
        for one, two in lines:
            cv2.line(mask, one, two, 1, thick)
    signs, far = ({EXIT: [], WAYPOINT: [], PORTAL: []} for _ in range(2))
    return Marks(*empty, np.zeros_like(empty[0], bool), signs, far)


def test_a_wall_that_was_seen_many_times_stays_for_a_few_looks_that_are_off() -> None:
    known, wall = Chart(), ((250, 100), (250, 280))
    at = known.corner[0] - known.origin[0] + 250, known.corner[1] - known.origin[1]
    for _ in range(8):
        known._draw(drawn(walls=[wall]))
    for _ in range(4):
        known._draw(drawn(walls=[((258, 100), (258, 280))]))
    assert known.walls[at[1] + 150, at[0]] > SURE
    # But not for good.
    for _ in range(40):
        known._draw(drawn())
    assert known.walls[at[1] + 150, at[0]] < SURE
    # What was there only for a moment is forgotten sooner.
    known = Chart()
    known._draw(drawn(walls=[wall]))
    known._draw(drawn())
    assert known.walls[at[1] + 150, at[0]] < SURE


def test_a_wall_stays_where_the_edge_of_what_was_seen_ends() -> None:
    known, wall, edge = Chart(), ((250, 100), (250, 280)), ((150, 190), (246, 190))
    at = known.corner[0] - known.origin[0] + 250, known.corner[1] - known.origin[1]
    for _ in range(8):
        known._draw(drawn(walls=[wall]))
    # Close to the edge no wall can be told.
    seen = drawn(walls=[wall], rim=[edge])
    seen.walls[cv2.dilate(seen.rim, np.ones((9, 9), np.uint8)) > 0] = 0
    assert not seen.walls[190, 250]
    for _ in range(20):
        known._draw(seen)
    assert known.walls[at[1] + 190, at[0]] > SURE


def test_the_edge_of_what_was_seen_can_come_a_little_closer() -> None:
    """It consists of straight pieces. Closer than that there is none, and something blue shines through."""
    known, (x, y) = Chart(), map(round, MIDDLE)
    left, top = (a - b for a, b in zip(known.corner, known.origin, strict=True))
    near_by, farther = (round(share * 1.2 * UNIT) for share in (0.6, 0.9))
    lines = [((x + far, y - 15), (x + far, y + 15)) for far in (near_by, farther)]
    known._draw(drawn(rim=lines))
    assert known.rim[top + y, left + x + farther] > SURE
    assert known.rim[top + y, left + x + near_by] < SURE
    assert known.walls.max() < SURE


# Wide open ground with a few rocks on it.
OPEN = "\n".join(
    [
        "E...........................",
        "..... ............. ........",
        "............................",
        "........... .......... .....",
        "... ........................",
        "................ ...........",
        "............................",
        "...... ............... .....",
        "............. ..............",
        "............................",
        "...........................X",
    ]
)


def test_the_sign_at_the_edge_tells_about_where_that_is() -> None:
    """The farther the character walks, the better."""
    game, known = wilds(OPEN), Chart()
    known.add(look(game))
    true = tuple(
        known.at[n] + game.land.signs["X"][n] - game.place[n] for n in range(2)
    )
    assert not known.hinted(EXIT)
    off = []
    while near(game.place, game.land.signs["X"]) > 1.8 * UNIT:
        came = lead(game, 9, 3)
        known.add(look(game), came)
        far = near(game.place, game.land.signs["X"])
        if far < 3.2 * UNIT and not known.seen(EXIT)[1:]:
            (hint,) = known.hinted(EXIT)
            off.append(near(hint.at, true) / UNIT)
    assert max(off) < 1 and off[-1] < 0.5
    # Then it has its sign on the small map itself.
    follow(game, known, [(4, 2)] * 6)
    assert not known.hints[EXIT]
    assert min(near(sign.at, true) for sign in known.seen(EXIT)) < 5


def test_what_is_out_of_range_is_not_forgotten() -> None:
    game, known = wilds(OPEN), Chart()
    known.add(look(game))
    while not known.hinted(EXIT):
        known.add(look(game), lead(game, 9, 3))
    follow(game, known, [(9, 3)] * 4 + [(-9, -3)] * 20)
    (hint,) = known.hinted(EXIT)
    way = (
        game.land.signs["X"][0] - game.place[0],
        game.land.signs["X"][1] - game.place[1],
    )
    guess = hint.at[0] - known.at[0], hint.at[1] - known.at[1]
    assert abs(math.atan2(way[1], way[0]) - math.atan2(guess[1], guess[0])) < 0.35
    # If it is not there where it has to be, it was something else.
    game.land.leads.pop("X")
    follow(game, known, [(9, 3)] * 30)
    assert not known.hints[EXIT]


def test_a_look_can_miss_the_sign_at_the_edge() -> None:
    known = Chart()
    known.trail.append(known.at)
    known.take_in(drawn()._replace(far={EXIT: [(MIDDLE[0] + HELD, 250)]}))
    known.take_in(drawn()._replace(far={EXIT: [(MIDDLE[0] + HELD, 250)]}))
    (hint,) = known.hinted(EXIT)
    before = hint.at
    # So far away the game shows an exit for the first time.
    assert 3 * UNIT < near(before, known.at) < 3.7 * UNIT
    known._follow(EXIT, [], drawn().hidden)
    assert known.hinted(EXIT) == [hint] and hint.at == before
    # If it does not come back, it is farther away.
    for _ in range(3):
        known._follow(EXIT, [], drawn().hidden)
    assert known.hinted(EXIT) == [hint]
    assert near(hint.at, known.at) > chart.IN_RANGE * UNIT


def test_a_name_can_hide_the_sign_at_the_edge() -> None:
    """In a town the names of people stand beside the signs, and over them."""
    known = Chart()
    known.trail.append(known.at)
    for _ in range(2):
        known.take_in(drawn()._replace(far={EXIT: [(MIDDLE[0] + HELD, 250)]}))
    (hint,) = known.hinted(EXIT)
    before, named = hint.at, drawn()
    named.hidden[245:262, 320:365] = 1
    for _ in range(60):
        known.take_in(named)
    assert known.hinted(EXIT) == [hint] and hint.at == before


def test_a_sign_that_nothing_holds_at_the_edge_is_exact() -> None:
    known, place = Chart(), (MIDDLE[0] + HELD - 6, 80.0)
    for _ in range(2):
        known.take_in(drawn()._replace(far={EXIT: [place]}))
    (sign,) = known.seen(EXIT)
    assert near(sign.at, [a + b for a, b in zip(known.corner, place)]) < 1
    # When it is held there later on, it is still the same one.
    known.corner = known.corner[0] - 40, known.corner[1]
    known.take_in(drawn()._replace(far={EXIT: [(MIDDLE[0] + HELD, 80.0)]}))
    assert known.seen(EXIT) == [sign] and not known.hints[EXIT]


def test_what_is_in_range_counts_as_known() -> None:
    known = Chart()
    known.trail.append(known.at)
    x, y = known.at
    here, step, far = known.fresh(
        [(x, y), (x + UNIT, y), (x + 11 * UNIT, y - 2 * UNIT)]
    )
    assert here < 0.01 and 0.15 < step < 0.25 and far > 0.99
    # What it has seen from there does not count again.
    known.trail += [(x + n * UNIT / 4, y) for n in range(44)]
    assert known.fresh([(x + 5 * UNIT, y)])[0] < 0.01


def test_lines_can_be_forgotten_but_no_signs(game: Wilds) -> None:
    known = explored(game)
    signs, trail = [sign.at for sign in known.seen(EXIT)], len(known.trail)
    walls = int((known.walls > SURE).sum())
    known.forget(look(game), nearby=True)
    assert 0.3 * walls < (known.walls > SURE).sum() < walls
    known.forget(look(game))
    assert (known.walls > SURE).sum() < 0.8 * walls
    assert [sign.at for sign in known.seen(EXIT)] == signs
    assert len(known.trail) == trail
    follow(game, known, [(-9, 0)] * 8)


def test_ways_are_found_after_everything_was_forgotten(game: Wilds) -> None:
    known = Chart()
    known.add(look(game))
    # The character has come from far beyond of what is known then.
    x, y = known.at
    for far in (4, 0):
        known.trail.insert(0, (x - far * UNIT, y - far * UNIT))
    known.forget(look(game))
    assert known.ways().goals()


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
    way = ways.way(goal.cell)
    rooms = [room[round(y - off[1]), round(x - off[0])] for x, y in way[:-6]]
    assert min(rooms) > 4 and np.mean(rooms) > 10
    # It is not much longer than the straight line.
    assert goal.distance < 1.5 * near(known.at, back.at)
    ahead = ways.ahead(way, known.at)
    assert 15 < near(ahead, known.at) <= 0.55 * UNIT
    assert ways.straight(known.at, ahead)


def test_the_places_where_nobody_has_been_are_goals(game: Wilds) -> None:
    known = Chart()
    known.add(look(game))
    # Farther away than that are only ways through what a sign hides.
    goals = [goal for goal in known.ways().goals() if goal.distance < 3 * UNIT]
    assert goals and not any(goal.ends for goal in goals)
    for goal in goals:
        # From where the character stands it has seen everything up to there.
        across, down = (a - b for a, b in zip(goal.at, known.at, strict=True))
        far = math.hypot(across / (1.2 * UNIT), down / (0.98 * UNIT))
        assert 0.85 < far < 1.15


def test_a_long_edge_is_looked_at_in_pieces() -> None:
    """Out in the open it goes all around the character, and its middle would be anywhere."""
    game, known = wilds(OPEN), Chart()
    lead(game, 5 * UNIT, 1.8 * UNIT)
    known.add(look(game))
    goals = known.ways().goals()
    angles = sorted(
        math.atan2(goal.at[1] - known.at[1], goal.at[0] - known.at[0]) for goal in goals
    )
    gaps = [b - a for a, b in zip(angles, [*angles[1:], angles[0] + math.tau])]
    assert max(gaps) < 1
    assert min(goal.length for goal in goals) > 1.5 * UNIT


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
    goals = [goal for goal in known.ways().goals() if not goal.ends]
    assert goals
    assert all(near(goal.at, false) < 20 and not goal.sure for goal in goals)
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
    ways = known.ways()
    straight = ways.to(back.at)
    ahead = ways.ahead(ways.way(straight.cell), known.at)
    way = ahead[0] - known.at[0], ahead[1] - known.at[1]
    known.block(way, 0.15)
    ways = known.ways()
    around = ways.to(back.at)
    assert around.distance > straight.distance
    x, y = (
        at + 0.19 * UNIT * step / math.hypot(*way) for at, step in zip(known.at, way)
    )
    assert min(near((x, y), place) for place in ways.way(around.cell)) > 0.1 * UNIT


def test_who_stands_in_front_of_an_exit_can_leave(game: Wilds) -> None:
    """The sign of the exit is so large that it covers the character, and the wall on both sides."""
    known = Chart()
    known.add(look(game))
    x, y = (a - b for a, b in zip(game.land.signs["E"], game.place, strict=True))
    follow(game, known, [(x / 8, y / 8)] * 12)
    assert near(game.land.signs["E"], game.place) < 5
    goals = known.ways().goals()
    assert goals and max(goal.length for goal in goals) > UNIT


def reaches(known: Chart, across: float, down: float) -> bool:
    """Whether the character can get to a place so far away from it."""
    return known.ways().to((known.at[0] + across, known.at[1] + down), 0.05) is not None


@pytest.mark.parametrize("wide", [4, 7])
def test_a_line_that_ends_goes_on(wide: int) -> None:
    """A piece of a wall was not seen, and behind the wall there is nothing but rock."""
    known, (x, y) = Chart(), map(round, MIDDLE)
    top, low = y - 60, y + 60
    around = (x + 25, y), (x + 25, top), (x - 60, top), (x - 60, low), (x + 25, low)
    walls = [*itertools.pairwise((*around, (x + 25, y + wide + 1)))]
    for _ in range(3):
        known.take_in(drawn(walls=walls, thick=2))
    assert reaches(known, -30, 20)
    assert not reaches(known, 60, 0)
    # But that is what is tried when there is no other way.
    beyond = known.at[0] + 60, known.at[1]
    assert wide < 7 or known.ways(narrow=True).to(beyond, 0.05)


@pytest.mark.parametrize("wide", [10, 13])
def test_where_lines_turn_round_there_is_a_passage(wide: int) -> None:
    """The walls beside a doorway do not end there, however narrow it is."""
    known, (x, y) = Chart(), map(round, MIDDLE)
    walls = []
    for side in (-1, 1):
        near, far = y + side * wide // 2, y + side * 180
        turn = (x + 20, far), (x + 20, near + side * 4), (x + 24, near), (x + 32, near)
        walls += itertools.pairwise((*turn, (x + 36, near + side * 4), (x + 36, far)))
    for _ in range(3):
        known.take_in(drawn(walls=walls))
    assert reaches(known, 70, 0)
    # The rock between the lines is no way.
    assert not reaches(known, 28, 50)


def planned(plan: str) -> tuple[Chart, dict[str, tuple[float, float]]]:
    """A chart on which each letter is a cell: # is a piece of a wall, @ is the character, and before it has been at a,
    b, c and so on. And where all the letters are."""
    known, rows = Chart(), plan.strip("\n").split("\n")
    known.take_in(drawn())
    found = {ch: (x, y) for y, row in enumerate(rows) for x, ch in enumerate(row)}
    first = [
        int(at - zero) // CELL - n
        for at, zero, n in zip(known.at, known.origin, found["@"], strict=True)
    ]
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            left, top = (first[0] + x) * CELL, (first[1] + y) * CELL
            known.walls[top : top + CELL, left : left + CELL] = 3 * (ch == "#")
    places = {
        ch: tuple(
            zero + (start + n + 0.5) * CELL
            for zero, start, n in zip(known.origin, first, cell, strict=True)
        )
        for ch, cell in found.items()
    }
    known.trail = [places[ch] for ch in "abcdefgh" if ch in places] + [known.at]
    return known, places


# The character has come through a door right beside the corner of a wall.
DOOR = """
############################
#.........#................#
#.........#................#
#.........#c.............@.#
#.a.......b###########.....#
#.........#..........#.....#
#.........#....X.....#.....#
#.........############.....#
#.........#................#
############################
"""
# It has walked along a wall, and for three steps it looked as if it had been behind that.
ALONG = """
#######################
#.....................#
#.a......b...e......@.#
########################
..........c.d..........
...........X...........
.......................
"""
# Two thin walls end opposite each other, and between them there is a way.
THIN = """
#######################
#.........###.........#
#.........###.........#
#.........###.........#
#..........#..........#
#.....................#
#X..................@.#
#..........#..........#
#.........###.........#
#.........###.........#
#.........###.........#
#######################
"""


# A cell of a wall was not seen, and the wall runs down there. So it was in the game.
SLANTED = """
###########################
#...............#.........#
#...............#.........#
#..............##.........#
#.............##..........#
#.X..........##...........#
#............#............#
#..........#............@.#
#.........##..............#
#.........#...............#
#........##...............#
#........#................#
#........#................#
###########################
"""


@pytest.mark.parametrize(
    "plan, reached",
    [
        (DOOR, "a"),
        (DOOR.replace("b", "#"), ""),
        (ALONG, "a"),
        (THIN, "X"),
        (SLANTED, ""),
    ],
)
def test_there_is_a_way_back_but_nowhere_else(plan: str, reached: str) -> None:
    """The line of a door stays for a while when the door is open already. But a wall that the character has only come
    close to stays one."""
    known, places = planned(plan)
    if "b" not in plan:
        known.trail = [known.at]
    ways = known.ways()
    for letter in "aX":
        if letter in places:
            there = ways.to(places[letter], 0.02) is not None
            assert there == (letter in reached), letter


def boxed(*sign: tuple[int, int]) -> Chart:
    """A chart of a room with a gap in one of its walls, and maybe with a sign there, between two corners."""
    known, (x, y) = Chart(), map(round, MIDDLE)
    left, right, top, bottom = x - 110, x + 110, y - 60, y + 70
    seen = drawn(
        walls=[
            ((left, top), (x - 40, top)),
            ((x - 12, top + 3), (right, top + 8)),
            ((right, top + 8), (right, bottom)),
            ((right, bottom), (left, bottom)),
            ((left, bottom), (left, top)),
        ]
    )
    for (left, top), (right, bottom) in zip(sign[::2], sign[1::2]):
        seen.hidden[y + top : y + bottom, x + left : x + right] = 1
    for _ in range(3):
        known.take_in(seen)
    return known


def gets_out(known: Chart) -> bool:
    return known.ways().to((known.at[0] - 26, known.at[1] - 90), 0.1) is not None


ON_THE_WALL = (-40, -71), (-11, -47)


def test_a_wall_goes_on_behind_what_stands_on_it() -> None:
    """Nobody ever sees that there is no gap, because such a sign or name does not go away."""
    assert gets_out(boxed())
    assert not gets_out(boxed(*ON_THE_WALL))


def test_a_wall_can_come_along_beside_a_sign_and_go_on_behind_it() -> None:
    known, (x, y) = Chart(), map(round, MIDDLE)
    seen = drawn(
        walls=[
            ((x - 90, y + 60), (x - 40, y + 20)),
            ((x - 40, y + 20), (x - 34, y - 45)),
            ((x - 34, y - 45), (x - 60, y - 90)),
            ((x + 14, y - 8), (x + 100, y - 30)),
            ((x + 100, y - 30), (x + 100, y + 60)),
            ((x + 100, y + 60), (x - 90, y + 60)),
        ]
    )
    seen.hidden[y - 40 : y + 22, x - 33 : x + 13] = 1
    for _ in range(3):
        known.take_in(seen)
    known.corner = known.corner[0] + 40, known.corner[1] + 30
    known.trail.append(known.at)
    assert not known.ways().to((known.at[0] - 40, known.at[1] - 100), 0.1)


@pytest.mark.parametrize("hides", [False, True])
def test_a_wall_can_go_along_a_sign_and_end_at_its_corner(hides: bool) -> None:
    known, (x, y) = Chart(), map(round, MIDDLE)
    seen = drawn(
        walls=[
            ((x - 100, y - 60), (x + 4, y - 60)),
            ((x + 17, y - 46), (x + 100, y - 30)),
            ((x + 100, y - 30), (x + 100, y + 60)),
            ((x + 100, y + 60), (x - 100, y + 60)),
            ((x - 100, y + 60), (x - 100, y - 60)),
        ]
    )
    if hides:
        seen.hidden[y - 57 : y - 38, x - 26 : x + 16] = 1
    for _ in range(3):
        known.take_in(seen)
    outside = known.at[0] + 20, known.at[1] - 85
    assert (known.ways().to(outside, 0.1) is None) == hides


def test_where_nothing_was_ever_drawn_is_no_ground() -> None:
    """Somebody can have been far away before, but then there are lines."""
    known = boxed()
    outside = known.at[0] - 26, known.at[1] - 90
    assert known.ways().to(outside, 0.1)
    assert not known.ways().to((known.at[0] - 120, known.at[1] - 150), 0.1)


@pytest.mark.parametrize("highest", [-58, -66, -90])
def test_who_walks_along_a_wall_does_not_open_it(highest: int) -> None:
    """Even if the wall is not as straight as it seems there. But where somebody has come through there is a gap."""
    known = boxed(*ON_THE_WALL)
    here = known.at
    places = (0, -30), (-14, -58), (-20, highest), (-30, highest), (-36, -58), (0, 0)
    known.trail += [(here[0] + x, here[1] + y) for x, y in places]
    assert gets_out(known) == (highest == -90)


def test_a_passage_is_open_though_a_sign_touches_both_of_its_walls() -> None:
    known, (x, y) = Chart(), map(round, MIDDLE)
    seen = drawn(walls=[((x + n, y - 90), (x + n, y + 90)) for n in (-12, 14)])
    seen.hidden[y - 51 : y - 30, x - 10 : x + 13] = 1
    for _ in range(3):
        known.take_in(seen)
    above = known.at[0], known.at[1] - 70
    # Around the outside it would be twice as far.
    assert known.ways().to(above, 0.1).distance < 3 * UNIT


def test_a_place_can_be_shunned() -> None:
    known, (x, y) = Chart(), map(round, MIDDLE)
    walls = [((x + n, y - 90), (x + n, y + 90)) for n in (-12, 14)]
    for _ in range(3):
        known.take_in(drawn(walls=walls))
    door, beyond = ((known.at[0], known.at[1] - far) for far in (12, 60))
    assert known.ways().to(beyond, 0.1).distance < 1.5 * UNIT
    # Even if the character stands in front of it already.
    known.shun(door, 0.2)
    ways = known.ways()
    there = ways.to(beyond, 0.1)
    assert there is None or there.distance > 2 * UNIT
    assert ways.to((known.at[0], known.at[1] + 60), 0.1).distance < 1.5 * UNIT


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
