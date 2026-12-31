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

"""The long-running test in short (tools/soak.py; the night run gives it half an hour)."""

import subprocess
import sys

import pytest
from helpers import memory_checker

from anniaudio.paths import engine_path, repo_root


@pytest.mark.skipif(memory_checker(), reason="the memory checker keeps freed memory")
@pytest.mark.slow
def test_the_engine_stays_as_it_was():
    r = subprocess.run(
        [
            sys.executable,
            str(repo_root() / "tools" / "soak.py"),
            "--minutes",
            "0.5",
            "--seed",
            "1",
            "--engine",
            str(engine_path()),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=200,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "fine after" in r.stdout
