"""Exclusive wall time by active map action. No per-frame disk writes."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import Counter, deque
from datetime import datetime
from pathlib import Path
from typing import Callable

REPORT = Path(__file__).resolve().parents[1] / "results/companion/clear-profiles.jsonl"
LABELS = {
    "setup": "准备",
    "travel": "探索寻路",
    "return": "折返寻路",
    "combat": "战斗",
    "release": "精华识别解封",
    "pickup": "拾取",
    "wait": "等掉落",
    "recovery": "撤退与链接",
    "mechanics": "其他机制",
    "unstuck": "脱困找地图",
    "finish": "收尾",
}


class Profile:
    def __init__(self, clock: Callable[[], float]):
        self.clock = clock
        self.started = datetime.now().isoformat(timespec="seconds")
        self.last = clock()
        self.phase = "setup"
        self.seconds = Counter()
        self.rebuilds = Counter()
        self.distance = self.revisited = 0.0
        self.essences = self.pickups = self.dashes = 0
        self.reset_route()

    def switch(self, phase: str) -> None:
        now = self.clock()
        self.seconds[self.phase] += now - self.last
        self.last, self.phase = now, phase

    def reset_route(self) -> None:
        self.previous = None
        self.first_visit = {}
        self.returning = False

    def position(self, x: float, y: float) -> None:
        """Coordinates in minimap UNITs. Sample long steps too, ignoring small jitter."""
        if self.previous is None:
            self.previous = x, y
            self.first_visit[round(x * 2), round(y * 2)] = self.distance
            return
        distance = math.dist(self.previous, (x, y))
        if distance < 0.12:
            return
        a, b = self.previous
        steps = math.ceil(distance / 0.25)
        for i in range(1, steps + 1):
            cell = round(2 * (a + (x - a) * i / steps)), round(2 * (b + (y - b) * i / steps))
            self.distance += distance / steps
            first = self.first_visit.setdefault(cell, self.distance)
            self.returning = self.distance - first >= 2
            if self.returning:
                self.revisited += distance / steps
        self.previous = x, y

    def result(self, **metadata) -> dict:
        self.switch(self.phase)
        # Round once at the boundary so the displayed total matches the parts.
        ms = {key: round(self.seconds[key] * 1000) for key in LABELS}
        return dict(
            version=1, started=self.started, **metadata, total_ms=sum(ms.values()),
            phases_ms=ms, distance=round(self.distance, 2),
            revisited=round(self.revisited, 2), rebuilds=dict(self.rebuilds),
            essences=self.essences, pickups=self.pickups, dashes=self.dashes,
        )


def summary(row: dict) -> str:
    parts = "，".join(
        f"{LABELS[key]} {ms / 1000:.1f}s"
        for key, ms in sorted(row["phases_ms"].items(), key=lambda item: -item[1])
        if ms >= 50
    )
    ratio = row["revisited"] / row["distance"] if row["distance"] else 0
    return (
        f"清图性能 {row['area']} {row['status']} {row['total_ms'] / 1000:.1f}s | {parts}"
        f" | 解封 {row['released']}，精华拾取 {row['essences']}，拾取批次 {row['pickups']}，"
        f"位移 {row['dashes']}，重复路程约 {ratio:.0%}，重建 {sum(row['rebuilds'].values())}"
    )


def save(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="汇总最近完成的清图，默认最近 10 次")
    parser.add_argument("-n", type=int, default=10)
    parser.add_argument("--area", help="按地图名筛选")
    parser.add_argument("--essence", action="store_true", help="仅统计解封过精华怪的图")
    args = parser.parse_args()
    if args.n < 1:
        parser.error("样本数必须大于零")
    rows = deque(maxlen=args.n)
    if REPORT.exists():
        with REPORT.open(encoding="utf-8") as lines:
            for line in lines:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("version") != 1 or row["status"] != "完成":
                    continue
                if args.area and row["area"].casefold() != args.area.casefold():
                    continue
                if args.essence and not row["released"]:
                    continue
                rows.append(row)
    if not rows:
        print("还没有符合条件的清图报告。")
        return
    for row in rows:
        print(row["started"], summary(row))
    total = sum(r["total_ms"] for r in rows)
    median = statistics.median(r["total_ms"] for r in rows)
    print(f"完成 {len(rows)} 次，耗时中位数 {median / 1000:.1f}s，以下为每次平均耗时及总耗时占比")
    for key in sorted(LABELS, key=lambda k: -sum(r["phases_ms"][k] for r in rows)):
        ms = sum(r["phases_ms"][key] for r in rows)
        print(f"{LABELS[key]:8} {ms / len(rows) / 1000:6.1f}s  {ms / max(total, 1):6.1%}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
