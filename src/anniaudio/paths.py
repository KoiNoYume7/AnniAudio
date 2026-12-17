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

"""Locations of the repo, the engine binary, user configs, logs and state.

Same layout as the engine (engine/app/AppPaths.cpp) and the shared
``anni.paths`` convention: nothing is written next to the code.

    config  %APPDATA%\\AnniAudio        mixers\\main.json, scenes\\, hotkeys.json, app-rules.json
    data    %LOCALAPPDATA%\\AnniAudio   logs\\mixer.log, state\\

ANNIAUDIO_CONFIG_DIR / ANNIAUDIO_DATA_DIR override both (the sandbox uses them).
"""

from __future__ import annotations

import os
from pathlib import Path

ENGINE_EXE = "anniaudio-engine.exe"
LEGACY_ENGINE_EXE = "route_cli.exe"  # before 0.4.0; may still be running
DEFAULT_PORT = 8850


def repo_root() -> Path:
    """The AnniAudio checkout this package lives in (src/anniaudio/ -> repo)."""
    return Path(__file__).resolve().parents[2]


def engine_path() -> Path:
    """The engine executable.

    ANNI_ENGINE overrides; otherwise the Release build, then the Debug build,
    in the build folder (ANNI_BUILD_DIR, default build/). The returned path may
    not exist (not built yet); callers report that.
    """
    override = os.environ.get("ANNI_ENGINE")
    if override:
        return Path(override)
    for config in ("Release", "Debug"):
        candidate = build_dir() / "bin" / config / ENGINE_EXE
        if candidate.exists():
            return candidate
    return build_dir() / "bin" / "Release" / ENGINE_EXE


def build_dir() -> Path:
    return Path(os.environ.get("ANNI_BUILD_DIR", repo_root() / "build"))


def gui_path() -> Path:
    """The GUI executable (Release build of gui/AnniAudio.Gui); may not exist.
    ANNI_GUI overrides (a GUI built elsewhere, as for ANNI_ENGINE)."""
    override = os.environ.get("ANNI_GUI")
    if override:
        return Path(override)
    return (
        repo_root()
        / "gui"
        / "AnniAudio.Gui"
        / "bin"
        / "Release"
        / "net10.0-windows10.0.22621.0"
        / "win-x64"
        / "AnniAudio.exe"
    )


def client_tests_path() -> Path:
    """The shared C# client's test program (gui/AnniAudio.Client.Tests)."""
    return (
        repo_root()
        / "gui"
        / "AnniAudio.Client.Tests"
        / "bin"
        / "Release"
        / "net10.0"
        / "AnniAudio.Client.Tests.exe"
    )


def _base(env: str, fallback: str) -> Path:
    value = os.environ.get(env)
    return Path(value) if value else Path.home() / "AppData" / fallback


def config_dir() -> Path:
    override = os.environ.get("ANNIAUDIO_CONFIG_DIR")
    return Path(override) if override else _base("APPDATA", "Roaming") / "AnniAudio"


def data_dir() -> Path:
    override = os.environ.get("ANNIAUDIO_DATA_DIR")
    return Path(override) if override else _base("LOCALAPPDATA", "Local") / "AnniAudio"


def state_dir() -> Path:
    return data_dir() / "state"


def live_config_path() -> Path:
    return config_dir() / "mixers" / "main.json"


def live_log_path() -> Path:
    return data_dir() / "logs" / "mixer.log"


def app_rules_path() -> Path:
    return config_dir() / "app-rules.json"


def app_rules_template() -> Path:
    """The tracked starter rules, copied to app_rules_path() on first use."""
    return repo_root() / "config" / "app-rules.json"
