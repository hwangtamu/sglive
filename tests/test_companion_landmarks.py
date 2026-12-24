"""Teaching what something looks like, and finding it again in later pictures of the window."""

from __future__ import annotations

import io
import json
import random
import sys
import time
from pathlib import Path

import pytest
from companion import landmarks
from companion.pictures import Shot
from PIL import Image, ImageDraw, ImageEnhance

pytest.importorskip("cv2")

SIZE = (1200, 700)


def ground(seed: int, size: tuple[int, int] = SIZE) -> Image.Image:
    """A floor of stones of all sizes and colours. No two seeds have anything in common."""
    pick = random.Random(seed)
    image = Image.new("RGB", size, "gray")
    draw = ImageDraw.Draw(image)
    for _ in range(size[0] * size[1] // 700):
        x, y = pick.randrange(size[0]), pick.randrange(size[1])
        width, height = pick.randrange(6, 60), pick.randrange(6, 60)
        colour = tuple(pick.randrange(256) for _ in range(3))
        shape = draw.ellipse if pick.random() < 0.5 else draw.rectangle
        shape((x, y, x + width, y + height), fill=colour)
    return image


WORLD = ground(1, (2000, 1400))


def window(left: int, top: int, size: tuple[int, int] = SIZE) -> Image.Image:
    """What the camera shows when the player stands somewhere else."""
    return WORLD.crop((left, top, left + size[0], top + size[1]))


def jpeg(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.save(output, "JPEG", quality=92)
    return output.getvalue()


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(landmarks, "FOLDER", tmp_path / "landmarks")
    return tmp_path / "landmarks"


def teach(name: str, world: tuple[int, int], camera: tuple[int, int]) -> None:
    """Points at a place of the world while the camera is somewhere."""
    at = [(world[i] - camera[i]) / SIZE[i] for i in (0, 1)]
    landmarks.remember(name, jpeg(window(*camera)), (at[0], at[1]))


def places(picture: Image.Image) -> dict[str, tuple[float, float]]:
    """Where the taught things are, in pixels."""
    return {
        match.landmark.name: (
            match.at[0] * picture.width,
            match.at[1] * picture.height,
        )
        for match in landmarks.match_all(jpeg(picture))
    }


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("记住这个是仓库", "stash"),
        ("记住这是stash", "stash"),
        ("remember this as stash", "stash"),
        ("请帮我记住，这个箱子是仓库。", "stash"),
        ("记住这个是公会仓库", "guild_stash"),
        ("记住这个是地图装置", "map_device"),
        ("记住这个地图装置", "map_device"),
        ("Remember this is the map device.", "map_device"),
        ("记住这个是开图节点", "atlas_node"),
        ("记住这个按钮叫激活", "activate"),
        ("记住这个是传送门", "传送门"),
        ("记住这个是 Mesa", "Mesa"),
        # A rule, a question or a request is no name of a thing.
        ("记住今晚只刷 T16，不打 boss", None),
        ("记住这个词缀别打", None),
        ("记住了吗？", None),
        ("remember to skip reflect maps", None),
        ("I have put my mouse on the stash.", None),
        ("打开仓库", None),
    ],
)
def test_remember_commands(text: str, name: str | None) -> None:
    assert landmarks.parse_remember(text) == name


@pytest.mark.parametrize(
    "thing",
    # In the middle of the window, and so close to two of its edges that less is seen around it.
    [(1000, 700), (1385, 415)],
)
def test_the_very_point_is_found_from_elsewhere(thing: tuple[int, int]) -> None:
    teach("stash", thing, (200, 400))
    for camera in ((200, 400), (430, 250), (600, 330)):
        x, y = places(window(*camera))["stash"]
        assert x == pytest.approx(thing[0] - camera[0], abs=1.5)
        assert y == pytest.approx(thing[1] - camera[1], abs=1.5)


def changed(kind: str) -> tuple[Image.Image, tuple[float, float]]:
    """Another picture with the place (1000, 700) of the world, and where it is there."""
    picture, x, y = window(430, 250), 570.0, 450.0
    if kind == "smaller":
        return picture.resize((900, 525), Image.Resampling.LANCZOS), (427.5, 337.5)
    if kind == "Retina":
        return picture.resize((2400, 1400), Image.Resampling.LANCZOS), (1140.0, 900.0)
    if kind == "nearer":
        nearer = window(500, 400, (1040, 607))
        return nearer.resize(SIZE, Image.Resampling.LANCZOS), (576.9, 346.0)
    if kind == "darker":
        return ImageEnhance.Brightness(picture).enhance(0.5), (x, y)
    # Somebody stands before it.
    picture.paste(ground(3, (110, 160)), (540, 380))
    return picture, (x, y)


@pytest.mark.parametrize("kind", ["smaller", "Retina", "nearer", "darker", "covered"])
def test_a_thing_is_found_when_it_looks_a_little_different(kind: str) -> None:
    teach("stash", (1000, 700), (200, 400))
    picture, (x, y) = changed(kind)
    found = places(picture)["stash"]
    assert found == (pytest.approx(x, abs=2.5), pytest.approx(y, abs=2.5))


def test_nothing_is_found_where_it_is_not() -> None:
    teach("stash", (1000, 700), (200, 400))
    # Elsewhere in the same world, other worlds, the same window upside down, and nothing at all.
    others = [window(800, 0, (1200, 500)), *map(ground, range(20, 24))]
    others.append(window(200, 400).rotate(180))
    others.append(Image.new("RGB", SIZE))
    assert [places(picture) for picture in others] == [{}] * len(others)


def test_the_pointer_alone_is_no_find() -> None:
    pointer = ground(5, (36, 36))
    first, second = window(200, 400), ground(6)
    first.paste(pointer, (800, 300))
    second.paste(pointer, (500, 200))
    landmarks.remember("stash", jpeg(first), (800 / SIZE[0], 300 / SIZE[1]))
    assert places(second) == {}
    assert places(window(200, 400))["stash"] == (
        pytest.approx(800, abs=1.5),
        pytest.approx(300, abs=1.5),
    )


def turned(picture: Image.Image, at: tuple[int, int], seed: int) -> Image.Image:
    """A picture in which all that is near a place looks different, as a map device does after a moment."""
    picture = picture.copy()
    picture.paste(ground(seed, (300, 220)), (at[0] - 150, at[1] - 110))
    return picture


def test_a_thing_is_known_by_itself_in_another_place() -> None:
    """Also if it was taught where the game can draw the quests."""
    first, second = window(200, 200), ground(30)
    for picture, (x, y) in ((first, (1070, 420)), (second, (500, 300))):
        picture.paste(ground(13, (240, 170)), (x - 120, y - 85))
    landmarks.remember("map_device", jpeg(first), (1070 / 1200, 420 / 700))
    assert places(second)["map_device"] == pytest.approx((500, 300), abs=2)


def test_a_thing_that_never_looks_the_same_is_known_by_its_place() -> None:
    first = turned(window(200, 200), (600, 350), 11)
    landmarks.remember("map_device", jpeg(first), (0.5, 0.5))
    for camera in ((200, 200), (330, 120), (20, 260)):
        at = 800 - camera[0], 550 - camera[1]
        found = places(turned(window(*camera), at, 12))
        assert found["map_device"] == pytest.approx(at, abs=2)
    # A part of a window is not known by what is around it: the Atlas is moved below its windows.
    landmarks.remember("activate", jpeg(first), (0.5, 0.5))
    assert set(places(turned(window(200, 200), (600, 350), 12))) == {"map_device"}


def test_a_thing_is_known_by_its_place_while_it_glows() -> None:
    """Then most of what is seen there is brighter, and looks different."""

    def glowing(camera: tuple[int, int], at: tuple[int, int], seed: int) -> Image.Image:
        picture = ImageEnhance.Contrast(window(*camera)).enhance(0.3)
        picture.paste(ground(seed, (460, 340)), (at[0] - 230, at[1] - 170))
        return picture

    first = jpeg(glowing((200, 200), (600, 350), 11))
    landmarks.remember("map_device", first, (0.5, 0.5))
    found = places(glowing((330, 120), (470, 430), 12))
    assert found["map_device"] == pytest.approx((470, 430), abs=2)


# What the game draws over the world stays in its place: the effects, the minimap with the quests, and life and skills.
DRAWN = [(0, 0, 1200, 68), (950, 0, 250, 700), (0, 555, 1200, 145)]


def played(picture: Image.Image, drawn: list[tuple[int, int, int, int]]) -> Image.Image:
    picture = picture.copy()
    for seed, (x, y, across, down) in enumerate(drawn, 50):
        picture.paste(ground(seed, (across, down)), (x, y))
    return picture


@pytest.mark.parametrize(
    ("at", "drawn"),
    [
        ((500, 210), DRAWN[:1]),
        ((850, 300), DRAWN[1:2]),
        ((400, 470), DRAWN[2:]),
        # The inventory, and another window on the left.
        ((600, 350), [(0, 0, 400, 700), (800, 0, 400, 700)]),
    ],
)
def test_what_the_game_draws_over_a_dark_world_does_not_count(
    at: tuple[int, int], drawn: list[tuple[int, int, int, int]]
) -> None:
    def seen(camera: tuple[int, int], at: tuple[int, int], seed: int) -> Image.Image:
        dark = ImageEnhance.Contrast(window(*camera)).enhance(0.3)
        return played(turned(dark, at, seed), drawn)

    first, edge = jpeg(seen((200, 200), at, 11)), 2 / 3 if len(drawn) > 1 else 1
    landmarks.remember("map_device", first, (at[0] / 1200, at[1] / 700), edge)
    there = at[0] - 60, at[1] + 40
    found = places(seen((260, 160), there, 12))
    assert found["map_device"] == pytest.approx(there, abs=3)


def test_what_stays_in_its_place_in_every_picture_is_no_find() -> None:
    """The game can also draw something elsewhere, such as the others of a party."""
    party = [(150, 150, 130, 260)]
    landmarks.remember("map_device", jpeg(played(window(200, 200), party)), (0.35, 0.5))
    assert places(played(ground(30), party)) == {}
    assert "map_device" in places(played(window(260, 160), party))


def test_more_looks_of_a_thing_are_kept_until_it_is_taught_again(folder: Path) -> None:
    scenes = [ground(seed) for seed in range(40, 47)]
    at = 0.5, 0.45

    def known() -> list[int]:
        return [n for n, scene in enumerate(scenes) if places(scene)]

    # Without one that is taught, the first look is it.
    landmarks.remember("stash", jpeg(scenes[0]), at, again=True)
    assert [path.name for path in folder.glob("*.json")] == ["stash.json"]
    for scene in scenes[1:]:
        landmarks.remember("stash", jpeg(scene), at, again=True)
        time.sleep(0.01)
    # The first one stays, and the oldest of the others have gone.
    assert known() == [0, 3, 4, 5, 6]
    landmarks.remember("guild_stash", jpeg(scenes[1]), at)
    landmarks.remember("stash", jpeg(scenes[2]), at)
    assert known() == [1, 2] and len(list(folder.iterdir())) == 4


def test_a_place_is_in_sight_until_a_window_covers_it() -> None:
    first = turned(window(200, 200), (600, 350), 11)
    spot = landmarks.spot(jpeg(first), (0.5, 0.5))
    assert landmarks.in_sight(spot, jpeg(turned(window(330, 120), (470, 430), 12)))
    assert not landmarks.in_sight(spot, jpeg(ground(30)))
    # Nobody can tell where there is nothing to be known by.
    even = landmarks.spot(jpeg(Image.new("RGB", SIZE, "navy")), (0.5, 0.5))
    assert landmarks.in_sight(even, jpeg(ground(30)))


def test_what_was_taught_before_there_were_places_is_still_known(folder: Path) -> None:
    folder.mkdir()
    window(200, 400).crop((668, 209, 932, 391)).save(folder / "stash.png")
    old = {"name": "stash", "label": "仓库", "crop": "stash.png"}
    old["pointer"] = [800 / SIZE[0], 300 / SIZE[1]]
    (folder / "stash.json").write_text(json.dumps(old), encoding="utf-8")
    assert places(window(430, 250))["stash"] == pytest.approx((570, 450), abs=2)


def test_what_could_not_be_found_again_is_refused(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    picture = jpeg(window(200, 400))
    with pytest.raises(ValueError, match="太平了"):
        landmarks.remember("stash", jpeg(Image.new("RGB", SIZE, "navy")), (0.5, 0.5))
    with pytest.raises(ValueError, match="不在游戏窗口里"):
        landmarks.remember("stash", picture, (1.2, 0.5))
    monkeypatch.setitem(sys.modules, "cv2", None)
    with pytest.raises(ValueError, match="opencv"):
        landmarks.remember("stash", picture, (0.5, 0.5))
    assert not folder.exists() and landmarks.match_all(picture) == []


def test_each_name_has_its_own_picture_and_the_last_one_counts(folder: Path) -> None:
    teach("stash", (1000, 700), (200, 400))
    teach("guild_stash", (1150, 760), (200, 400))
    assert set(places(window(430, 250))) == {"stash", "guild_stash"}
    # A picture is only looked at again after it has changed.
    teach("stash", (900, 600), (200, 400))
    assert places(window(430, 250))["stash"] == (
        pytest.approx(470, abs=1.5),
        pytest.approx(350, abs=1.5),
    )
    assert [landmark.label for landmark in landmarks.load()] == ["公会仓库", "仓库"]
    # What cannot be read is left out.
    (folder / "stash.json").write_text("{", encoding="utf-8")
    (folder / "odd.json").write_text(json.dumps({"name": "x", "pointer": 3}))
    assert [landmark.name for landmark in landmarks.load()] == ["guild_stash"]


def test_matches_are_drawn_and_described() -> None:
    teach("stash", (1000, 700), (200, 400))
    teach("map_device", (1150, 760), (200, 400))
    picture = jpeg(window(430, 250))
    matches = landmarks.match_all(picture)
    marked = landmarks.annotate(Shot(picture, picture), matches)
    assert marked.near == picture
    image = Image.open(io.BytesIO(marked.whole))
    for x, y in ((570, 450), (720, 510)):
        # The box is 21 to each side.
        line = [image.getpixel((x + side, y)) for side in range(17, 23)]
        assert max(red - max(green, blue) for red, green, blue in line) > 80
    text = landmarks.hint(matches, SIZE)
    assert "红框 1：地图装置，click 720 510" in text
    assert "红框 2：仓库，click 570 450" in text
    assert "click" not in landmarks.hint(matches) and landmarks.hint([]) == ""
    assert landmarks.summary(matches) == "，认出 地图装置、仓库"
    assert landmarks.annotate(marked, []) is marked
