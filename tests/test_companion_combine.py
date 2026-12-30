"""Combining the essences in the stash to their highest tier."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from companion import combine
from companion.combine import COLUMNS, FIRST_ROW, PITCH, Combiner, framed, hear
from companion.trade import Trouble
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
    [
        "卖掉精华",
        "仓库里有多少精华",
        "别合成精华",
        "洗六十张 T6",
        "把精华放回仓库",
        "怎么合成精华",
        "精华合成划算吗",
        "合成精华要什么价",
        "精华最高能卖几个混沌石",
        "how do I upgrade essences",
    ],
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


class Page:
    """The page for essences. The button answers after so many clicks, and each kind can be combined so often."""

    def __init__(self, deaf: int, left: dict[int, int]) -> None:
        self.deaf, self.left, self.on, self.pressed = deaf, left, False, []

    async def look(self) -> Image.Image:
        image = Image.new("RGB", (2560, 1440), (10, 10, 20))
        for column in self.left if self.on else ():
            x, y = COLUMNS[column], FIRST_ROW
            box = x - 28, y - 28, x + 28, y + 28
            ImageDraw.Draw(image).rectangle(box, outline=(236, 235, 148))
        return image

    async def click(self, at) -> None:
        x, y = at[0] * 2560, at[1] * 1440
        if abs(y - combine.BUTTON[1]) < 5:
            self.deaf -= 1
            self.on = self.on or self.deaf < 0
            return
        column = min(range(len(COLUMNS)), key=lambda one: abs(COLUMNS[one] - x))
        self.left[column] -= 1
        if not self.left[column]:
            del self.left[column]

    def move(self, at) -> None: ...

    async def press(self, key: str) -> None:
        self.pressed.append(key)
        self.on = False


@pytest.fixture
def at_page(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(combine, "READY_IN", 0)
    monkeypatch.setattr(combine.control, "SETTLE_SECONDS", 0)

    def begin(deaf: int, left: dict[int, int]) -> tuple[Combiner, Page]:
        page = Page(deaf, left)
        combiner = Combiner(SimpleNamespace(hands=page, note=print), print, print)

        async def there(image=None) -> bool:
            return True if image is None else page.on

        combiner.reach = combiner.combining = there
        return combiner, page

    return begin


@pytest.mark.parametrize("deaf", [0, 1])
def test_everything_is_combined(at_page, deaf: int) -> None:
    combiner, page = at_page(deaf, {0: 2, 5: 1})
    said = asyncio.run(combiner.combine())
    assert said == combine.DONE.format(times=3)
    assert not page.left and page.pressed == ["space"]


def test_a_button_that_does_nothing(at_page) -> None:
    """Nothing is framed then, which does not mean that nothing can be combined."""
    combiner, page = at_page(9, {0: 2})
    with pytest.raises(Trouble, match="UPGRADE"):
        asyncio.run(combiner.combine())
    assert page.left == {0: 2}
