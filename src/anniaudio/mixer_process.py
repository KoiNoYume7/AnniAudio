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

"""Start, find and stop the live mixer process (no UI code)."""

from __future__ import annotations

import csv
import io
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .paths import live_config_path, repo_root, route_cli_path


@dataclass(frozen=True)
class MixerProcess:
    pid: int
    memory_kb: int


def find_mixer_processes() -> list[MixerProcess]:
    """All running route_cli.exe processes (live mixer, sandboxes, test tools)."""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq route_cli.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    procs = []
    for row in csv.reader(io.StringIO(out)):
        if len(row) >= 5 and row[0].lower() == "route_cli.exe":
            mem = int("".join(ch for ch in row[4] if ch.isdigit()) or 0)
            procs.append(MixerProcess(int(row[1]), mem))
    return procs


def start_mixer(port: int = 8850, config: Path | None = None) -> subprocess.Popen:
    """Launch the mixer detached and headless; it outlives the TUI.

    Runs from the repo root (relative preset/scene paths resolve there) and
    logs to logs/mixer.log, which the Logs tab follows through the API.
    """
    exe = route_cli_path()
    if not exe.exists():
        raise FileNotFoundError(f"mixer not built: {exe}")
    cfg = config or live_config_path()
    if not cfg.exists():
        raise FileNotFoundError(f"config not found: {cfg}")
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
             | subprocess.CREATE_NO_WINDOW)
    return subprocess.Popen([str(exe), "mixer", str(cfg.relative_to(repo_root()) if cfg.is_relative_to(repo_root()) else cfg),
                             "--port", str(port), "--headless"],
                            cwd=repo_root(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)


def kill(pid: int) -> bool:
    """Force-kill (no autosave flush beyond what is already debounced to disk)."""
    r = subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0
