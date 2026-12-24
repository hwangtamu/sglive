"""What the player teaches by pointing at it and saying "记住这个是…": the stash, the map device, a node, a button.

The part of the window around the pointer is saved under results/companion/landmarks. In every later screenshot it is
found again by its feature points, also when it is somewhat smaller, darker or partly hidden. The model gets the very
point that the player pointed at.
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

from companion.pictures import QUALITY, Shot, pointer_box
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "results/companion/landmarks"
Point = tuple[float, float]

# The part around the pointer that is kept, as a share of the window's width and height.
CROP_WIDTH, CROP_HEIGHT = 0.22, 0.26
# Feature points are looked for in a window made this high, so that its real size does not matter.
WORK_HEIGHT = 800
MOST_POINTS = 4000
# A point fits if the second best one is so much worse.
RATIO = 0.75
# So many points in the same arrangement make a find. What is taught must have more, or it is not found again.
FEWEST_FOUND, FEWEST_TAUGHT = 10, 25
# By how many pixels a point can be off its place in the arrangement.
REACH = 4
# The game's camera never turns, and things are only a little smaller at the top of the window.
SMALLEST, LARGEST, MOST_DEGREES = 0.6, 1.7, 15
# How much the place must look like what was taught, from -1 to 1. Unrelated pictures reach 0.2, and what somebody
# stands before still has 0.3.
LEAST_ALIKE = 0.25
# Half of the box that is drawn around a find, as a share of the window's height.
BOX = 0.03

STASH, GUILD_STASH, MAP_DEVICE = "stash", "guild_stash", "map_device"
ATLAS_NODE, ACTIVATE = "atlas_node", "activate"
# The character walks to these before their windows open.
IN_WORLD = {STASH, GUILD_STASH, MAP_DEVICE}
# The name and the label of a thing that the player and the speech recognizer call by several names.
KNOWN = {
    STASH: ("仓库", "储物箱 箱子 stash"),
    GUILD_STASH: ("公会仓库", "工会仓库 帮会仓库 行会仓库 guildstash"),
    MAP_DEVICE: ("地图装置", "地图设备 地图仪 地图机器 开图装置 装置 mapdevice"),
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
    # Where the player pointed, from 0 to 1 across the crop and down it.
    at: Point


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


def remember(name: str, jpeg: bytes, pointer: Point) -> Landmark:
    """Keeps what is around the pointer under a name. Raises ValueError, in words for the player, if that is no use."""
    if not all(0 <= share <= 1 for share in pointer):
        raise ValueError("鼠标不在游戏窗口里，没记住。把鼠标停在它上面再说一次。")
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    box = []
    for length, share, at in zip(
        image.size, (CROP_WIDTH, CROP_HEIGHT), pointer, strict=True
    ):
        half = min(length // 2, max(8, round(length * share / 2)))
        start = min(max(0, round(at * length) - half), length - 2 * half)
        box.append((start, start + 2 * half))
    (left, right), (top, bottom) = box
    crop, at = image.crop((left, top, right, bottom)), _within(pointer)
    try:
        found = _taught(crop, at)
    except ImportError as error:
        raise ValueError(
            "没记住：要先安装 opencv-python-headless，我才能认东西。"
        ) from error
    if len(found.points) < FEWEST_TAUGHT:
        raise ValueError(
            "没记住：这里太平了，我以后认不出来。把鼠标停在它花纹多的地方再说一次。"
        )
    FOLDER.mkdir(parents=True, exist_ok=True)
    path = FOLDER / f"{name}.png"
    crop.save(path)
    label = KNOWN[name][0] if name in KNOWN else name
    metadata = {
        "name": name,
        "label": label,
        "crop": path.name,
        "created": time.time(),
        "pointer": list(pointer),
    }
    path.with_suffix(".json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return Landmark(name, label, path, at)


def _within(pointer: Point) -> Point:
    """Where the pointer is in the crop, which does not reach beyond the edges of the window."""

    def across(at: float, share: float) -> float:
        if at < share / 2:
            return at / share
        return 1 - (1 - at) / share if at > 1 - share / 2 else 0.5

    return across(pointer[0], CROP_WIDTH), across(pointer[1], CROP_HEIGHT)


def load() -> list[Landmark]:
    if not FOLDER.exists():
        return []
    landmarks: list[Landmark] = []
    for path in sorted(FOLDER.glob("*.json")):
        try:
            metadata = json.loads(path.read_text(encoding="utf-8"))
            name = str(metadata["name"])
            crop = FOLDER / str(metadata.get("crop", path.with_suffix(".png").name))
            x, y = metadata.get("pointer", (0.5, 0.5))
            at = _within((float(x), float(y)))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if crop.exists():
            landmarks.append(Landmark(name, str(metadata.get("label", name)), crop, at))
    return landmarks


def _look(image: Image.Image, scale: float, hidden: Sequence[float] = ()) -> _Look:
    """The feature points of a picture made larger or smaller, except those in a box."""
    import cv2
    import numpy as np

    size = round(image.width * scale), round(image.height * scale)
    image.draft("L", size)
    gray = np.asarray(image.convert("L").resize(size, Image.Resampling.BICUBIC))
    free = np.full(gray.shape, 255, np.uint8)
    if hidden:
        left, top, right, bottom = (max(0, round(edge * scale)) for edge in hidden)
        free[top:bottom, left:right] = 0
    found, descriptions = cv2.SIFT_create(MOST_POINTS).detectAndCompute(gray, free)
    points = np.float32([point.pt for point in found]).reshape(-1, 2)
    return _Look(points, descriptions, gray)


def _taught(crop: Image.Image, at: Point) -> _Look:
    """The look of a crop. The pointer in it is no part of the thing it points at."""
    window = crop.width / CROP_WIDTH, crop.height / CROP_HEIGHT
    # As if the pointer were at the top left of a window, and then moved to its place in the crop.
    left, top, right, bottom = pointer_box((0, 0), window)
    x, y = at[0] * crop.width, at[1] * crop.height
    return _look(
        crop, WORK_HEIGHT / window[1], (left + x, top + y, right + x, bottom + y)
    )


@functools.lru_cache(maxsize=64)
def _kept(crop: Path, changed: int, at: Point) -> _Look:
    """The look of a crop on the disk, worked out once until the player teaches it again."""
    return _taught(Image.open(crop), at)


def match_all(jpeg: bytes) -> list[Match]:
    """Finds what the player has taught in a screenshot of the window."""
    landmarks = load()
    if not landmarks:
        return []
    window = Image.open(io.BytesIO(jpeg))
    try:
        seen = _look(window, WORK_HEIGHT / window.height)
    except ImportError:
        return []
    found = []
    for landmark in landmarks:
        kept = _kept(landmark.crop, landmark.crop.stat().st_mtime_ns, landmark.at)
        if place := _find(kept, seen, landmark.at):
            found.append(Match(landmark, *place))
    return found


def _find(taught: _Look, seen: _Look, at: Point) -> tuple[Point, int] | None:
    """Where a taught point is in a picture, and how many feature points say so."""
    import cv2
    import numpy as np

    if min(len(taught.points), len(seen.points)) < FEWEST_FOUND:
        return None
    pairs = cv2.BFMatcher().knnMatch(taught.descriptions, seen.descriptions, k=2)
    good = [best for best, second in pairs if best.distance < RATIO * second.distance]
    if len(good) < FEWEST_FOUND:
        return None
    # Moved, and made larger or smaller: what most of the points agree on.
    change, agree = cv2.estimateAffinePartial2D(
        taught.points[[pair.queryIdx for pair in good]],
        seen.points[[pair.trainIdx for pair in good]],
        ransacReprojThreshold=REACH,
        maxIters=4000,
        confidence=0.995,
    )
    if change is None or agree.sum() < FEWEST_FOUND:
        return None
    size = np.hypot(change[0, 0], change[1, 0])
    turned = np.degrees(np.arctan2(change[1, 0], change[0, 0]))
    if not SMALLEST < size < LARGEST or abs(turned) > MOST_DEGREES:
        return None
    height, width = seen.image.shape
    down, across = taught.image.shape
    x, y = change @ (at[0] * across, at[1] * down, 1)
    if not (0 <= x < width and 0 <= y < height):
        return None
    if _alike(taught.image, seen.image, change) < LEAST_ALIKE:
        return None
    return (float(x / width), float(y / height)), int(agree.sum())


def _alike(taught, seen, change) -> float:
    """How well a part of a picture agrees with what was taught, brightness aside."""
    import cv2
    import numpy as np

    size, flags = taught.shape[::-1], cv2.WARP_INVERSE_MAP
    there = cv2.warpAffine(seen, change, size, flags=flags | cv2.INTER_LINEAR)
    # The part of it that lies inside of the window.
    inside = cv2.warpAffine(np.ones_like(seen), change, size, flags=flags) > 0
    first, second = (
        part[inside].astype(np.float32) - part[inside].mean()
        for part in (taught, there)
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
