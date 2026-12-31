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

"""Start and stop the live mixer process (no UI code)."""

from __future__ import annotations

import subprocess

from .paths import engine_path, repo_root


def start_mixer(port: int = 8850) -> subprocess.Popen[bytes]:
    """Launch the mixer detached and headless under its watchdog
    (`anniaudio-engine watch`, which restarts it after a crash); it outlives the TUI.

    It uses the user's main.json (created on the first run) and logs to
    %LOCALAPPDATA%/AnniAudio/logs.
    Runs from the repo root so relative preset paths resolve there.
    """
    exe = engine_path()
    if not exe.exists():
        raise FileNotFoundError(f"mixer not built: {exe}")
    args = [str(exe), "watch", "--port", str(port), "--headless"]
    flags = (
        subprocess.DETACHED_PROCESS
        | subprocess.CREATE_NEW_PROCESS_GROUP
        | subprocess.CREATE_NO_WINDOW
    )
    return subprocess.Popen(
        args,
        cwd=repo_root(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )


def kill(pid: int) -> bool:
    """Force-kill (no autosave flush beyond what is already debounced to disk)."""
    r = subprocess.run(
        ["taskkill", "/PID", str(pid), "/F"],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return r.returncode == 0
