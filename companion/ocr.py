"""Reads the text in a part of a picture, and compares what was read. It runs on this computer, and no picture leaves it.

The models of PP-OCRv6 are part of the rapidocr package, so nothing is downloaded when the first text is read.
"""

from __future__ import annotations

import functools
import os
import re
import threading
from collections.abc import Sequence
from os.path import commonprefix
from typing import NamedTuple

from PIL import Image

MISSING = "要先装上认字的组件：.venv/bin/pip install rapidocr onnxruntime"
# The engine makes a longer picture smaller. The game's lines of text need far less.
LONGEST_SIDE = 4000
# Letters that are taken for each other, because they look alike.
LOOK_ALIKE = str.maketrans("l1058", "iiosb")
# So many processor cores work on a picture. The engine would take all of them, and the game needs some too.
THREADS = 4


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


@functools.cache
def _engine():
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
