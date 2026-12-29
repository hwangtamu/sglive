"""The player's own record in SQLite: the maps run, the time they took, the deaths in them and the questions asked."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from companion.log import Closed, Entered, Said, line_time, read_event, read_lines

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,                 -- map, or other: a boss arena, a heist, a delve
    area_id TEXT NOT NULL,
    area_name TEXT NOT NULL,
    level INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    last_at TEXT NOT NULL,              -- when the player was last in it
    seconds REAL NOT NULL DEFAULT 0,    -- time inside, with side areas, without the hideout
    entries INTEGER NOT NULL DEFAULT 1,
    deaths INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS runs_by_time ON runs (started_at);
CREATE INDEX IF NOT EXISTS runs_by_area ON runs (area_id, started_at);
CREATE TABLE IF NOT EXISTS instances (
    area_id TEXT NOT NULL,
    seed INTEGER NOT NULL,
    run_id INTEGER NOT NULL REFERENCES runs (id),
    PRIMARY KEY (area_id, seed)
);
CREATE TABLE IF NOT EXISTS deaths (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    character TEXT NOT NULL,
    area_id TEXT NOT NULL,
    area_name TEXT NOT NULL,
    run_id INTEGER REFERENCES runs (id)
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    run_id INTEGER REFERENCES runs (id),
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    status TEXT NOT NULL,               -- answered, interrupted, unheard or failed
    picture INTEGER NOT NULL,           -- whether the model saw the game
    heard_ms REAL,                      -- from the release of the key to the transcript
    first_ms REAL                       -- from the release of the key to the first sentence
);
CREATE TABLE IF NOT EXISTS logs (
    path TEXT PRIMARY KEY,
    first_line TEXT NOT NULL,           -- a hash, which tells a new log from the one read so far
    position INTEGER NOT NULL,
    state TEXT NOT NULL
);
"""

ENTERED = re.compile(r"You have entered (.+)\.")
JOINED = re.compile(r"(\S+) has joined the area")
SLAIN = re.compile(r"(\S+) has been slain\.")

# The arenas of the pinnacle bosses are named like maps.
MAP = re.compile(
    r"MapWorlds(?!ShapersRealm|ElderArena|PrimordialBoss|UltimatumBossArena)"
)
TOWN = re.compile(r"Hideout|HeistHub|.*([Tt]own|_Hub)$")
CAMPAIGN = re.compile(r"\d+_\d+_")
# Areas whose layout never changes, such as a hideout or a league's own town, are made with this seed.
FIXED_SEED = 1

# An instance is gone long before this; the same area and seed later is a new run.
REENTRY = timedelta(hours=1)
# A longer break starts a new session, so one that runs past midnight stays whole.
SESSION_GAP = timedelta(hours=3)
# About one league: a record from an older character says little about the present one.
RECORD_AGE = timedelta(days=120)
# How many finished maps the model is told of one by one.
LATEST_MAPS = 5
BLOCK_BYTES = 8 << 20
FIRST_LINE_BYTES = 4096


@dataclass
class State:
    """Where the player is. It is saved with the position in the log, so that a restart goes on from there."""

    area_id: str = ""
    # As the game says it: empty until then, and always empty when the client is not in English.
    area_name: str = ""
    level: int = 0
    since: str = ""
    run_id: int | None = None
    last_line_at: str = ""
    # Lines up to here were taken in from an earlier log with the same path.
    seen_until: str = ""
    # Players who came into this area after the player did.
    others: list[str] = field(default_factory=list)


@dataclass
class Question:
    """One press of the key. It is interrupted until something else becomes of it."""

    at: datetime
    question: str = ""
    answer: str = ""
    status: str = "interrupted"
    picture: bool = False
    heard_ms: float | None = None
    first_ms: float | None = None


@dataclass
class News:
    """What a reading of the log added."""

    runs: list[int] = field(default_factory=list)
    deaths: int = 0


def kind_of(area: Entered) -> str | None:
    """What a run of this area is, or None for a place that is not run, such as a hideout."""
    if MAP.match(area.area_id):
        return "map"
    if (
        TOWN.match(area.area_id)
        or CAMPAIGN.match(area.area_id)
        or area.seed == FIXED_SEED
    ):
        return None
    return "other"


def wild(area_id: str) -> bool:
    """Whether an area is a map, or a part of the campaign outside of its towns. Nobody trades there, and nothing can be
    stored."""
    campaign = CAMPAIGN.match(area_id) and not TOWN.match(area_id)
    return area_id.startswith("Map") or bool(campaign)


def readable(area_id: str) -> str:
    """A name for an area the game has not named: MapWorldsCoralRuins is Coral Ruins."""
    words = re.findall(
        r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", area_id.removeprefix("MapWorlds")
    )
    return " ".join(words) or area_id


def tier(level: int) -> str:
    """A map's tier, which is what players call it by. Above tier 16 the level no longer tells."""
    return f"T{level - 67}" if 68 <= level <= 83 else f"{level} 级"


def duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分"
    return f"{minutes} 分 {rest} 秒" if minutes else f"{rest} 秒"


def between(start: str, end: str) -> float:
    """Seconds from start to end. The log is in local time, which can jump back."""
    elapsed = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    return max(0.0, elapsed.total_seconds())


class Journal:
    def __init__(self, path: Path | str, characters: Sequence[str] = ()) -> None:
        self.characters = {name.casefold(): name for name in characters}
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.log = ""
        self._load(None)

    def close(self) -> None:
        self.db.close()

    def read_log(self, path: Path) -> News:
        """Takes in what the game has written since the last call, in this process or an earlier one."""
        news = News()
        while self._read_block(path, news):
            pass
        return news

    def catch_up(self, path: Path) -> bool:
        """Takes in the next part of a log that nobody waits for. False when there is no more."""
        return self._read_block(path, News())

    def _read_block(self, path: Path, news: News) -> bool:
        """Takes in the next lines of the log. False when there are none yet."""
        if str(path) != self.log:
            self._load(path)
        size = path.stat().st_size
        if size == self.position:
            return False
        with open(path, "rb") as file:
            start = file.readline(FIRST_LINE_BYTES)
        if not start.endswith(b"\n") and len(start) < FIRST_LINE_BYTES:
            return False
        first_line = hashlib.sha1(start).hexdigest()
        if first_line != self.first_line or size < self.position:
            # Another log: it is the first time, or the player deleted the old one or cut its beginning off.
            self.first_line, self.position = first_line, 0
            self.state = State(seen_until=self.state.last_line_at)
        lines, position = read_lines(path, self.position, BLOCK_BYTES)
        if not lines:
            return False
        try:
            # The runs and the position they were read up to are saved together or not at all.
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if self._saved(self.log) != self.saved:
                    # Another process has read on, such as a report while the companion runs.
                    self._load(path)
                    return True
                for line in lines:
                    self._take(line, news)
                row = self.log, first_line, position, json.dumps(asdict(self.state))
                self.db.execute("REPLACE INTO logs VALUES (?, ?, ?, ?)", row)
            self.position, self.saved = position, row
            return True
        except BaseException:
            self._load(path)
            raise

    def _saved(self, log: str) -> tuple | None:
        row = self.db.execute("SELECT * FROM logs WHERE path = ?", (log,)).fetchone()
        return tuple(row) if row else None

    def _load(self, path: Path | None) -> None:
        self.log = str(path or "")
        self.saved = self._saved(self.log)
        _, self.first_line, self.position, state = self.saved or ("", "", 0, "{}")
        self.state = State(**json.loads(state))

    def _take(self, line: bytes, news: News) -> None:
        at = line_time(line)
        if at and at <= self.state.seen_until:
            return
        event = read_event(line)
        if isinstance(event, Entered):
            self._enter(event, news)
        elif isinstance(event, Said):
            self._hear(event, news)
        elif isinstance(event, Closed):
            # A client that was closed in a map says nothing of it; its last line is the latest sign of the player.
            self._leave(str(event.at) if event.at else self.state.last_line_at)
            self.state.area_id, self.state.area_name, self.state.level = "", "", 0
        self.state.last_line_at = at or self.state.last_line_at

    def _enter(self, area: Entered, news: News) -> None:
        state, at = self.state, str(area.at)
        came_from = state.run_id
        self._leave(at)
        state.area_id, state.area_name, state.level = area.area_id, "", area.level
        state.since, state.others = at, []
        kind = kind_of(area)
        if kind is None:
            return
        known = self.db.execute(
            "SELECT run_id FROM instances JOIN runs ON runs.id = run_id "
            "WHERE instances.area_id = ? AND seed = ? AND last_at >= ?",
            (area.area_id, area.seed, str(area.at - REENTRY)),
        ).fetchone()
        if known:
            state.run_id = known["run_id"]
            if state.run_id != came_from:
                self.db.execute(
                    "UPDATE runs SET entries = entries + 1 WHERE id = ?",
                    (state.run_id,),
                )
            return
        if kind == "other" and came_from is not None:
            # Entered from inside a run and not from the hideout: a side area, whatever the league calls it.
            state.run_id = came_from
        else:
            state.run_id = self.db.execute(
                "INSERT INTO runs (kind, area_id, area_name, level, started_at, last_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (kind, area.area_id, self.name_of(area.area_id), area.level, at, at),
            ).lastrowid
            news.runs.append(state.run_id)
        self.db.execute(
            "REPLACE INTO instances VALUES (?, ?, ?)",
            (area.area_id, area.seed, state.run_id),
        )

    def _leave(self, at: str) -> None:
        if self.state.run_id is not None:
            self.db.execute(
                "UPDATE runs SET seconds = seconds + ?, last_at = ? WHERE id = ?",
                (between(self.state.since, at), at, self.state.run_id),
            )
            self.state.run_id = None

    def _hear(self, said: Said, news: News) -> None:
        state = self.state
        if match := ENTERED.fullmatch(said.text):
            state.area_name = match[1]
            self.db.execute(
                "UPDATE runs SET area_name = ? WHERE id = ? AND area_id = ?",
                (state.area_name, state.run_id, state.area_id),
            )
        elif match := JOINED.match(said.text):
            state.others.append(match[1])
        elif character := self._own_death(said.text):
            news.deaths += 1
            name = state.area_name or self.name_of(state.area_id)
            self.db.execute(
                "INSERT INTO deaths (at, character, area_id, area_name, run_id) VALUES (?, ?, ?, ?, ?)",
                (str(said.at), character, state.area_id, name, state.run_id),
            )
            self.db.execute(
                "UPDATE runs SET deaths = deaths + 1 WHERE id = ?", (state.run_id,)
            )

    def _own_death(self, text: str) -> str | None:
        """The player's character that this sentence says has died."""
        if match := SLAIN.fullmatch(text):
            name = match[1]
            if self.characters:
                return self.characters.get(name.casefold())
            return None if name in self.state.others else name
        if self.state.area_name:
            return None
        # The client is not in English, or it would have named the area. Two of its sentences start with the player's
        # own name: this one, and the one about a new level, which puts the class in brackets behind the name.
        for folded, name in self.characters.items():
            rest = text[len(name) :]
            if text[: len(name)].casefold() == folded and not re.match(
                r"[A-Za-z0-9_]|\s*[(（]", rest
            ):
                return name
        return None

    def name_of(self, area_id: str) -> str:
        """What the game called this area the last time."""
        named = self.db.execute(
            "SELECT area_name FROM runs WHERE area_id = ? ORDER BY started_at DESC LIMIT 1",
            (area_id,),
        ).fetchone()
        return named["area_name"] if named else readable(area_id)

    def run(self, run_id: int) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()

    def last_tier(self) -> int:
        """The tier of the map that was run last. 0 if there was none, or if its level does not tell."""
        run = self.db.execute(
            "SELECT level FROM runs WHERE kind = 'map' ORDER BY started_at DESC, id DESC"
        ).fetchone()
        return run["level"] - 67 if run and 68 <= run["level"] <= 83 else 0

    def session(self, now: datetime | None = None) -> list[sqlite3.Row]:
        """The runs since the last long break, oldest first: none when that break lasts until now."""
        runs: list[sqlite3.Row] = []
        next_start = str(now) if now else ""
        for run in self.db.execute(
            "SELECT * FROM runs ORDER BY started_at DESC, id DESC"
        ):
            if (
                next_start
                and between(run["last_at"], next_start) > SESSION_GAP.total_seconds()
            ):
                break
            runs.append(run)
            next_start = run["started_at"]
        return runs[::-1]

    def record(self, run: sqlite3.Row) -> tuple[int, int]:
        """How often the player ran this map before this run, and the deaths in it."""
        oldest = datetime.fromisoformat(run["started_at"]) - RECORD_AGE
        return tuple(
            self.db.execute(
                "SELECT count(*), coalesce(sum(deaths), 0) FROM runs "
                "WHERE area_id = ? AND started_at < ? AND started_at >= ?",
                (run["area_id"], run["started_at"], str(oldest)),
            ).fetchone()
        )

    def situation(self, now: datetime) -> str:
        """What the log says of the player right now. The numbers are counted here so that no model has to."""
        state, lines = self.state, []
        session = self.session(now)
        maps = [run for run in session if run["kind"] == "map"]
        finished = [run for run in maps if run["id"] != state.run_id]
        if not state.area_id:
            lines.append("玩家不在游戏里，或日志里还没有位置。")
        elif state.run_id is None:
            name = state.area_name or self.name_of(state.area_id)
            lines.append(f"玩家在 {name}，不在图里。")
        else:
            run = self.run(state.run_id)
            inside = run["seconds"] + between(state.since, str(now))
            place = f"玩家在 {run['area_name']}（{tier(run['level'])}）"
            if state.area_id != run["area_id"]:
                place += f"的侧区 {state.area_name or readable(state.area_id)}"
            lines.append(
                f"{place}，第 {run['entries']} 次进，已打 {duration(inside)}，这张图里死了 {run['deaths']} 次。"
            )
            times, deaths = self.record(run)
            if times:
                lines.append(f"以前打过这张图 {times} 次，死 {deaths} 次。")
        if maps:
            total = sum(run["deaths"] for run in maps)
            lines.append(
                f"这次上线：从 {session[0]['started_at'][11:16]} 到现在 {now:%H:%M}，"
                f"第 {len(maps)} 张图，共死 {total} 次。"
            )
        if finished:
            average = sum(run["seconds"] for run in finished) / len(finished)
            latest = "；".join(
                f"{run['area_name']} 用时 {duration(run['seconds'])}、死 {run['deaths']} 次"
                for run in finished[: -LATEST_MAPS - 1 : -1]
            )
            lines.append(
                f"打完的平均每张 {duration(average)}。从最近的往前：{latest}。"
            )
        return "\n".join(lines)

    def add_question(self, question: Question) -> None:
        values = asdict(question) | {
            "at": str(question.at.replace(microsecond=0)),
            "run_id": self.state.run_id,
        }
        names = ", ".join(values)
        with self.db:
            self.db.execute(
                f"INSERT INTO questions ({names}) VALUES ({', '.join('?' * len(values))})",
                tuple(values.values()),
            )
