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

"""Volume keys (0.13.1) through the GUI, against the sandbox.

--simulate-keys runs presses through the same controller as the keyboard
hook, without touching the keyboard; the settings go to a temporary
ANNIAUDIO_CONFIG_DIR, never the user's. The rules themselves are tested in
the C# client tests (VolumeKeyLogic).
"""

import json
import os
import struct
import subprocess
from pathlib import Path

import httpx


def press(exe: Path, port: int, keys: str, config: Path, *extra: str) -> None:
    env = {**os.environ, "ANNIAUDIO_CONFIG_DIR": str(config)}
    r = subprocess.run(
        [str(exe), "--port", str(port), "--simulate-keys", keys, *extra],
        capture_output=True,
        timeout=60,
        env=env,
    )
    assert r.returncode == 0, r.stderr.decode(errors="replace")


def groups(mixer: httpx.Client) -> dict[str, dict]:
    return {g["name"]: g for g in mixer.get("/api/state").json()["groups"]}


def test_keys_change_the_first_group(gui_exe, sandbox, mixer, tmp_path):
    assert groups(mixer)["Music"]["volume"] == 70
    press(gui_exe, sandbox.port, "up,up,up", tmp_path)
    assert groups(mixer)["Music"]["volume"] == 76
    press(gui_exe, sandbox.port, "down,mute", tmp_path)
    g = groups(mixer)
    assert g["Music"]["volume"] == 74 and g["Music"]["muted"]
    assert g["Chat"]["volume"] == 100, "other groups untouched"
    press(gui_exe, sandbox.port, "up", tmp_path)
    assert not groups(mixer)["Music"]["muted"], "turning it up unmutes"
    assert not (tmp_path / "gui.json").exists(), "nothing to save"


def test_ctrl_switches_the_group_and_remembers_it(gui_exe, sandbox, mixer, tmp_path):
    press(gui_exe, sandbox.port, "ctrl+up,down", tmp_path)
    saved = json.loads((tmp_path / "gui.json").read_text(encoding="utf-8"))
    assert saved["volumeKeys"]["target"] == "Chat"
    g = groups(mixer)
    assert g["Chat"]["volume"] == 98 and g["Music"]["volume"] == 70
    # Chat -> Windows: the keys are Windows' again, the mixer is left alone.
    press(gui_exe, sandbox.port, "ctrl+up,up,up", tmp_path)
    saved = json.loads((tmp_path / "gui.json").read_text(encoding="utf-8"))
    assert saved["volumeKeys"]["target"] == "windows"
    g = groups(mixer)
    assert g["Chat"]["volume"] == 98 and g["Music"]["volume"] == 70


def test_following_the_app_in_front(gui_exe, sandbox, mixer, tmp_path):
    chat = groups(mixer)["Chat"]
    r = mixer.post(
        "/api/inputs", json={"name": "Test app", "type": "application", "source": "AnniTestApp.exe"}
    )
    assert r.status_code == 201, r.text
    input_id = r.json()["id"]
    r = mixer.patch(f"/api/groups/{chat['id']}", json={"inputIds": [input_id]})
    assert r.status_code == 200, r.text
    (tmp_path / "gui.json").write_text(
        json.dumps({"volumeKeys": {"followFocusedApp": True}}), encoding="utf-8"
    )
    press(gui_exe, sandbox.port, "down", tmp_path, "--focused-exe", "annitestapp.exe")
    press(gui_exe, sandbox.port, "down", tmp_path, "--focused-exe", "notepad.exe")
    g = groups(mixer)
    assert g["Chat"]["volume"] == 98, "the app's group, any case"
    assert g["Music"]["volume"] == 68, "an app in no group: the chosen (first) group"


def test_no_mixer_leaves_the_keys_to_windows(gui_exe, tmp_path):
    from anniaudio.sandbox import free_port

    press(gui_exe, free_port(), "up,ctrl+up", tmp_path)
    assert not (tmp_path / "gui.json").exists()


def test_overlay_screenshot(gui_exe, tmp_path):
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps({"groups": [{"id": 1, "name": "Music", "color": "#22c55e", "volume": 64}]}),
        encoding="utf-8",
    )
    out = tmp_path / "overlay.png"
    r = subprocess.run(
        [str(gui_exe), "--state-file", str(state), "--screenshot-overlay", str(out)],
        capture_output=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stderr.decode(errors="replace")
    data = out.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])
    assert width >= 300 and height >= 70
