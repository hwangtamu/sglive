"""Reads the text in a part of a picture, and compares what was read. It runs on this computer, and no picture leaves it.

The models of PP-OCRv6 are part of the rapidocr package, so nothing is downloaded when the first text is read.
"""

from __future__ import annotations

import functools
import math
import os
import re
import statistics
import sys
import threading
import time
from collections.abc import Callable, Sequence
from os.path import commonprefix
from typing import NamedTuple

from PIL import Image, ImageDraw

MISSING = (
    "要先装上认字的组件：uv pip install -r companion/requirements-windows.txt"
    if sys.platform == "win32"
    else "要先装上认字的组件：.venv/bin/pip install rapidocr onnxruntime"
)
# The engine makes a longer picture smaller. The game's lines of text need far less.
LONGEST_SIDE = 4000
# Letters that are taken for each other, because they look alike.
LOOK_ALIKE = str.maketrans("l1058", "iiosb")
# So many processor cores work on a picture. The engine would take all of them, and the game needs some too.
THREADS = 4
# What makes the graphics card read on Windows, and some words to find out whether it is quicker than the processor.
CARD = "DmlExecutionProvider"
SAMPLE = "STASH", "Map Device", "Chaos Orb", "Highlight Items", "INVENTORY", "Waypoint"
SAMPLE_SIZE, ROUNDS = (1920, 1080), 4
# The card gets ten times as slow when the game and a large model fill its memory, and that can begin and end at any
# time. When so many screens in a row took longer than the processor needs, both of them read the same one. After so
# many seconds they do that again, and after twice as many the next time, but not more than so many.
SLOW_SCREENS, AGAIN, SELDOM = 3, 60, 600
# What has at least so many pixels is a screen. For less than that both are quick.
SCREEN = 1_000_000


class Word(NamedTuple):
    """A piece of text on one line, and the box around it in the pixels of the picture."""

    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def centre(self) -> tuple[float, float]:
        return (self.left + self.right) / 2, (self.top + self.bottom) / 2


def letters(text: str) -> str:
    """The letters and digits of a text, all of them small."""
    return "".join(filter(str.isalnum, text)).casefold()


def words(name: str) -> list[str]:
    """The words of a name. The space between two of them can have been overlooked."""
    return re.sub("(?<=[a-z])(?=[A-Z])", " ", name).split()


def same(name: str, other: str) -> bool:
    """Whether two readings are of the same name. One letter of each word can be wrong, besides those that look alike.

    With more of them, Greed would be Dread. And as much of Rage as of a misread word is in Anger.
    """
    one, two = (list(filter(None, map(_plain, words(text)))) for text in (name, other))
    if len(one) != len(two):
        one, two = ["".join(one)], ["".join(two)]
    return all(map(_near, one, two))


def _plain(word: str) -> str:
    """A word without what is easily misread. Nothing is left of the smallest ones, which are easily overlooked."""
    word = letters(word).translate(LOOK_ALIKE).replace("rn", "m")
    # A stray glyph from an icon or Chinese OCR noise is no part of an English item name.
    word = "".join(character for character in word if character.isascii())
    return re.sub("of|the", "", word)


def _near(word: str, other: str) -> bool:
    """Whether a letter was read for another one, or left out, or added."""
    start = len(commonprefix([word, other]))
    word, other = word[start:], other[start:]
    return word == other or other[1:] in (word, word[1:]) or word[1:] == other


# The engine keeps the settings of a call in itself.
_one_at_a_time = threading.Lock()


# How long both of them took for the sample, for the player to see, and what gets told that the other one reads now.
speed = ""
tell: Callable[[str], None] = print


class _Quicker:
    """Reads with the graphics card, or with the processor as long as that is quicker."""

    def __init__(self, card, usual, quick: float, seconds: float) -> None:
        self.card, self.usual = card, usual
        self.engine = card if quick < seconds else usual
        # How long the processor takes for a screen, and how many in a row took the card longer.
        self.seconds, self.slow = seconds, 0
        self.wait, self.again, self.trial = AGAIN, time.monotonic() + AGAIN, None

    def __getattr__(self, name: str):
        return getattr(self.engine, name)

    def __call__(self, pixels, **how):
        engine = self.engine
        found, taken = _timed(engine, pixels, how)
        if pixels.shape[0] * pixels.shape[1] < SCREEN:
            return found
        if engine is self.usual:
            self.seconds = taken
            if time.monotonic() > self.again:
                self.again = math.inf
                self.trial = threading.Thread(target=self._try, args=(pixels, how))
                self.trial.start()
            return found
        self.slow = self.slow + 1 if taken > self.seconds else 0
        if self.slow >= SLOW_SCREENS:
            self.slow = 0
            _, self.seconds = _timed(self.usual, pixels, how)
            if self.seconds < taken:
                self._not_yet()
                self.engine = self.usual
                tell(
                    f"显卡读一屏字要 {taken:.2f} 秒了，多半是显存满了。先用处理器，它要 {self.seconds:.2f} 秒"
                )
        return found

    def _try(self, pixels, how: dict) -> None:
        """Runs beside the reading. The card gets ready for its work first, and so that does not count."""
        try:
            _, taken = [_timed(self.card, pixels, how) for _ in range(2)][-1]
        except Exception:
            taken = math.inf
        if taken < self.seconds:
            self.engine = self.card
            tell(f"显卡读一屏字又只要 {taken:.2f} 秒了，换回显卡")
        else:
            self._not_yet()

    def _not_yet(self) -> None:
        self.again = time.monotonic() + self.wait
        self.wait = min(2 * self.wait, SELDOM)


def _timed(engine, pixels, how: dict) -> tuple:
    begin = time.perf_counter()
    found = engine(pixels, **how)
    return found, time.perf_counter() - begin


@functools.cache
def _engine():
    """What reads: the processor, and the graphics card if there is one. The game is at work on that too."""
    global speed
    engine = _made()
    if not _has_card():
        return engine
    try:
        card = _made(card=True)
        usual, quick = _seconds(engine), _seconds(card)
    except Exception:
        # The driver may be too old for it.
        return engine
    speed = f"显卡 {quick:.2f} 秒，处理器 {usual:.2f} 秒"
    return _Quicker(card, engine, quick, usual)


def _has_card() -> bool:
    try:
        import onnxruntime
    except ImportError:
        return False
    return CARD in onnxruntime.get_available_providers()


def _sample(turn: int) -> Image.Image:
    """A picture with some words. Each turn has them elsewhere, as in the game."""
    image = Image.new("RGB", SAMPLE_SIZE, "#1a1814")
    pen = ImageDraw.Draw(image)
    for number, words in enumerate(SAMPLE * 5):
        across, down = (number * 397 + turn * 131) % 1600, 30 + number * 34
        pen.text((across, down), words[turn % 3 :], "#c8b88a", font_size=20 + turn)
    return image


def _seconds(engine) -> float:
    """How long the engine takes for a picture that it has not seen. The first ones do not count, because the card gets
    ready for its work then."""
    taken = []
    for turn in range(ROUNDS):
        pixels, begin = _pixels(_sample(turn)), time.perf_counter()
        found = engine(pixels, use_det=True, use_rec=True)
        taken.append(time.perf_counter() - begin)
        if len(found.txts or ()) < len(SAMPLE) * 4:
            raise RuntimeError("the engine overlooks most of the words")
    return statistics.median(taken[ROUNDS // 2 :])


def _made(card: bool = False):
    try:
        from rapidocr import RapidOCR
    except ImportError as error:
        raise RuntimeError(MISSING) from error
    return RapidOCR(
        params={
            "Global.log_level": "critical",
            # The game writes nothing upside down.
            "Global.use_cls": False,
            "Global.max_side_len": LONGEST_SIDE,
            # The pictures come in the size they are to be read in.
            "Det.limit_type": "max",
            "Det.limit_side_len": LONGEST_SIDE,
            "EngineConfig.onnxruntime.intra_op_num_threads": min(
                THREADS, os.cpu_count() or 1
            ),
            "EngineConfig.onnxruntime.use_dml": card,
        }
    )


def ready() -> bool:
    """Whether the package is there. The first call takes a second, because it loads the models."""
    try:
        with _one_at_a_time:
            _engine()
    except RuntimeError:
        return False
    return True


def _pixels(image: Image.Image):
    """A picture as the engine wants it, with blue before green and red."""
    import numpy as np

    return np.asarray(image.convert("RGB"))[:, :, ::-1].copy()


def read(image: Image.Image) -> list[Word]:
    """Finds the text in a picture and reads it, from the top to the bottom."""
    with _one_at_a_time:
        found = _engine()(_pixels(image), use_det=True, use_rec=True)
    if found.boxes is None or found.txts is None:
        return []
    words = [
        Word(text, *map(float, (*corners.min(axis=0), *corners.max(axis=0))))
        for text, corners in zip(found.txts, found.boxes, strict=True)
    ]
    return sorted(words, key=lambda word: (word.top, word.left))


def lines(images: Sequence[Image.Image]) -> list[str]:
    """Reads pictures that hold one line of text each. It also reads a single digit, which `read` overlooks."""
    texts = []
    for image in images:
        with _one_at_a_time:
            found = _engine()(_pixels(image), use_det=False, use_rec=True)
        texts.append("".join(found.txts or ()).strip())
    return texts


def rows(images: Sequence[Image.Image]) -> list[str]:
    """Reads many pictures like those for `lines`, several at once. A graphics card needs a tenth of the time then.

    One in a hundred is read differently, so the numbers of the exchange are read one after the other, as they were when
    it was tried out in the game.
    """
    engine = _engine()
    if not images or not hasattr(engine, "recognize_txt"):
        return lines(images)
    with _one_at_a_time:
        found = engine.recognize_txt([_pixels(image) for image in images])
    return [text.strip() for text in found.txts]
