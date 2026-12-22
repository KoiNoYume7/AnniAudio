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

"""The GUI window: rendered off-screen (--screenshot), never focused.

--screenshot writes a PNG and, next to it, a JSON list of the rows shown.
"""

import json
import subprocess
from pathlib import Path

from anniaudio.sandbox import free_port


def shoot(exe: Path, out: Path, *args: str) -> dict:
    png = out / "gui.png"
    r = subprocess.run([str(exe), *args, "--screenshot", str(png)], capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert png.stat().st_size > 10_000
    return json.loads(png.with_suffix(".json").read_text(encoding="utf-8"))


def test_shows_the_mixer(gui_exe, sandbox, mixer, render_device, tmp_path):
    shown = shoot(gui_exe, tmp_path, "--port", str(sandbox.port))
    assert shown["connection"] == "connected"
    version = mixer.get("/api/health").json()["version"]
    assert version in shown["status"]
    groups = {g["name"]: g for g in shown["groups"]}
    assert list(groups) == ["Music", "Chat"]
    assert groups["Music"]["volume"] == 70 and not groups["Music"]["muted"]
    assert groups["Chat"]["muted"]
    assert groups["Music"]["subtitle"] == "No sources yet"
    (out,) = shown["outputs"]
    assert out["name"] == render_device
    assert out["volume"] == 0 and out["muted"]
    assert "gui-test" in shown["scenes"]


def test_shows_what_the_engine_reports_as_wrong(gui_exe, tmp_path):
    """0.13.9: /api/health problems (here: a config the engine could not read)
    show in the window; until then only the TUI and the log said so."""
    from anniaudio.sandbox import SandboxMixer

    sb = SandboxMixer()
    try:
        sb.config_path.parent.mkdir(parents=True, exist_ok=True)
        sb.config_path.write_text("not json at all", encoding="utf-8")
        sb.start(fresh=False)
        shown = shoot(gui_exe, tmp_path, "--port", str(sb.port))
        assert shown["connection"] == "connected"
        assert len(shown["problems"]) == 1 and "an empty mixer" in shown["problems"][0]
    finally:
        sb.stop()
    assert shoot(gui_exe, tmp_path, "--port", str(free_port()))["problems"] == []


def test_mixer_not_running(gui_exe, tmp_path):
    shown = shoot(gui_exe, tmp_path, "--port", str(free_port()))
    assert shown["connection"] == "offline"
    assert shown["groups"] == [] and shown["outputs"] == []


def test_state_file(gui_exe, tmp_path):
    state = {
        "inputs": [{"id": 1, "name": "Spotify"}, {"id": 2, "name": "Firefox"}],
        "groups": [
            {"id": 1, "name": "Music", "inputIds": [1, 2], "volume": 40, "peak": 1.0},
            {"id": 2, "name": "Game", "volume": 250},
        ],
        "outputs": [
            {
                "name": "Automatic output",
                "device": "Headphones",
                "master": 30,
                "windowsVolumeActive": True,
                "status": "active",
            },
            {"name": "Speakers", "master": 100, "status": "offline"},
        ],
        "scenes": ["Night", "Day"],
    }
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    shown = shoot(gui_exe, tmp_path, "--state-file", str(path), "--theme", "light")
    music, game = shown["groups"]
    assert music["subtitle"] == "Spotify and 1 more" and music["meter"] == 1
    assert game["volume"] == 200  # clamped to the fader's range
    auto, speakers = shown["outputs"]
    assert auto["name"] == "Automatic output" and auto["maxVolume"] == 100
    assert auto["subtitle"] == "Headphones · Playing"
    assert speakers["subtitle"] == "Not connected" and speakers["maxVolume"] == 200
    assert shown["scenes"] == ["Night", "Day"]
