"""Which one reads the screen, the processor or the graphics card."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from companion import ocr

np = pytest.importorskip("numpy")

SCREEN, PLATE = (np.zeros((*size, 3), np.uint8) for size in ((1080, 1920), (60, 400)))


class Clock:
    """The time passes only while something is read, or when a test says so."""

    now = 0.0

    def __call__(self) -> float:
        return self.now


class Engine:
    def __init__(self, clock: Clock, seconds: float) -> None:
        self.clock, self.seconds, self.reads = clock, seconds, 0

    def __call__(self, pixels, **how):
        self.clock.now += self.seconds
        self.reads += 1
        return self


@pytest.fixture
def read(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Reads some screens, and says which of the two has done so."""
    clock, told = Clock(), []
    monkeypatch.setattr(
        ocr, "time", SimpleNamespace(monotonic=clock, perf_counter=clock)
    )
    monkeypatch.setattr(ocr, "tell", told.append)
    card, usual = Engine(clock, 0.1), Engine(clock, 0.3)
    reader = ocr._Quicker(card, usual, 0.1, 0.3)

    def some(times: int, pixels=SCREEN) -> str:
        who = [reader(pixels, use_det=True) for _ in range(times)]
        if reader.trial:
            reader.trial.join()
        return "".join("c" if one is card else "p" for one in who)

    return SimpleNamespace(some=some, card=card, usual=usual, clock=clock, told=told)


def test_the_quicker_one_reads(read) -> None:
    assert read.some(9) == "c" * 9 and not read.usual.reads
    # Once in a while everything takes longer.
    for seconds in (0.9, 0.1) * 4:
        read.card.seconds = seconds
        assert read.some(2) == "cc"
    assert not read.usual.reads and not read.told


def test_the_processor_reads_while_the_card_is_slow(read) -> None:
    read.card.seconds = 0.9
    # Something small says little about that.
    assert read.some(9, PLATE) == "c" * 9
    assert read.some(5) == "cccpp"
    (text,) = read.told
    assert "0.90" in text and "0.30" in text
    # The card is tried again after a while, beside the reading, and then after twice that time.
    for wait in (60, 120, 240, 480, 600, 600):
        before = read.card.reads
        read.clock.now += wait - 10
        assert read.some(2) == "pp" and read.card.reads == before
        read.clock.now += 10
        assert read.some(2) == "pp" and read.card.reads == before + 2
    read.card.seconds = 0.1
    read.clock.now += 700
    assert read.some(1) == "p"
    assert read.some(9) == "c" * 9 and len(read.told) == 2


def test_a_slow_card_is_still_better_than_a_slower_processor(read) -> None:
    """Everything can get slower, for example when the game loads an area."""
    read.card.seconds, read.usual.seconds = 0.6, 1.2
    assert read.some(9) == "c" * 9
    assert read.usual.reads == 1 and not read.told


def test_the_card_that_fails_when_it_is_tried_again_stays_out(read) -> None:
    read.card.seconds = 0.9
    read.some(3)
    # It raises an error now.
    read.card.clock = None
    read.clock.now += 70
    assert read.some(3) == "ppp"


@pytest.mark.parametrize(
    "card, reads", [(0.1, "card"), (0.5, "usual"), (None, "usual")]
)
def test_what_reads_first(
    card: float | None, reads: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    engines = {True: Engine(clock, card or 0), False: Engine(clock, 0.3)}
    monkeypatch.setattr(ocr, "_made", lambda card=False: engines[card])
    monkeypatch.setattr(ocr, "_has_card", lambda: card is not None)
    monkeypatch.setattr(ocr, "_seconds", lambda engine: engine.seconds)
    monkeypatch.setattr(ocr, "speed", "")
    ocr._engine.cache_clear()
    try:
        found = ocr._engine()(SCREEN, use_det=True)
        assert found is engines[reads == "card"]
        assert bool(ocr.speed) == (card is not None)
    finally:
        ocr._engine.cache_clear()
