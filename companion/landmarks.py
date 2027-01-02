"""What the player teaches by pointing at it and saying "记住这个是…": the stash, the map device, a node, a button.

The part of the window around the pointer is saved under results/companion/landmarks. In every later screenshot it is
found again by its feature points, also when it is somewhat smaller, darker or partly hidden. What stands in the world is
known by its surroundings too, because the map device looks different whenever it turns. The model gets the very point
that the player pointed at.
"""

from __future__ import annotations

import functools
import io
import json
import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from companion.pictures import QUALITY, Shot
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "results/companion/landmarks"
Point = tuple[float, float]

# The part around the pointer that shows the thing, as a share of the window's width and height, and the part that shows
# its place in the world. While the map device is open its rings turn, and six portals light up around it.
THING, PLACE = (0.22, 0.26), (0.5, 0.6)
# How surely a part of a picture shows the world, as its alpha: a window hides it, or the game may have drawn over it.
# The thing itself can stand there, but nothing else counts that is not surely the world.
HIDDEN, UNSURE, WORLD = 0, 128, 255
# Feature points are looked for in a window made this high, so that its real size does not matter.
WORK_HEIGHT = 800
MOST_POINTS = 4000
# A point fits if the second best one is so much worse.
RATIO = 0.8
# So many points in the same arrangement make a find. What is taught must have more, or it is not found again.
FEWEST_FOUND, FEWEST_TAUGHT = 10, 25
# By how many pixels a point can be off its place in the arrangement.
REACH = 6
# The game's camera never turns, and things are only a little smaller at the top of the window.
SMALLEST, LARGEST, MOST_DEGREES = 0.6, 1.7, 15
# How much it must look like what was taught, from -1 to 1. Unrelated pictures reach 0.2, and what somebody stands before
# still has 0.3. While the map device glows it can be less, but then so many points agree. Unrelated pictures have 8 at
# most, unless the game draws the same thing in the same place of the window. From the same place, the map device has 0.4
# in all of its states.
LEAST_ALIKE, SURELY_FOUND = 0.21, 20
# So many looks of the same thing are kept.
MOST_LOOKS = 5
# Half of the box that is drawn around a find, as a share of the window's height.
BOX = 0.03

STASH, GUILD_STASH, MAP_DEVICE = "stash", "guild_stash", "map_device"
# Who opens the Currency Exchange.
FAUSTUS = "faustus"
ATLAS_NODE, ACTIVATE = "atlas_node", "activate"
# The character walks to these before their windows open.
IN_WORLD = {STASH, GUILD_STASH, MAP_DEVICE, FAUSTUS}
# These are parts of a window, where the surroundings say nothing.
IN_WINDOWS = {ATLAS_NODE, ACTIVATE}
# The name and the label of a thing that the player and the speech recognizer call by several names.
KNOWN = {
    STASH: ("仓库", "储物箱 箱子 stash"),
    GUILD_STASH: ("公会仓库", "工会仓库 帮会仓库 行会仓库 guildstash"),
    MAP_DEVICE: ("地图装置", "地图设备 地图仪 地图机器 开图装置 装置 mapdevice"),
    FAUSTUS: ("浮士德", "福士德 佛士德 弗士德 浮世德 福斯特 faustus"),
    ATLAS_NODE: ("开图节点", "节点 地图节点 星图节点 atlasnode node"),
    ACTIVATE: ("激活按钮", "激活 激活键 启动按钮 开图按钮 activate activatebutton"),
}
NAMES = {
    spoken: name
    for name, (label, others) in KNOWN.items()
    for spoken in (label, *others.split())
}
REMEMBER = re.compile(
    r"^\W*(?:(?:嗯|好|那|请|麻烦|帮我|你|please)[\s,，]*)*(?:记住|记下来?|记一下|remember)[\s,，]*(?P<rest>.+?)\W*$",
    re.IGNORECASE,
)
# "记住这个箱子是仓库" and "remember this as stash" name what is pointed at.
NAMED = re.compile(
    r"^(?:[这那它](?:个|里|儿)?[^是叫]{0,6}?(?:就?是|叫做?|作为)|(?:this|that|it)\s+(?:is|as)\b|(?:this|that|it)\s*=)\s*"
    r"(?:我的|the\s+|my\s+|an?\s+)?(?P<name>.+)$",
    re.IGNORECASE,
)
POINTED = re.compile(r"^(?:这个|那个|这|那|this|that|the|my)?\s*(.+)$", re.IGNORECASE)


class Landmark(NamedTuple):
    name: str
    label: str
    crop: Path
    # Where the player pointed, from 0 to 1 across the window and down it.
    pointer: Point
    # How much of the window the crop shows.
    share: Point = THING


class Match(NamedTuple):
    landmark: Landmark
    # Where that is now, from 0 to 1 across the window and down it.
    at: Point
    # In how many points it agrees with what was taught.
    points: int

    def covers(self, at: Point) -> bool:
        """Whether a click at a point is meant for it. The model copies the place, but may round it."""
        return abs(at[0] - self.at[0]) < BOX and abs(at[1] - self.at[1]) < BOX


def named(name: str, at: Point) -> Match:
    """A known thing that was found in another way than by what the player has taught."""
    return Match(Landmark(name, KNOWN[name][0], Path(), (0.5, 0.5)), at, 0)


class _Look(NamedTuple):
    """The feature points of a picture, and the picture itself."""

    points: object
    descriptions: object
    image: object
    # Which pixels count, where in the picture the player pointed, and where that was in the window.
    free: object = None
    at: Point = (0, 0)
    home: Point = (0, 0)


def parse_remember(text: str) -> str | None:
    """The name of what the player points at, from "记住这个是…". None if the words ask for something else."""
    match = REMEMBER.match(text)
    if match is None:
        return None
    rest = match["rest"].strip()
    if called := NAMED.match(rest):
        name = called["name"].strip("\"'“”‘’ ")
        known = NAMES.get(_squeezed(name))
        cleaned = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff-]+", "_", name).strip("_-")
        return known or cleaned or None
    # "记住这个仓库" also names it. Anything else, such as "记住今晚只刷 T16", is no name.
    return NAMES.get(_squeezed(POINTED.match(rest)[1]))


def _squeezed(text: str) -> str:
    return "".join(text.split()).casefold()


def remember(
    name: str, jpeg: bytes, pointer: Point, edge: float = 1, again: bool = False
) -> Landmark:
    """Keeps what is around the pointer under a name. Raises ValueError, in words for the player, if that is no use.

    `edge` is where the inventory begins, from 0 to 1 across the window. With `again` the looks that are known are kept,
    and this is one more.
    """
    if not all(0 <= share <= 1 for share in pointer):
        raise ValueError("鼠标不在游戏窗口里，没记住。把鼠标停在它上面再说一次。")
    share = THING if name in IN_WINDOWS else PLACE
    crop = _cut(jpeg, pointer, share, edge)
    try:
        looks = _taught(crop, pointer, share)
    except ImportError as error:
        raise ValueError(
            "没记住：要先安装 opencv-python-headless，我才能认东西。"
        ) from error
    if max(len(look.points) for look in looks) < FEWEST_TAUGHT:
        raise ValueError(
            "没记住：这里太平了，我以后认不出来。把鼠标停在它花纹多的地方再说一次。"
        )
    FOLDER.mkdir(parents=True, exist_ok=True)
    more = [FOLDER / f"{name}+{number}.json" for number in range(2, MOST_LOOKS + 1)]
    path = FOLDER / f"{name}.json"
    if again and path.exists():
        # The first one is what the player has shown.
        path = min(more, key=lambda file: file.stat().st_mtime if file.exists() else 0)
    else:
        for file in more:
            file.unlink(missing_ok=True)
            file.with_suffix(".png").unlink(missing_ok=True)
    crop.save(path.with_suffix(".png"))
    label = KNOWN[name][0] if name in KNOWN else name
    metadata = {
        "name": name,
        "label": label,
        "crop": path.with_suffix(".png").name,
        "created": time.time(),
        "pointer": list(pointer),
        "share": list(share),
    }
    path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return Landmark(name, label, path.with_suffix(".png"), pointer, share)


def _cut(jpeg: bytes, pointer: Point, share: Point, edge: float) -> Image.Image:
    """The part of a window around the pointer. If it shows a place in the world, its alpha says where."""
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    if share == PLACE:
        image.putalpha(_world(image.size, edge))
    centre = pointer[0] * image.width, pointer[1] * image.height
    return image.crop(_around(centre, image.size, share))


def _world(size: tuple[int, int], edge: float) -> Image.Image:
    """Where a window shows the world, which moves. What the game draws over it stays in its place, and has more feature
    points than a dark world."""
    (width, height), world = size, Image.new("L", size, WORLD)
    parts = [
        # The effects on the character, the minimap with the quests below it, and life, flasks, skills and mana.
        (UNSURE, 0, 0, width, 0.1 * height),
        (UNSURE, width - 0.36 * height, 0, width, height),
        (UNSURE, 0, 0.79 * height, width, height),
    ]
    if edge < 1:
        # Beside the inventory there is mostly another window on the left, which is as wide.
        parts.append((HIDDEN, 0, 0, (1 - edge) * width, height))
        parts.append((HIDDEN, edge * width, 0, width, height))
    for shown, *box in parts:
        world.paste(shown, tuple(round(side) for side in box))
    return world


def _around(
    centre: Point, size: Point, share: Point, window: Point | None = None
) -> tuple[int, int, int, int]:
    """The box around a point of a picture that is so large a share of the window, and not beyond the picture's edges."""
    box = []
    for at, length, part, whole in zip(
        centre, size, share, window or size, strict=True
    ):
        half = min(length // 2, max(8, round(whole * part / 2)))
        start = min(max(0, round(at) - half), length - 2 * half)
        box.append((start, start + 2 * half))
    (left, right), (top, bottom) = box
    return left, top, right, bottom


def _within(pointer: Point, share: Point) -> Point:
    """Where the pointer is in the crop, which does not reach beyond the edges of the window."""

    def across(at: float, share: float) -> float:
        if at < share / 2:
            return at / share
        return 1 - (1 - at) / share if at > 1 - share / 2 else 0.5

    return across(pointer[0], share[0]), across(pointer[1], share[1])


def load() -> list[Landmark]:
    if not FOLDER.exists():
        return []
    landmarks: list[Landmark] = []
    for path in sorted(FOLDER.glob("*.json"), key=lambda path: path.stem):
        try:
            metadata = json.loads(path.read_text(encoding="utf-8"))
            name = str(metadata["name"])
            crop = FOLDER / str(metadata.get("crop", path.with_suffix(".png").name))
            x, y = metadata.get("pointer", (0.5, 0.5))
            across, down = metadata.get("share", THING)
            pointer, share = (float(x), float(y)), (float(across), float(down))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if crop.exists():
            label = str(metadata.get("label", name))
            landmarks.append(Landmark(name, label, crop, pointer, share))
    return landmarks


def _look(image: Image.Image, scale: float, free: Image.Image | None = None) -> _Look:
    """The feature points of a picture made larger or smaller, only from where it is free."""
    import cv2
    import numpy as np

    size = round(image.width * scale), round(image.height * scale)
    image.draft("L", size)
    gray = np.asarray(image.convert("L").resize(size, Image.Resampling.BICUBIC))
    mask = None
    if free is not None:
        mask = np.asarray(free.resize(size, Image.Resampling.NEAREST))
    found, descriptions = cv2.SIFT_create(MOST_POINTS).detectAndCompute(gray, mask)
    points = np.float32([point.pt for point in found]).reshape(-1, 2)
    return _Look(points, descriptions, gray, mask)


def _taught(crop: Image.Image, pointer: Point, share: Point) -> list[_Look]:
    """The looks of a crop: the thing itself, and in its place if the crop shows that."""
    window = crop.width / share[0], crop.height / share[1]
    at, scale = _within(pointer, share), WORK_HEIGHT / window[1]
    home = pointer[0] * window[0] * scale, pointer[1] * window[1] * scale
    x, y = at[0] * crop.width, at[1] * crop.height
    shown, parts, looks = crop.convert("RGBA").getchannel("A"), [(THING, UNSURE)], []
    if share != THING:
        parts.append((share, WORLD))
    for part, least in parts:
        free = shown.point([255 * (level >= least) for level in range(256)])
        box = _around((x, y), crop.size, part, window)
        look = _look(crop.crop(box), scale, free.crop(box))
        place = (x - box[0]) * scale, (y - box[1]) * scale
        looks.append(look._replace(at=place, home=home))
    return looks


@functools.lru_cache(maxsize=64)
def _kept(crop: Path, changed: int, pointer: Point, share: Point) -> list[_Look]:
    """The looks of a crop on the disk, worked out once until the player teaches it again."""
    return _taught(Image.open(crop), pointer, share)


@functools.lru_cache(maxsize=2)
def _seen(jpeg: bytes) -> _Look:
    """The look of a whole window."""
    window = Image.open(io.BytesIO(jpeg))
    return _look(window, WORK_HEIGHT / window.height)


def spot(jpeg: bytes, at: Point, edge: float = 1) -> list[_Look]:
    """How a place in the world looks now, so that `in_sight` can find it in later screenshots."""
    looks = _taught(_cut(jpeg, at, PLACE, edge), at, PLACE)
    return [look for look in looks if len(look.points) >= FEWEST_TAUGHT]


def in_sight(looks: Sequence[_Look], jpeg: bytes) -> bool:
    """Whether a place can still be seen, and no window covers it. Nobody can tell that of a place that is too even."""
    return not looks or any(_find(look, _seen(jpeg)) for look in looks)


def match_all(jpeg: bytes) -> list[Match]:
    """Finds what the player has taught in a screenshot of the window."""
    landmarks = load()
    if not landmarks:
        return []
    try:
        seen = _seen(jpeg)
    except ImportError:
        return []
    found: dict[str, Match] = {}
    for landmark in landmarks:
        name, _, crop, pointer, share = landmark
        for look in _kept(crop, crop.stat().st_mtime_ns, pointer, share):
            if place := _find(look, seen):
                match = Match(landmark, *place)
                found[name] = max(
                    match, found.get(name, match), key=lambda match: match.points
                )
                break
    return list(found.values())


def _find(taught: _Look, seen: _Look) -> tuple[Point, int] | None:
    """Where a taught thing is in a picture, and how many feature points say so."""
    import cv2
    import numpy as np

    if min(len(taught.points), len(seen.points)) < FEWEST_FOUND:
        return None
    pairs = cv2.BFMatcher().knnMatch(taught.descriptions, seen.descriptions, k=2)
    good = [best for best, second in pairs if best.distance < RATIO * second.distance]
    if len(good) < FEWEST_FOUND:
        return None
    # Moved, and made larger or smaller: what most of the points agree on.
    here = taught.points[[pair.queryIdx for pair in good]]
    there = seen.points[[pair.trainIdx for pair in good]]
    change, agree = cv2.estimateAffinePartial2D(
        here, there, ransacReprojThreshold=REACH, maxIters=4000, confidence=0.995
    )
    if change is None or agree.sum() < FEWEST_FOUND:
        return None
    size = np.hypot(change[0, 0], change[1, 0])
    turned = np.degrees(np.arctan2(change[1, 0], change[0, 0]))
    if not SMALLEST < size < LARGEST or abs(turned) > MOST_DEGREES:
        return None
    x, y = change @ (*taught.at, 1)
    height, width = seen.image.shape
    if not (0 <= x < width and 0 <= y < height):
        return None
    stayed = np.hypot(x - taught.home[0], y - taught.home[1]) < REACH
    unsure = stayed or agree.sum() < SURELY_FOUND
    if unsure and _alike(taught, seen, change) < LEAST_ALIKE:
        return None
    return (float(x / width), float(y / height)), int(agree.sum())


def _alike(taught: _Look, seen: _Look, change) -> float:
    """How well a part of a picture agrees with what was taught, brightness aside."""
    import cv2
    import numpy as np

    size, flags = taught.image.shape[::-1], cv2.WARP_INVERSE_MAP
    there = cv2.warpAffine(seen.image, change, size, flags=flags | cv2.INTER_LINEAR)
    # The part of it that lies inside of the window.
    inside = cv2.warpAffine(np.ones_like(seen.image), change, size, flags=flags) > 0
    inside &= taught.free > 0
    first, second = (
        part[inside].astype(np.float32) - part[inside].mean()
        for part in (taught.image, there)
    )
    spread = float(np.sqrt((first**2).sum() * (second**2).sum()))
    return float((first * second).sum()) / spread if spread else 0.0


def summary(matches: Sequence[Match]) -> str:
    """What was recognized, for the log."""
    names = "、".join(match.landmark.label for match in matches)
    return f"，认出 {names}" if names else ""


def annotate(shot: Shot, matches: Sequence[Match]) -> Shot:
    """Draws a numbered red box around every find on the picture of the whole window."""
    if not matches:
        return shot
    image = Image.open(io.BytesIO(shot.whole)).convert("RGB")
    canvas = ImageDraw.Draw(image)
    half, line = BOX * image.height, max(3, image.width // 320)
    for number, match in enumerate(matches, 1):
        x, y = match.at[0] * image.width, match.at[1] * image.height
        canvas.rectangle(
            (x - half, y - half, x + half, y + half), None, (255, 60, 60), line
        )
        # Pillow's own letters have no Chinese ones.
        corner = x - half, y - half
        canvas.rectangle((*corner, corner[0] + 12, corner[1] + 13), (255, 60, 60))
        canvas.text((corner[0] + 3, corner[1] + 1), str(number), (255, 255, 255))
    output = io.BytesIO()
    image.save(output, "JPEG", quality=QUALITY)
    return shot._replace(whole=output.getvalue())


def hint(matches: Sequence[Match], size: tuple[int, int] | None = None) -> str:
    """What the numbered boxes are, for the model. `size` is what its coordinates run to, if it may click."""
    if not matches:
        return ""
    text = "\n\n截图里带号码的红框是程序认出来的东西"
    text += "，位置是准的，要点就照抄；它的窗口已经开着就不用再点：" if size else "："
    for number, match in enumerate(matches, 1):
        text += f"\n- 红框 {number}：{match.landmark.label}"
        if size:
            x, y = match.at[0] * size[0], match.at[1] * size[1]
            text += f"，click {round(x)} {round(y)}"
    return text
