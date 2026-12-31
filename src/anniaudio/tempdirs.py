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

"""Folders in %TEMP% for sandboxes and tests, and getting rid of them again.

Windows can hold a folder for a moment after the program in it has ended (its own
clean-up, a virus scanner), so deleting it once is not enough: until 0.13.14 that
and a few helpers that never deleted theirs had left 1,700 folders behind.
"""

from __future__ import annotations

import contextlib
import shutil
import tempfile
import time
from pathlib import Path

KINDS = ("sandbox", "watch", "devtools")
DAY_S = 24 * 3600


def make(kind: str) -> Path:
    assert kind in KINDS, "sweep() would never find it"
    return Path(tempfile.mkdtemp(prefix=f"anniaudio-{kind}-"))


def remove(path: Path, timeout: float = 5.0) -> bool:
    """Delete a folder, trying again while Windows still holds something in it."""
    deadline = time.monotonic() + timeout
    while True:
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)


def sweep(older_than_s: float = DAY_S, most: int = 20) -> int:
    """Delete what cut-off runs left behind; returns how many folders. Never one
    that is in use: Windows does not rename the folder a program runs in."""
    done = 0
    for kind in KINDS:
        for folder in Path(tempfile.gettempdir()).glob(f"anniaudio-{kind}-*"):
            if done >= most:
                return done
            with contextlib.suppress(OSError):
                if time.time() - folder.stat().st_mtime < older_than_s:
                    continue
                if folder.suffix != ".old":
                    folder = folder.rename(folder.with_name(folder.name + ".old"))
                shutil.rmtree(folder)
                done += 1
    return done
