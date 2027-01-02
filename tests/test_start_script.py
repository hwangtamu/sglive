"""start.sh and stop.sh with stand-ins for Voxt and for the programs they start."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Writes down what it was started with, and stays like the real programs until it is stopped.
PYTHON = """#!/bin/bash
if [ "$1" = -c ]; then exec {python} "$@"; fi
echo "$*" >> started
case "$*" in
  *report*|*check*) echo done;;
  *--broken*) echo "不能监听按键"; exit 1;;
  *--deaf*) echo "麦克风断开，稍后重试"; exec sleep 30;;
  *) echo "就绪"; exec sleep 30;;
esac
"""
TOOLS = {
    "pgrep": "echo 4242",
    "lsof": "echo p4242; echo n127.0.0.1:5555",
    "curl": """echo '{"data": [{"id": "Qwen3-ASR"}]}'""",
}
ASR = "--config sglive.yaml --asr-base-url http://127.0.0.1:{}/v1 --asr-model Qwen3-ASR"
# Voxt's own recognizer, which Voxt ends after ten idle minutes, and the one that start.sh keeps.
VOXT, KEPT = ASR.format(5555), ASR.format(28902)


class Folder:
    def __init__(self, path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.path = path
        for name in ("start.sh", "stop.sh"):
            shutil.copy(ROOT / name, path)
        self.program(".venv/bin/python", PYTHON.format(python=sys.executable))
        for name, line in TOOLS.items():
            self.program(f"tools/{name}", f"#!/bin/bash\n{line}\n")
        monkeypatch.setenv("PATH", str(path / "tools"), prepend=":")

    def program(self, name: str, text: str) -> None:
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def run(self, *command: str) -> str:
        done = subprocess.run(
            ["bash", *command],
            cwd=self.path,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout + done.stderr

    @property
    def started(self) -> list[str]:
        # The gateway is not waited for.
        for _ in range(100):
            if (self.path / "started").exists():
                break
            time.sleep(0.02)
        return (self.path / "started").read_text().splitlines()

    def runs(self, name: str) -> bool:
        pid = self.path / f"logs/{name}.pid"
        return pid.exists() and Path(f"/proc/{pid.read_text().strip()}").exists()


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    folder = Folder(tmp_path, monkeypatch)
    yield folder
    folder.run("stop.sh")


def test_the_gateway_starts_as_before(folder: Folder) -> None:
    output = folder.run("start.sh", "--max-steps", "9")
    assert "Gateway started" in output and "8900" in output
    assert folder.started == [f"-m gateway {VOXT} --max-steps 9"]
    assert "Gateway already running" in folder.run("start.sh")
    assert len(folder.started) == 1


@pytest.mark.skipif(not Path("/proc").exists(), reason="looks up processes in /proc")
def test_the_companion_starts_and_stops_beside_the_gateway(folder: Folder) -> None:
    folder.run("start.sh")
    folder.started
    output = folder.run("start.sh", "companion", "--companion-key", "f5")
    assert "就绪" in output and "WARNING" in output
    assert folder.started[1] == f"-m companion {KEPT} --companion-key f5"
    assert "Companion already running" in folder.run("start.sh", "companion")
    assert folder.runs("gateway") and folder.runs("companion")
    folder.run("stop.sh")
    for _ in range(100):
        if not folder.runs("gateway") and not folder.runs("companion"):
            break
        time.sleep(0.02)
    assert not folder.runs("gateway") and not folder.runs("companion")


@pytest.mark.parametrize(
    ("option", "reason"), [("--broken", "不能监听按键"), ("--deaf", "麦克风断开")]
)
def test_a_companion_that_cannot_start_shows_its_reason_at_once(
    folder: Folder, option: str, reason: str
) -> None:
    started = time.monotonic()
    assert reason in folder.run("start.sh", "companion", option)
    assert time.monotonic() - started < 10


def test_the_logs_from_before_a_restart_are_kept(folder: Folder) -> None:
    for number in range(1, 8):
        assert "就绪" in folder.run("start.sh", "companion", f"--start={number}")
        log = folder.path / "logs/companion.log"
        log.write_text(f"{number}\n{log.read_text()}")
        # Starting it again while it runs changes nothing.
        assert "already running" in folder.run("start.sh", "companion")
        folder.run("stop.sh")
    names = sorted(path.name for path in (folder.path / "logs").glob("companion*.log"))
    assert names == ["companion.1.log", "companion.2.log", "companion.3.log", "companion.4.log", "companion.5.log", "companion.log"]  # fmt: skip
    kept = [(folder.path / "logs" / name).read_text()[0] for name in names]
    assert kept == ["6", "5", "4", "3", "2", "7"]


def test_check_and_report_run_in_the_foreground(folder: Folder) -> None:
    assert "done" in folder.run(
        "start.sh", "companion", "check", "--companion-key", "f5"
    )
    assert "done" in folder.run("start.sh", "companion", "report")
    assert folder.started == [
        f"-m companion check --companion-key f5 {KEPT}",
        "-m companion report --config sglive.yaml",
    ]
    assert not (folder.path / "logs/companion.pid").exists()
