"""Maps, times and deaths from the game's log, without a game."""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from companion import journal as journal_module
from companion.journal import Journal, News, readable, tier, wild
from companion.log import find_log, log_of
from tests.poe_log import GameLog


@pytest.fixture
def log(tmp_path: Path) -> GameLog:
    return GameLog(tmp_path / "Client.txt")


def read(log: GameLog, *characters: str) -> Journal:
    journal = Journal(":memory:", characters)
    journal.read_log(log.path)
    return journal


def rows(journal: Journal, columns: str, table: str = "runs") -> list[tuple]:
    query = f"SELECT {columns} FROM {table} ORDER BY id"
    return [tuple(row) for row in journal.db.execute(query)]


def test_where_nobody_trades() -> None:
    towns = "HideoutCoastal", "1_2_town", "2_11_endgame_town", "HeistHub", "Delve_Main"
    assert not any(map(wild, ("", *towns)))
    assert all(map(wild, ("1_2_6_1", "MapWorldsFields", "MapSideArea1_3")))


def test_portals_and_side_areas_belong_to_one_map(log: GameLog) -> None:
    log.hideout()
    log.enter("MapWorldsCoralRuins", 1030799913, 10, name="Coral Ruins")
    log.enter("MapSideArea1_3", 77, 98, name="Sunken Shingle")
    log.dies("Exile", 28)
    log.enter("MapWorldsCoralRuins", 1030799913, 10, name="Coral Ruins")
    log.hideout(58)
    log.enter("MapWorldsCoralRuins", 1030799913, 60, name="Coral Ruins")
    log.hideout(38)
    journal = read(log)
    # 100 s, 40 s in the side area, 60 s, then 40 s after a minute in the hideout.
    assert rows(journal, "kind, area_name, level, seconds, entries, deaths") == [
        ("map", "Coral Ruins", 83, 240, 2, 1)
    ]
    assert rows(journal, "character, area_name, run_id", "deaths") == [
        ("Exile", "Sunken Shingle", 1)
    ]


def test_the_tier_of_the_last_map(log: GameLog) -> None:
    log.hideout()
    assert read(log).last_tier() == 0
    log.enter("MapWorldsStrand", 5, 60, 73, name="Strand")
    log.hideout(30)
    assert read(log).last_tier() == 6
    # A campaign area is no map, and what is above the maps says nothing about them.
    log.enter("1_1_2", 6, 60, 2, name="The Coast")
    assert read(log).last_tier() == 6
    log.enter("MapWorldsSanctuary", 7, 60, 85, name="Sanctuary")
    assert read(log).last_tier() == 0


def test_a_portal_can_lead_back_into_the_side_area(log: GameLog) -> None:
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.enter("AbyssLeague2", 6, 60, name="Abyssal Depths")
    log.hideout(30)
    log.enter("AbyssLeague2", 6, 30, name="Abyssal Depths")
    log.enter("MapWorldsDunes", 5, 30, name="Dunes")
    log.hideout(30)
    assert rows(read(log), "area_name, entries") == [("Dunes", 2)]


def test_the_same_map_with_another_seed_is_another_run(log: GameLog) -> None:
    for seed in (11, 12, 13):
        log.enter("MapWorldsDunes", seed, 60, name="Dunes")
        log.hideout(120)
    journal = read(log)
    assert rows(journal, "area_name, entries") == [("Dunes", 1)] * 3
    assert journal.record(journal.run(3)) == (2, 0)


def test_only_maps_count_as_maps(log: GameLog) -> None:
    log.enter("1_1_2", 9, name="The Coast", level=2)
    log.enter("1_1_town", 1, 60, name="Lioneye's Watch", level=1)
    # A league town this program has never heard of, known by its fixed layout.
    log.enter("NewLeagueVillage", 1, 60, level=68)
    log.enter("HeistHub", 1, 60, level=68)
    log.enter("HeistDungeon1", 21, 60, level=83)
    log.hideout(60)
    log.enter("MapWorldsShapersRealm", 22, 60, level=84)
    log.hideout(60)
    log.enter("MapWorldsMinotaur", 23, 60, level=83)
    assert rows(read(log), "kind, area_id") == [
        ("other", "HeistDungeon1"),
        ("other", "MapWorldsShapersRealm"),
        ("map", "MapWorldsMinotaur"),
    ]


def test_the_deaths_of_other_players_do_not_count(log: GameLog) -> None:
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.line(": Friend has joined the area.", 5)
    log.dies("Friend", 10)
    log.dies("Exile", 10)
    assert rows(read(log), "deaths") == [(1,)]
    # In someone else's map the others were there first, and only the player's own name helps.
    log.dies("Stranger", 10)
    assert rows(read(log), "deaths") == [(2,)]
    assert rows(read(log, "exile"), "deaths") == [(1,)]
    assert rows(read(log, "Exile"), "character", "deaths") == [("Exile",)]


def test_visitors_are_forgotten_with_the_area(log: GameLog) -> None:
    log.hideout()
    log.line(": Buyer has joined the area.", 5)
    log.enter("MapWorldsDunes", 5, 5, name="Dunes")
    assert read(log).state.others == []


def test_other_sentences_about_the_player_are_not_deaths(log: GameLog) -> None:
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.line(": Exile has left the party.", 5)
    log.line(": Exile (Necromancer) is now level 92", 5)
    assert rows(read(log, "Exile"), "deaths") == [(0,)]


@pytest.mark.parametrize(
    "message",
    [
        '#Troll: [DEBUG Client 1] Generating level 83 area "MapWorldsPit" with seed 4',
        "@From Troll: : Exile has been slain.",
        "Troll: Exile has been slain.",
        "$Troll: Connected to x.login.pathofexile.com in 1ms.",
        "%Troll: ***** LOG FILE OPENING *****",
    ],
)
def test_nothing_a_player_writes_is_taken_for_the_game(
    log: GameLog, message: str
) -> None:
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.line(message, 30)
    log.hideout(30)
    assert rows(read(log), "area_name, seconds, deaths") == [("Dunes", 62, 0)]


def test_a_line_is_read_once_it_is_whole(log: GameLog) -> None:
    journal = Journal(":memory:")
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.raw("2026/12/20 20:01:00 1 2 [INFO Client 3] : Exile has be")
    assert journal.read_log(log.path) == News(runs=[1])
    log.raw("en slain.\r\n")
    assert journal.read_log(log.path) == News(deaths=1)
    assert journal.read_log(log.path) == News()


def test_a_restart_goes_on_where_the_last_one_stopped(
    log: GameLog, tmp_path: Path
) -> None:
    database = tmp_path / "data" / "poe1.sqlite3"
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.line(": Friend has joined the area.", 8)
    first = Journal(database)
    first.read_log(log.path)
    first.close()
    log.dies("Friend", 10)
    log.dies("Exile", 10)
    log.hideout(30)
    second = Journal(database)
    assert second.read_log(log.path) == News(deaths=1)
    assert rows(second, "seconds, entries, deaths") == [(60, 1, 1)]


def test_a_deleted_log_starts_over(log: GameLog) -> None:
    journal = Journal(":memory:")
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.hideout(58)
    journal.read_log(log.path)
    log.path.unlink()
    new = GameLog(log.path, log.now + timedelta(days=1))
    new.enter("MapWorldsPit", 6, name="Pit")
    new.hideout(58)
    new.line(": filler, so that the new log is longer than the old one" + "." * 999)
    journal.read_log(log.path)
    assert rows(journal, "area_name, seconds") == [("Dunes", 60), ("Pit", 60)]


def test_a_log_whose_beginning_was_cut_off_counts_nothing_twice(log: GameLog) -> None:
    journal = Journal(":memory:")
    for seed in (5, 6):
        log.enter("MapWorldsDunes", seed, 60, name="Dunes")
        log.dies("Exile", 10)
        log.hideout(48)
    journal.read_log(log.path)
    before = rows(journal, "seconds, entries, deaths")
    lines = log.path.read_bytes().splitlines(keepends=True)
    log.path.write_bytes(b"".join(lines[3:]))
    journal.read_log(log.path)
    assert rows(journal, "seconds, entries, deaths") == before == [(60, 1, 1)] * 2
    log.enter("MapWorldsDunes", 7, 60, name="Dunes")
    assert journal.read_log(log.path) == News(runs=[3])


def test_two_processes_count_a_death_once(log: GameLog, tmp_path: Path) -> None:
    log.enter("MapWorldsDunes", 5, name="Dunes")
    companion, report = (Journal(tmp_path / "poe1.sqlite3") for _ in range(2))
    companion.read_log(log.path)
    report.read_log(log.path)
    log.dies("Exile", 10)
    log.enter("MapWorldsPit", 6, 10, name="Pit")
    assert report.read_log(log.path) == News(runs=[2], deaths=1)
    assert companion.read_log(log.path) == News()
    log.dies("Exile", 10)
    assert companion.read_log(log.path) == News(deaths=1)
    assert rows(report, "area_name, deaths") == [("Dunes", 1), ("Pit", 1)]


def test_the_time_after_a_crash_does_not_count(log: GameLog) -> None:
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.line("#Someone: hello", 58)
    log.open_client(after=5 * 3600)
    log.line("Async connecting to lon01.login.pathofexile.com:20481", 5)
    log.hideout(20)
    journal = read(log)
    assert rows(journal, "seconds") == [(60,)]
    assert journal.situation(log.now).startswith("玩家在 Elegant Hideout，不在图里。")


def test_logging_out_ends_the_time_in_a_map(log: GameLog) -> None:
    log.enter("MapWorldsDunes", 5, name="Dunes")
    log.line("Connected to lon01.login.pathofexile.com in 63ms.", 58)
    journal = read(log)
    assert rows(journal, "seconds") == [(60,)]
    assert "不在游戏里" in journal.situation(log.now)


def test_a_client_in_another_language_needs_the_characters_name(log: GameLog) -> None:
    log.enter("MapWorldsCoralRuins", 5)
    log.line("：你已進入珊瑚廢墟。", 2)
    log.line(": 你已進入珊瑚廢墟。")
    log.line(": Exile (死靈師) 現在是等級 92", 5)
    log.line(": Exile_Two 已被擊敗。", 5)
    log.line(": Friend 已被擊敗。", 5)
    log.line("xxExile: [笑] : 你好", 5)
    log.line(": Exile 已被擊敗。", 5)
    log.line(": Exileは倒された。", 5)
    assert rows(read(log), "area_name, deaths") == [("Coral Ruins", 0)]
    assert rows(read(log, "Exile"), "area_name, deaths") == [("Coral Ruins", 2)]


def test_a_failed_reading_saves_nothing_and_can_be_repeated(
    log: GameLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = Journal(":memory:")
    log.enter("MapWorldsDunes", 5, name="Dunes")
    journal.read_log(log.path)
    log.dies("Exile", 10)
    log.enter("MapWorldsPit", 6, 10, name="Pit")
    log.dies("Exile", 10)
    with monkeypatch.context() as patch:
        real = Journal._enter
        patch.setattr(
            Journal, "_enter", lambda *a: real(*a) or (_ for _ in ()).throw(OSError)
        )
        with pytest.raises(OSError):
            journal.read_log(log.path)
    assert rows(journal, "area_name, deaths") == [("Dunes", 0)]
    assert journal.read_log(log.path) == News(runs=[2], deaths=2)
    assert rows(journal, "area_name, deaths") == [("Dunes", 1), ("Pit", 1)]


def test_a_long_log_is_read_in_blocks(
    log: GameLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    for seed in range(2, 42):
        log.enter("MapWorldsDunes", seed, 60, name="Dunes")
        log.hideout(58)
    whole = rows(read(log), "started_at, seconds, entries")
    monkeypatch.setattr(journal_module, "BLOCK_BYTES", 100)
    assert rows(read(log), "started_at, seconds, entries") == whole
    assert len(whole) == 40


def test_a_session_ends_with_a_long_break(log: GameLog) -> None:
    log.enter("MapWorldsPit", 2, name="Pit")
    log.dies("Exile", 10)
    log.hideout(48)
    log.enter("MapWorldsPit", 3, 4 * 3600, name="Pit")
    log.hideout(58)
    # Dinner, and then past midnight.
    log.enter("MapWorldsPit", 4, 2 * 3600, name="Pit")
    log.hideout(118)
    journal = read(log)
    assert [run["id"] for run in journal.session()] == [2, 3]
    assert journal.session(log.now + timedelta(hours=4)) == []
    assert journal.situation(log.now) == (
        "玩家在 Elegant Hideout，不在图里。\n"
        "这次上线：从 00:01 到现在 02:04，第 2 张图，共死 0 次。\n"
        "打完的平均每张 1 分 30 秒。从最近的往前：Pit 用时 2 分 0 秒、死 0 次；Pit 用时 1 分 0 秒、死 0 次。"
    )


def test_the_situation_inside_a_map(log: GameLog) -> None:
    log.enter("MapWorldsPit", 2, name="Pit")
    log.dies("Exile", 10)
    log.hideout(48)
    log.enter("MapWorldsPit", 3, 60, name="Pit")
    log.dies("Exile", 28)
    log.enter("MapSideArea2_1", 4, 30, name="Shifting Sands")
    journal = read(log)
    assert journal.situation(log.now + timedelta(seconds=30)) == (
        "玩家在 Pit（T16）的侧区 Shifting Sands，第 1 次进，已打 1 分 32 秒，这张图里死了 1 次。\n"
        "以前打过这张图 1 次，死 1 次。\n"
        "这次上线：从 20:00 到现在 20:03，第 2 张图，共死 2 次。\n"
        "打完的平均每张 1 分 0 秒。从最近的往前：Pit 用时 1 分 0 秒、死 1 次。"
    )


def test_only_the_latest_maps_are_told_one_by_one(log: GameLog) -> None:
    for seed in range(2, 9):
        log.enter(f"MapWorldsArea{seed}", seed, 10, name=f"Area {seed}")
        log.hideout(58)
    told = read(log).situation(log.now).splitlines()[-1]
    names = [f"Area {seed} " for seed in range(2, 9)]
    assert [name for name in names if name in told] == names[2:]
    assert told.index("Area 8") < told.index("Area 4")


def test_an_old_record_is_left_out(log: GameLog) -> None:
    log.enter("MapWorldsPit", 2, name="Pit")
    log.dies("Exile", 10)
    log.hideout(48)
    log.enter("MapWorldsPit", 3, 200 * 24 * 3600, name="Pit")
    journal = read(log)
    assert journal.record(journal.run(2)) == (0, 0)


@pytest.mark.parametrize(
    ("level", "name"), [(67, "67 级"), (68, "T1"), (83, "T16"), (84, "84 级")]
)
def test_a_map_is_called_by_its_tier(level: int, name: str) -> None:
    assert tier(level) == name


@pytest.mark.parametrize(
    ("area_id", "name"),
    [
        ("MapWorldsCoralRuins", "Coral Ruins"),
        ("MapWorldsRacecourse_", "Racecourse"),
        ("3_ProphecyBoss", "Prophecy Boss"),
        ("1_1_2", "1_1_2"),
    ],
)
def test_an_area_has_a_name_before_the_game_says_it(area_id: str, name: str) -> None:
    assert readable(area_id) == name


def test_the_log_is_the_one_the_game_wrote_to_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert find_log("") is None
    support = tmp_path / "Library/Application Support"
    logs = [
        tmp_path / "Library/Caches/com.GGG.PathOfExile/Logs/Client.txt",
        support / "Steam/steamapps/common/Path of Exile/logs/Client.txt",
    ]
    for age, path in zip((100, 5), logs, strict=True):
        path.parent.mkdir(parents=True)
        path.touch()
        at = datetime(2026, 12, 20).timestamp() - age
        os.utime(path, (at, at))
    assert find_log("") == logs[1]
    assert find_log(str(logs[0])) == logs[0]
    assert find_log(str(tmp_path / "missing.txt")) is None


@pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof is not there")
def test_the_system_knows_the_log_of_a_game_that_is_installed_elsewhere(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "Path of Exile" / "logs"
    folder.mkdir(parents=True)
    log, latest = folder / "Client.txt", folder / "LatestClient.txt"
    (folder / "KoreanClient.txt").touch()
    with open(folder / "KoreanClient.txt"):
        assert log_of(os.getpid()) is None
    latest.touch()
    with open(latest):
        assert log_of(os.getpid()) == latest
        # The one that goes back further is beside it.
        log.touch()
        assert log_of(os.getpid()) == log
    with open(log):
        assert log_of(os.getpid()) == log
    assert log_of(os.getpid()) is None


def test_a_mac_without_an_answer_is_no_mistake(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args, **options):
        raise trouble

    monkeypatch.setattr(subprocess, "run", broken)
    for trouble in (FileNotFoundError(), subprocess.TimeoutExpired("lsof", 10)):
        assert log_of(1) is None
