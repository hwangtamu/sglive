"""The names of all tabs of the stash, which stand in a column beside it."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from companion import desk, ocr, scene, tabs
from companion.ocr import Word
from PIL import Image, ImageDraw
from tests.hideout import FRAME, HEIGHT, Hideout

np = pytest.importorskip("numpy")

# Two of them have the same name. The one with a stroke is told apart only by the stand-in.
NAMES = ["Map", "XY", "frag", "1", "14", "G", "Delve", "Oil", "10", "4", "Map'", "Dump"]
TOLD = [name.rstrip("'") for name in NAMES]
# The title bar of the stand-in, and how high the title of its stash stands.
BAR, TITLE = 28, 90


class Reader:
    """Gives one text after the other, and keeps the pictures it was asked about."""

    def __init__(self) -> None:
        self.texts, self.asked = list(TOLD), []

    def __call__(self, pictures: list[Image.Image]) -> list[str]:
        self.asked.append(pictures)
        texts, self.texts = (
            self.texts[: len(pictures)],
            self.texts[len(pictures) :],
        )
        return texts


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> Reader:
    reader = Reader()
    monkeypatch.setattr(ocr, "rows", reader)
    monkeypatch.setattr(tabs, "_last", {})
    return reader


def stash(names: list[str] = NAMES, chosen: str = "XY") -> tuple[Hideout, Image.Image]:
    game = Hideout()
    game.stash_open = game.bag_open = True
    game.pages, game.page = {name: [] for name in names}, chosen
    jpeg = game.capture(1, False).jpeg
    return game, Image.open(io.BytesIO(jpeg)).convert("RGB")


@pytest.mark.parametrize(("bar", "scale"), [(28, 1), (28, 1.5), (0, 1.44), (0, 0.8)])
def test_every_name_is_read_by_itself(reader: Reader, bar: int, scale: float) -> None:
    """In a window with a title bar, and on a whole screen of any size."""
    game, image = stash()
    game_only = image.crop((0, BAR, image.width, image.height))
    window = Image.new("RGB", (image.width, game_only.height + bar), "#d7d7d7")
    window.paste(game_only, (0, bar))
    window = window.resize((round(side * scale) for side in window.size))
    found = tabs.read(window, (TITLE - BAR + bar) / (HEIGHT - BAR + bar))
    assert [tab.text for tab in found] == TOLD
    assert [tab.text for tab in found if tab.chosen] == ["XY"]
    for tab, drawn in zip(found, game.column(), strict=True):
        for side, wanted in zip(tab[1:5], drawn[1:5], strict=True):
            lower = bar - BAR if wanted in (drawn.top, drawn.bottom) else 0
            assert abs(side / scale - wanted - lower) < 5


def test_the_model_gets_dark_letters_without_the_icon(reader: Reader) -> None:
    tabs.read(stash()[1], TITLE / HEIGHT)
    (pictures,) = reader.asked
    assert len(pictures) == len(NAMES)
    for picture in pictures:
        assert picture.mode == "L" and picture.getextrema() < (60, 256)
        assert picture.getpixel((0, 0)) == 255
    widths = [picture.width for picture in pictures]
    # The icon and the gap behind it would make each of them 20 pixels wider.
    assert widths[3] < 28 and widths[6] < 58 and widths[3] < widths[4] < widths[6]


def test_only_what_has_changed_is_read_again(reader: Reader) -> None:
    game, image = stash()
    title = TITLE / HEIGHT
    tabs.read(image, title)
    reader.texts = ["Gems"]
    assert [tab.text for tab in tabs.read(image, title)] == TOLD
    assert len(reader.asked[1]) == 0
    # Another one is chosen, and one has got a new name.
    names = [name if name != "Oil" else "Gems" for name in NAMES]
    found = tabs.read(stash(names, "Dump")[1], title)
    assert [tab.text for tab in found] == [
        name if name != "Oil" else "Gems" for name in TOLD
    ]
    assert len(reader.asked[2]) == 1
    assert [tab.text for tab in found if tab.chosen] == ["Dump"]


def test_the_world_behind_the_column_is_no_arrow(reader: Reader) -> None:
    """It can shine through as bright as the arrow, but from the top of a row to the bottom."""
    image = stash()[1]
    pen, rows = ImageDraw.Draw(image), tabs.read(image, TITLE / HEIGHT)
    for row in rows[5:8]:
        pen.rectangle((604, row.top, 619, row.bottom), fill="#d0a080")
    found = tabs.read(image, TITLE / HEIGHT)
    assert [tab.text for tab in found if tab.chosen] == ["XY"]
    # If it covers the arrow too, nobody can tell which one is chosen.
    pen.rectangle((604, rows[1].top, 619, rows[1].bottom), fill="#d0a080")
    found = tabs.read(image, TITLE / HEIGHT)
    assert [tab.text for tab in found] == TOLD
    assert not any(tab.chosen for tab in found)


def test_a_full_column_has_thirty_rows(reader: Reader) -> None:
    names = [f"{number}" for number in range(30)]
    reader.texts = names
    found = tabs.read(stash(names, "29")[1], TITLE / HEIGHT)
    assert [tab.text for tab in found] == names and found[-1].chosen


def test_other_pictures_have_no_column(reader: Reader) -> None:
    title = TITLE / HEIGHT
    game = Hideout()
    closed = Image.open(io.BytesIO(game.capture(1, False).jpeg)).convert("RGB")
    noise = Image.effect_noise((432, 250), 90).resize(closed.size).convert("RGB")
    # Rows of the same width without the frame around them are something else.
    bare = stash()[1]
    ImageDraw.Draw(bare).rectangle((599, 90, 620, 400), fill="#262420")
    for image in (closed, noise, bare, Image.new("RGB", closed.size)):
        assert tabs.read(image, title) == []
    assert reader.asked == []


def test_the_column_is_only_looked_for_beside_the_stash(reader: Reader) -> None:
    image = stash()[1]

    def titled(text: str, x: float, y: float) -> list[Word]:
        return [Word(text, x - 40, y - 12, x + 40, y + 12)]

    assert len(scene.column_of(image, titled("STASH", 305, TITLE))) == len(NAMES)
    assert scene.column_of(image, titled("GUILD STASH", 305, TITLE))
    for words in (
        titled("SELL ITEMS", 305, TITLE),
        # The chest itself has that name too.
        titled("STASH", 305, 400),
        titled("STASH", 900, TITLE),
        [],
    ):
        assert scene.column_of(image, words) == []


def test_the_model_that_reads_knows_the_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """A search in the whole picture overlooks the short ones."""
    pytest.importorskip("rapidocr")
    monkeypatch.setattr(tabs, "_last", {})
    image = stash()[1]
    found = scene.column_of(image, scene.words_of(image))
    assert [tab.text for tab in found] == TOLD
    assert [tab.text for tab in found if tab.chosen] == ["XY"]
    assert FRAME[3] == image.height


def test_the_exchange_finds_the_tabs_too(reader: Reader) -> None:
    game, image = stash()
    right = image.width - 305
    words = [
        Word("STASH", 265, TITLE - 12, 345, TITLE + 12),
        Word("INVENTORY", right - 60, TITLE - 12, right + 60, TITLE + 12),
    ]
    # Without the column there is still the row on top of the stash.
    row = [
        Word(name, x - 25, TITLE + 35, x + 25, TITLE + 55)
        for name, x in (("Currency", 60), ("Essence", 130), ("Frag", 200))
    ]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scene, "words_of", lambda image: words + row)
        found = desk.tabs_of(image)
        assert [tab.text for tab in found][-len(TOLD) :] == TOLD
        for tab, drawn in zip(found[-len(TOLD) :], game.column(), strict=True):
            middle = (drawn.top + drawn.bottom) / 2 / image.height
            assert tab.at[1] == pytest.approx(middle, abs=0.005)
        bare = Image.new("RGB", image.size)
        assert [tab.text for tab in desk.tabs_of(bare)] == [
            "Currency",
            "Essence",
            "Frag",
        ]
        patch.setattr(scene, "words_of", lambda image: row)
        assert desk.tabs_of(bare) == []


def test_many_rows_are_read_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    class Engine:
        asked: list = []

        def recognize_txt(self, pictures: list) -> SimpleNamespace:
            self.asked.append(pictures)
            return SimpleNamespace(txts=tuple(f" {len(p)} " for p in pictures))

        def __call__(self, picture, use_det: bool, use_rec: bool) -> SimpleNamespace:
            assert use_rec and not use_det
            return SimpleNamespace(txts=(f"one {len(picture)}",))

    engine = Engine()
    monkeypatch.setattr(ocr, "_engine", lambda: engine)
    pictures = [Image.new("L", (30, high)) for high in (20, 24)]
    assert ocr.rows(pictures) == ["20", "24"] and len(engine.asked) == 1
    assert ocr.rows([]) == [] and len(engine.asked) == 1
    # Another version of the package may not have that.
    monkeypatch.delattr(Engine, "recognize_txt")
    assert ocr.rows(pictures) == ["one 20", "one 24"]
