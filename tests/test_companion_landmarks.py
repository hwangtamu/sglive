"""Teaching visual landmarks and finding them again by template matching."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from companion import landmarks
from companion.pictures import Shot
from PIL import Image, ImageDraw

pytest.importorskip("cv2")


def window(shift_x: int = 0, shift_y: int = 0) -> bytes:
    image = Image.new("RGB", (800, 600), "white")
    draw = ImageDraw.Draw(image)
    left, top = 100 + shift_x, 100 + shift_y
    draw.rectangle((left, top, left + 160, top + 160), fill=(180, 30, 30))
    draw.ellipse((left + 40, top + 40, left + 120, top + 120), fill=(30, 60, 180))
    draw.line((left + 10, top + 150, left + 150, top + 10), fill=(240, 220, 40), width=8)
    output = io.BytesIO()
    image.save(output, "JPEG", quality=95)
    return output.getvalue()


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("记住这个是仓库", "stash"),
        ("记住这是stash", "stash"),
        ("remember this as stash", "stash"),
        ("记住这个是传送门", "传送门"),
        ("I have put my mouse on the stash.", None),
        ("打开仓库", None),
    ],
)
def test_remember_commands(text: str, name: str | None) -> None:
    assert landmarks.parse_remember(text) == name


def test_a_remembered_object_is_found_in_a_later_screenshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(landmarks, "FOLDER", tmp_path / "landmarks")
    pointer = ((100 + 80) / 800, (100 + 80) / 600)
    saved = landmarks.remember("stash", window(), pointer)
    assert saved.label == "仓库" and saved.crop.exists()
    found = landmarks.match_all(window(shift_x=120, shift_y=80))
    assert len(found) == 1
    match = found[0]
    assert match.landmark.name == "stash"
    # The object's center moved from (180, 180) to (300, 260) in the 800x600 window.
    assert match.x == pytest.approx(300 / 800 * 1000, abs=12)
    assert match.y == pytest.approx(260 / 600 * 1000, abs=12)
    assert match.confidence > 0.8


def test_an_unrelated_screenshot_does_not_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(landmarks, "FOLDER", tmp_path / "landmarks")
    landmarks.remember("stash", window(), (0.225, 0.3))
    empty = io.BytesIO()
    Image.new("RGB", (800, 600), "black").save(empty, "JPEG")
    assert landmarks.match_all(empty.getvalue()) == []


def test_matches_are_drawn_and_described(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(landmarks, "FOLDER", tmp_path / "landmarks")
    landmarks.remember("stash", window(), (0.225, 0.3))
    matches = landmarks.match_all(window(shift_x=120, shift_y=80))
    shot = Shot(window(), window())
    marked = landmarks.annotate(shot, matches)
    assert marked.whole != shot.whole and marked.near == shot.near
    text = landmarks.hint(matches)
    assert "仓库" in text and "框中心" in text
