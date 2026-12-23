"""The last session in numbers, to compare with what the player counted."""

from __future__ import annotations

import collections
import statistics

from companion.journal import Journal, duration, tier


def report(journal: Journal) -> str:
    session = journal.session()
    if not session:
        return "日志里还没有任何一张图。"
    maps = [run for run in session if run["kind"] == "map"]
    others = [run for run in session if run["kind"] != "map"]
    since = session[0]["started_at"]
    lines = [f"最近一次上线：{since} 到 {session[-1]['last_at']}"]
    for number, run in enumerate(maps, 1):
        lines.append(
            f"{number:4}  {run['started_at'][11:16]}  {tier(run['level']):>4}  "
            f"{duration(run['seconds'])}  死 {run['deaths']}  {run['area_name']}"
        )
    if maps:
        average = statistics.mean(run["seconds"] for run in maps)
        deaths = sum(run["deaths"] for run in maps)
        lines.append(
            f"共 {len(maps)} 张图，死 {deaths} 次，平均每张 {duration(average)}"
        )
    if others:
        counted = collections.Counter(run["area_name"] for run in others)
        lines.append(
            "不算图的：" + "，".join(f"{name} {n} 次" for name, n in counted.items())
        )
    dead = dict(
        journal.db.execute(
            "SELECT character, count(*) FROM deaths WHERE at >= ? GROUP BY character",
            (since,),
        ).fetchall()
    )
    if dead:
        lines.append(
            "死亡按角色：" + "，".join(f"{name} {n} 次" for name, n in dead.items())
        )
        if not journal.characters:
            lines.append(
                "如果上面有队友的名字，把自己的角色名填进 sglive.yaml 的 companion_character。"
            )
    asked = journal.db.execute(
        "SELECT status, first_ms FROM questions WHERE at >= ?", (since,)
    ).fetchall()
    if asked:
        status = collections.Counter(row["status"] for row in asked)
        lines.append(
            f"提问 {len(asked)} 次：答了 {status['answered']}，被打断 {status['interrupted']}，"
            f"没听清 {status['unheard']}，出错 {status['failed']}"
        )
        waits = [row["first_ms"] for row in asked if row["first_ms"]]
        if waits:
            lines.append(f"松手到开口的中位数 {statistics.median(waits) / 1000:.1f} 秒")
    return "\n".join(lines)
