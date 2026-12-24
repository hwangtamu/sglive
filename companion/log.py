"""Path of Exile 1's own log, Client.txt: where it is, and the few lines of it that matter here."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# 2026/06/04 10:40:48 76768828 2caa233f [DEBUG Client 29396] Generating level 83 area "MapWorldsDunes" with seed 3720906296
# 2026/06/04 10:50:29 77350296 3ef23347 [INFO Client 29396] : Name has been slain.
LINE = re.compile(r"(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d) .*?\[[A-Z]+ [^\]]*\] (.*)")
# This line is English in every client language, and the game writes it again on every return to the same area.
GENERATING = re.compile(r'Generating level (\d+) area "([^"]+)" with seed (\d+)')
LOGIN = re.compile(r"(?:async )?connect\w* to \S+\.login\.pathofexile\.com", re.I)
OPENING = "LOG FILE OPENING"
# A log grows to hundreds of megabytes; only lines with one of these are worth a regular expression.
MARKS = (
    b"Generating level ",
    b"] : ",
    b".login.pathofexile.com",
    OPENING.encode(),
)


@dataclass(frozen=True)
class Entered:
    """The game loaded an area. The same area ID and seed again is the same instance."""

    at: datetime
    area_id: str
    level: int
    seed: int


@dataclass(frozen=True)
class Said:
    """A sentence of the game itself, in the client's language. What players write never starts with a colon."""

    at: datetime
    text: str


@dataclass(frozen=True)
class Closed:
    """The player is in no area: at the login screen, or, with no time, in a client that was started anew."""

    at: datetime | None


def read_event(line: bytes) -> Entered | Said | Closed | None:
    if not any(mark in line for mark in MARKS):
        return None
    text = line.decode("utf-8", "replace").rstrip()
    match = LINE.match(text)
    if match is None:
        return Closed(None) if text.endswith(f"{OPENING} *****") else None
    at, message = datetime.fromisoformat(match[1].replace("/", "-")), match[2]
    if message.startswith(": "):
        return Said(at, message[2:])
    if area := GENERATING.match(message):
        return Entered(at, area[2], int(area[1]), int(area[3]))
    return Closed(at) if LOGIN.match(message) else None


def line_time(line: bytes) -> str | None:
    """The time a line starts with, as the journal writes times; None for the rest of a message of several lines."""
    if line[4:5] == b"/" and line[:2] == b"20" and line[13:14] == b":":
        return line[:19].decode("ascii", "replace").replace("/", "-")
    return None


def default_logs() -> list[Path]:
    library = Path.home() / "Library"
    return [
        library / "Caches/com.GGG.PathOfExile/Logs/Client.txt",
        library / "Application Support/Path of Exile/Cache/Logs/Client.txt",
    ]


def find_log(configured: str) -> Path | None:
    """The configured log, or the one the game wrote to last; None while there is no such file."""
    paths = [Path(configured).expanduser()] if configured else default_logs()
    found = [path for path in paths if path.is_file()]
    return max(found, key=lambda path: path.stat().st_mtime, default=None)


def read_lines(path: Path, position: int, limit: int) -> tuple[list[bytes], int]:
    """Whole lines from position on, about limit bytes of them, and where the next one starts."""
    with open(path, "rb") as file:
        file.seek(position)
        lines = file.readlines(limit)
    if lines and not lines[-1].endswith(b"\n"):
        # The game is still writing this one.
        lines.pop()
    return lines, position + sum(map(len, lines))
