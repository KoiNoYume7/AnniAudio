# AnniAudio - system-wide audio mixer for Windows 11
# Copyright (C) 2026 KoiNoYume7
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The watchdog (`anniaudio-engine watch`) around an empty sandbox engine.

It runs with --no-fallback, so the Windows defaults are never touched; the
fallback itself is tested as pure logic in the C++ unit tests. The engine has
no devices: nothing is opened or played.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from helpers import memory_checker

from anniaudio import tempdirs
from anniaudio.paths import engine_path, repo_root
from anniaudio.sandbox import SandboxMixer, free_port


class Watched:
    """A watchdog with its engine. With test_devices both see only devices that do
    not exist, so moving the "Windows default" is allowed: it is not the real one."""

    def __init__(
        self,
        config: dict | None = None,
        test_devices: bool = False,
        moved: list[dict] | None = None,
    ) -> None:
        self.port = free_port()
        self.dir = tempdirs.make("watch")
        cfg = self.dir / "config" / "mixers" / "watch.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(
            json.dumps(
                {"controlPort": self.port, "inputs": [], "groups": [], "outputs": []}
                | (config or {})
            )
        )
        if moved is not None:  # what an earlier watchdog did and wrote down
            record = self.dir / "data" / "state" / f"default-takeover-{self.port}.json"
            record.parent.mkdir(parents=True)
            record.write_text(json.dumps(moved))
        self.watch_log = self.dir / "data" / "logs" / "watchdog.log"
        self.proc = subprocess.Popen(
            [
                str(engine_path()),
                "watch",
                str(cfg),
                "--port",
                str(self.port),
                "--log-file",
                str(self.dir / "mixer.log"),
                "--no-windows-volume",
                "--no-default-changes",
                "--test-devices" if test_devices else "--no-fallback",
            ],
            cwd=self.dir,
            env=os.environ
            | {
                "ANNI_ROOT": str(repo_root()),
                "ANNIAUDIO_CONFIG_DIR": str(self.dir / "config"),
                "ANNIAUDIO_DATA_DIR": str(self.dir / "data"),
            },
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )

    def health(self, key: str = "") -> dict | None:
        try:
            r = httpx.get(
                f"http://127.0.0.1:{self.port}/api/health", timeout=1, headers={"X-API-Key": key}
            )
            return r.json() if r.status_code == 200 else None
        except httpx.HTTPError:
            return None

    def log(self) -> str:
        try:
            return self.watch_log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""


def wait_for(cond: Callable[[], object], timeout: float = 20) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.2)
    return False


def kill(pid: int) -> None:
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/F"],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


@contextlib.contextmanager
def running(key: str = "", **options: object) -> Iterator[Watched]:
    if not engine_path().exists():
        pytest.skip(f"engine not built: {engine_path()}")
    w = Watched(**options)  # type: ignore[arg-type]
    try:
        yield w
    finally:
        # Only what this test started: the watchdog, then its engine.
        h = w.health(key)
        if w.proc.poll() is None:
            kill(w.proc.pid)
        if h:
            kill(h["pid"])
        tempdirs.remove(w.dir)


@pytest.fixture
def watched() -> Iterator[Watched]:
    with running() as w:
        yield w


def test_restarts_a_killed_engine_and_stops_with_it(watched: Watched) -> None:
    assert wait_for(lambda: watched.health()), watched.log()
    first = watched.health()
    assert first is not None
    assert first["pid"] != watched.proc.pid  # the engine runs as its child
    assert isinstance(first["defaultFallback"], list)

    kill(first["pid"])  # a crash, as far as the watchdog can tell
    assert wait_for(lambda: (h := watched.health()) and h["pid"] != first["pid"]), watched.log()
    assert "restarting in 1 s" in watched.log()

    # A clean stop ends the watchdog too.
    httpx.post(f"http://127.0.0.1:{watched.port}/api/shutdown", timeout=5)
    watched.proc.wait(timeout=20)
    assert watched.proc.returncode == 0
    assert "stopped cleanly" in watched.log()
    assert "Windows defaults are left alone" in watched.log()


def test_one_watchdog_per_port(watched: Watched) -> None:
    assert wait_for(lambda: watched.health()), watched.log()
    h = watched.health()
    assert h is not None
    # A second watchdog for the same port does nothing.
    second = subprocess.run(
        [
            str(engine_path()),
            "watch",
            "--port",
            str(watched.port),
            "--no-fallback",
            "--watch-log",
            "",
        ],
        capture_output=True,
        timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW,
        env=os.environ | {"ANNIAUDIO_DATA_DIR": str(watched.dir / "data2")},
    )
    assert second.returncode == 0
    assert b"already watched" in second.stdout + second.stderr
    assert watched.health() == h or watched.health()["pid"] == h["pid"]


def test_follows_an_engine_that_already_runs() -> None:
    if not engine_path().exists():
        pytest.skip(f"engine not built: {engine_path()}")
    sb = SandboxMixer().start()
    first = httpx.get(sb.base_url + "/api/health", timeout=2).json()
    watch_log = sb.dir / "data" / "logs" / "watchdog.log"
    proc = subprocess.Popen(
        [
            str(engine_path()),
            "watch",
            str(sb.config_path),
            "--port",
            str(sb.port),
            "--no-windows-volume",
            "--no-default-changes",
            "--no-fallback",
            "--log-file",
            str(sb.dir / "mixer2.log"),
        ],
        cwd=sb.dir,
        env=os.environ
        | {
            "ANNI_ROOT": str(repo_root()),
            "ANNIAUDIO_CONFIG_DIR": str(sb.dir / "config"),
            "ANNIAUDIO_DATA_DIR": str(sb.dir / "data"),
        },
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
    )

    def log() -> str:
        return watch_log.read_text(encoding="utf-8") if watch_log.exists() else ""

    def pid() -> int | None:
        try:
            return int(httpx.get(sb.base_url + "/api/health", timeout=1).json()["pid"])
        except (httpx.HTTPError, ValueError, KeyError):
            return None

    try:
        assert wait_for(lambda: "already running" in log()), log()
        kill(first["pid"])
        assert wait_for(lambda: (p := pid()) is not None and p != first["pid"]), log()
    finally:
        now = pid()
        kill(proc.pid)
        if now and now != first["pid"]:
            kill(now)
        sb.stop()


# -- with test devices: the defaults it moves are not Windows' own ----------------

SPEAKERS = {"id": "{test}.0", "name": "Test Speakers"}
HEADPHONES = {"id": "{test}.1", "name": "Test Headphones"}
CABLE = {"id": "{test}.2", "name": "Test Line (Virtual Audio Cable)"}


@pytest.mark.parametrize(
    ("cable", "real", "expected"),
    [
        (CABLE, SPEAKERS, "Windows default output 'Test Speakers' -> 'Test Line"),
        # The default is what the watchdog wants already: the engine was faster.
        (SPEAKERS, HEADPHONES, "'Test Speakers' is the default output again already"),
        # Somebody chose another device meanwhile: that is respected.
        (CABLE, HEADPHONES, "the default output was changed while the engine was down"),
    ],
)
def test_takes_back_the_default_it_moved(cable: dict, real: dict, expected: str) -> None:
    moved = [{"capture": False, "cable": cable, "real": real}]
    with running(test_devices=True, moved=moved) as w:
        assert wait_for(lambda: "leaving it" in w.log() or "the engine is back" in w.log()), w.log()
        assert expected in w.log()


def test_reads_the_api_key_from_the_config() -> None:
    """With an apiKey in the config and none on the command line the watchdog saw
    only "401": alive, but not which default to move while the engine is down."""
    key = "a key only the config knows"
    config = {
        "apiKey": key,
        "inputs": [
            {"id": 1, "name": "Apps", "type": "device", "source": CABLE["name"]},
        ],
        "groups": [
            {"id": 1, "name": "Main", "inputIds": [1], "outputIds": [HEADPHONES["name"]]},
        ],
        "outputs": [{"name": HEADPHONES["name"]}],
    }
    # The watchdog first makes the cable the default (it "moved" it earlier).
    moved = [{"capture": False, "cable": CABLE, "real": SPEAKERS}]
    with running(key=key, test_devices=True, moved=moved, config=config) as w:
        assert wait_for(lambda: w.health(key)), w.log()
        assert w.health() is None, "the engine answers without the key"
        assert wait_for(lambda: "-> 'Test Line" in w.log()), w.log()
        httpx.post(f"http://127.0.0.1:{w.port}/api/shutdown", timeout=5, headers={"X-API-Key": key})
        w.proc.wait(timeout=20)
        assert w.proc.returncode == 0
        assert "the engine stopped cleanly" in w.log()
        assert "asks for an API key" not in w.log(), "it had the key all the time"


@pytest.mark.skipif(memory_checker(), reason="the memory checker writes its own crash reports")
def test_says_where_the_crash_report_is() -> None:
    with running(test_devices=True) as w:
        assert wait_for(lambda: w.health()), w.log()
        url = f"http://127.0.0.1:{w.port}/api/test/crash"
        assert httpx.post(url, json={"how": "throw"}, timeout=5).status_code == 200
        assert wait_for(lambda: "it crashed" in w.log()), w.log()
        assert "thrown by a test hook; the report is '" in w.log()
        report = Path(w.log().split("the report is '")[1].split("'")[0])
        assert report.is_file()
        # The next engine knows it too.
        assert wait_for(lambda: (h := w.health()) and h["lastCrash"]), w.log()
        crash = (w.health() or {})["lastCrash"]
        assert Path(crash["report"]).samefile(report)
        assert "thrown by a test hook" in crash["what"]
