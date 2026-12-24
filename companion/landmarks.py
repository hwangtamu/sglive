"""Visual landmarks the player teaches by hovering the pointer over them and saying "remember this as ...".

A landmark is a crop of the game window around the pointer, saved under results/companion/landmarks. On every
later screenshot the crop is found by template matching; the match is drawn in a red box on the picture the
model sees, and its coordinates are given to the model as a hint.
"""

from __future__ import annotations

import io
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "results/companion/landmarks"
# The crop around the pointer, as a share of the window's width and height.
CROP_WIDTH, CROP_HEIGHT = 0.22, 0.26
MATCH_THRESHOLD = 0.55

REMEMBER = re.compile(
    r"^\s*(?:请|帮我|please\s+)?(?:记住|记下|记一下|remember)\s*"
    r"(?:这个|这|它|this|that)?\s*(?:是|叫|作为|为|as|=)?\s*(.+?)\s*[。.!！?？]*\s*$",
    re.IGNORECASE,
)
SYNONYMS = (
    ("stash", "stash"),
    ("仓库", "stash"),
    ("储物箱", "stash"),
    ("箱子", "stash"),
)
LABELS = {"stash": "仓库"}


@dataclass(frozen=True)
class Landmark:
    name: str
    label: str
    crop: Path


@dataclass(frozen=True)
class Match:
    landmark: Landmark
    x: int
    y: int
    width: int
    height: int
    confidence: float


def parse_remember(text: str) -> str | None:
    """The landmark name from a remember command, or None when the words are not one."""
    match = REMEMBER.match(text)
    if match is None:
        return None
    name = match.group(1).strip().strip("\"'“”‘’ ")
    if not name:
        return None
    lowered = name.casefold()
    for token, canonical in SYNONYMS:
        if token in lowered:
            return canonical
    cleaned = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff._-]+", "_", name).strip("._-")
    return cleaned or "landmark"


def remember(
    name: str, jpeg: bytes, pointer: tuple[float, float]
) -> Landmark:
    """Saves the appearance around the pointer as a landmark named `name`."""
    folder = FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    width, height = image.size
    half_width = min(width // 2, max(8, round(width * CROP_WIDTH / 2)))
    half_height = min(height // 2, max(8, round(height * CROP_HEIGHT / 2)))
    center_x = round(pointer[0] * width)
    center_y = round(pointer[1] * height)
    left = min(max(0, center_x - half_width), width - 2 * half_width)
    top = min(max(0, center_y - half_height), height - 2 * half_height)
    crop = image.crop((left, top, left + 2 * half_width, top + 2 * half_height))
    path = folder / f"{name}.png"
    crop.save(path)
    label = LABELS.get(name, name)
    metadata = {
        "name": name,
        "label": label,
        "crop": path.name,
        "created": time.time(),
        "pointer": list(pointer),
    }
    (folder / f"{name}.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return Landmark(name, label, path)


def load() -> list[Landmark]:
    if not FOLDER.exists():
        return []
    landmarks: list[Landmark] = []
    for metadata_path in sorted(FOLDER.glob("*.json")):
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            name = str(metadata["name"])
            crop = FOLDER / str(metadata.get("crop", metadata_path.with_suffix(".png").name))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if crop.exists():
            landmarks.append(Landmark(name, str(metadata.get("label", name)), crop))
    return landmarks


def match_all(jpeg: bytes) -> list[Match]:
    """Finds every remembered landmark in a full-resolution screenshot."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return []
    landmarks = load()
    if not landmarks:
        return []
    source = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if source is None:
        return []
    gray = cv2.cvtColor(source, cv2.COLOR_BGR2GRAY)
    height_px, width_px = gray.shape[:2]
    found: list[Match] = []
    for landmark in landmarks:
        template = cv2.imread(str(landmark.crop), cv2.IMREAD_GRAYSCALE)
        if template is None:
            continue
        template_height, template_width = template.shape[:2]
        if template_height > height_px or template_width > width_px:
            continue
        if float(template.std()) < 1e-3:
            # A flat crop matches everything and means nothing.
            continue
        scores = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
        _, confidence, _, location = cv2.minMaxLoc(scores)
        if confidence < MATCH_THRESHOLD:
            continue
        x, y = location
        center_x = round((x + template_width / 2) / width_px * 1000)
        center_y = round((y + template_height / 2) / height_px * 1000)
        found.append(
            Match(
                landmark,
                center_x,
                center_y,
                round(template_width / width_px * 1000),
                round(template_height / height_px * 1000),
                float(confidence),
            )
        )
    return found


def annotate(shot, matches: list[Match]):
    """Draws the matches in red boxes on the whole-window picture."""
    if not matches:
        return shot
    from companion.pictures import Shot

    image = Image.open(io.BytesIO(shot.whole)).convert("RGB")
    draw = ImageDraw.Draw(image)
    width, height = image.size
    line_width = max(3, width // 320)
    for match in matches:
        half_width = match.width * width / 2000
        half_height = match.height * height / 2000
        center_x = match.x * width / 1000
        center_y = match.y * height / 1000
        box = (
            max(0, center_x - half_width),
            max(0, center_y - half_height),
            min(width - 1, center_x + half_width),
            min(height - 1, center_y + half_height),
        )
        draw.rectangle(box, outline=(255, 60, 60), width=line_width)
        draw.text(
            (box[0] + 4, max(0, box[1] - 14)),
            match.landmark.label,
            fill=(255, 255, 255),
        )
    output = io.BytesIO()
    image.save(output, "JPEG", quality=85)
    return Shot(output.getvalue(), shot.near)


def hint(matches: list[Match], size: tuple[int, int] = (1000, 1000)) -> str:
    """The coordinates of the matches, added to the model's prompt. `size` is what its coordinates run to."""
    if not matches:
        return ""
    lines = [
        f"- {match.landmark.label}（{match.landmark.name}）："
        f"框中心 ({match.x * size[0] // 1000}, {match.y * size[1] // 1000})，"
        f"框约 {match.width * size[0] // 1000}×{match.height * size[1] // 1000}，"
        f"可信度 {match.confidence:.2f}"
        for match in matches
    ]
    return (
        "\n\n程序已在截图里用红框标出你记住的物体。要打开它时点框中心，它的面板已经开着就不用再点：\n"
        + "\n".join(lines)
    )
