"""Combining the essences in the stash to their highest tier."""

from __future__ import annotations

import pytest
from companion.combine import COLUMNS, FIRST_ROW, PITCH, framed, hear
from PIL import Image, ImageDraw


@pytest.mark.parametrize(
    "words",
    [
        "把仓库里的精华都合成到最高的tier",
        "把精华合成到最高级",
        "升级仓库里的精华",
        "精华三合一",
        "upgrade all essences",
        "combine the essences",
    ],
)
def test_hears_combining(words: str) -> None:
    assert hear(words)


@pytest.mark.parametrize(
    "words",
    ["卖掉精华", "仓库里有多少精华", "别合成精华", "洗六十张 T6", "把精华放回仓库"],
)
def test_hears_something_else(words: str) -> None:
    assert not hear(words)


def test_framed_cells_are_found() -> None:
    image = Image.new("RGB", (2560, 1440), (10, 10, 20))
    draw = ImageDraw.Draw(image)
    wanted = [(0, 1), (3, 8), (11, 2)]
    for row, column in wanted:
        centre = COLUMNS[column], FIRST_ROW + PITCH * row
        draw.rectangle(
            [centre[0] - 28, centre[1] - 28, centre[0] + 28, centre[1] + 28],
            outline=(236, 235, 148),
        )
    found = framed(image)
    assert found == [
        (COLUMNS[column] / 2560, (FIRST_ROW + PITCH * row) / 1440)
        for row, column in wanted
    ]


def test_nothing_framed() -> None:
    assert framed(Image.new("RGB", (2560, 1440), (10, 10, 20))) == []
