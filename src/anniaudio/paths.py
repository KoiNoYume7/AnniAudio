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

"""Locations of the repo, binaries, configs and logs."""

from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    """The AnniAudio checkout this package lives in (src/anniaudio/ -> repo)."""
    return Path(__file__).resolve().parents[2]


def route_cli_path() -> Path:
    """The mixer executable.

    ANNI_ROUTE_CLI overrides; otherwise the Release build, then the Debug build.
    The returned path may not exist (not built yet); callers report that.
    """
    override = os.environ.get("ANNI_ROUTE_CLI")
    if override:
        return Path(override)
    root = repo_root()
    for config in ("Release", "Debug"):
        candidate = root / "build" / "bin" / config / "route_cli.exe"
        if candidate.exists():
            return candidate
    return root / "build" / "bin" / "Release" / "route_cli.exe"


def build_dir() -> Path:
    return Path(os.environ.get("ANNI_BUILD_DIR", repo_root() / "build"))


def state_dir() -> Path:
    """Machine-local runtime state: ``%LOCALAPPDATA%/AnniAudio/state``.

    Same convention as the shared ``anni.paths`` (nothing is written next to
    the code).
    """
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "AnniAudio" / "state"


def live_config_path() -> Path:
    return repo_root() / "config" / "mixers" / "main.json"


def live_log_path() -> Path:
    return repo_root() / "logs" / "mixer.log"


DEFAULT_PORT = 8850
