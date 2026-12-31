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

"""The engine's default config: first-run migration and creation.

Each test runs the engine without a config argument, with its user-data
directories (ANNIAUDIO_CONFIG_DIR / ANNIAUDIO_DATA_DIR) and the legacy
repository (ANNI_ROOT) all pointing into a temporary directory, so the real
%APPDATA% and the real repository are never touched.
"""

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import httpx
import pytest

from anniaudio.paths import engine_path
from anniaudio.sandbox import SandboxMixer, free_port


def run_engine(tmp_path, legacy_root):
    port = free_port()
    env = os.environ | {
        "ANNIAUDIO_CONFIG_DIR": str(tmp_path / "appdata"),
        "ANNIAUDIO_DATA_DIR": str(tmp_path / "localappdata"),
        "ANNI_ROOT": str(legacy_root),
    }
    proc = subprocess.Popen(
        [
            str(engine_path()),
            "mixer",
            "--port",
            str(port),
            "--headless",
            "--no-windows-volume",
            "--no-default-changes",
        ],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            pytest.fail(f"engine exited with {proc.returncode}")
        try:
            if httpx.get(base + "/api/health", timeout=0.5).status_code == 200:
                return proc, base
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    proc.kill()
    pytest.fail("engine did not answer")


def stop(proc, base):
    try:
        httpx.post(base + "/api/shutdown", timeout=2)
        proc.wait(timeout=10)
    except (httpx.HTTPError, subprocess.TimeoutExpired):
        proc.kill()


def make_legacy_repo(root, groups):
    (root / "config" / "mixers").mkdir(parents=True)
    (root / "config" / "scenes").mkdir()
    (root / "VERSION").write_text("0.3.0\n")
    (root / "config" / "mixers" / "main.json").write_text(
        json.dumps({"inputs": [], "outputs": [], "groups": groups})
    )
    (root / "config" / "scenes" / "quiet.json").write_text("{}")


def test_first_run_migrates_the_repository_config(tmp_path):
    legacy = tmp_path / "repo"
    make_legacy_repo(
        legacy, [{"id": 1, "name": "Migrated", "volume": 55, "inputIds": [], "outputIds": []}]
    )
    proc, base = run_engine(tmp_path, legacy)
    try:
        groups = httpx.get(base + "/api/state").json()["groups"]
        assert [g["name"] for g in groups] == ["Migrated"]
        health = httpx.get(base + "/api/health").json()
        assert health["logFile"] == str(tmp_path / "localappdata" / "logs" / "mixer.log")
    finally:
        stop(proc, base)
    assert (tmp_path / "appdata" / "mixers" / "main.json").exists()
    assert (tmp_path / "appdata" / "scenes" / "quiet.json").exists()
    assert (legacy / "config" / "mixers" / "main.json").exists(), "originals are left in place"


def read_saved(path: Path) -> str:
    """The config as saved. The engine swaps the file in by renaming a new one
    over it; a read that lands during the swap gets PermissionError on Windows
    for a few milliseconds, so try again."""
    for _ in range(20):
        try:
            return path.read_text(encoding="utf-8")
        except (PermissionError, FileNotFoundError):
            time.sleep(0.02)
    return path.read_text(encoding="utf-8")


def test_changes_are_saved_to_the_user_config_not_the_repository(tmp_path):
    legacy = tmp_path / "repo"
    make_legacy_repo(legacy, [])
    proc, base = run_engine(tmp_path, legacy)
    try:
        httpx.post(base + "/api/groups", json={"name": "New"})
        user_cfg = tmp_path / "appdata" / "mixers" / "main.json"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and "New" not in read_saved(user_cfg):
            time.sleep(0.05)
        assert "New" in read_saved(user_cfg)
    finally:
        stop(proc, base)
    assert "New" not in (legacy / "config" / "mixers" / "main.json").read_text(encoding="utf-8")


def test_first_run_without_legacy_config_creates_an_empty_one(tmp_path):
    proc, base = run_engine(tmp_path, tmp_path / "no-repo")
    try:
        state = httpx.get(base + "/api/state").json()
        assert state["groups"] == [] and state["inputs"] == [] and state["outputs"] == []
    finally:
        stop(proc, base)
    assert (tmp_path / "appdata" / "mixers" / "main.json").exists()


@pytest.mark.parametrize("user", ["Jürgen Müller", "日本 Łukasz"])
def test_a_user_name_with_any_letters(tmp_path, monkeypatch, user):
    """Windows user names are part of every path the engine uses. Its paths went
    through Windows' old code page, which has no letters for the second one (and was
    then read as UTF-8, which broke the first one too)."""
    home = tmp_path / user
    home.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(home))
    config = {
        "inputs": [],
        "groups": [{"id": 1, "name": "Größe 日本", "inputIds": [], "outputIds": []}],
        "outputs": [],
    }
    with SandboxMixer(test_devices=True, config=config, keep_dir=True) as sb:
        with httpx.Client(base_url=sb.base_url, timeout=10) as c:
            assert c.patch("/api/groups/1", json={"volume": 44}).status_code == 200
            assert c.post("/api/scenes/save", json={"name": "Night"}).status_code == 201
            assert c.post("/api/presets/save", json={"path": "für später"}).status_code == 200
            assert c.post("/api/presets/load", json={"path": "für später"}).status_code == 200
            assert Path(c.get("/api/health").json()["logFile"]).samefile(sb.log_path)
        assert sb.stop(timeout=20) == 0
        assert (sb.scenes_dir / "Night.json").is_file()
        assert (sb.config_path.parent / "für später.json").is_file()
        sb.start(fresh=False)
        s = httpx.get(sb.base_url + "/api/state", timeout=10).json()
        assert s["groups"][0]["name"] == "Größe 日本" and round(s["groups"][0]["volume"]) == 44
