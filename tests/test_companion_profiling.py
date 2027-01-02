"""Map profiling does not need a game, a display or real time."""

import sys

from companion import profiling


def test_exclusive_intervals():
    times = iter([10, 10.5, 11, 14, 14.75, 16])
    profile = profiling.Profile(lambda: next(times))
    for phase in ("travel", "combat", "travel", "pickup"):
        profile.switch(phase)
    row = profile.result()
    assert row["total_ms"] == 6000
    assert row["phases_ms"]["travel"] == 1250
    assert row["phases_ms"]["combat"] == 3000
    assert row["phases_ms"]["pickup"] == 1250


def test_route_does_not_join_charts():
    profile = profiling.Profile(lambda: 0)
    for x in [0, 0.02, 0, 1, 2, 3, 4]:
        profile.position(x, 0)
    assert profile.distance == 4 and profile.revisited == 0
    profile.position(0, 0)
    assert profile.returning and 2 <= profile.revisited <= 4
    before = profile.revisited
    profile.reset_route()
    profile.position(100, 100)
    profile.position(101, 100)
    assert not profile.returning and profile.distance == 9
    assert profile.revisited == before


def test_report_filters_before_taking_last(tmp_path, monkeypatch, capsys):
    path = tmp_path / "profiles.jsonl"
    monkeypatch.setattr(profiling, "REPORT", path)
    monkeypatch.setattr(sys, "argv", ["profile", "--area", "strand", "--essence", "-n", "1"])
    profiling.main()
    assert "还没有" in capsys.readouterr().out
    for area, released, status, seconds in [
        ("Strand", 6, "完成", 9),
        ("Strand", 5, "完成", 12),
        ("Strand", 4, "中断", 14),
        ("Strand", 0, "完成", 21),
        ("Dunes", 5, "完成", 10),
    ]:
        profile = profiling.Profile(lambda: 0)
        profile.seconds["combat"] = seconds
        profiling.save(path, profile.result(area=area, released=released, status=status))
    with path.open("a", encoding="utf8") as stream:
        stream.write("{")
    profiling.main()
    out = capsys.readouterr().out
    assert "完成 1 次" in out and "中位数 12.0s" in out
    assert "解封 5" in out and "100.0%" in out and "Dunes" not in out
