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
"""The folders sandboxes and tests make in %TEMP% go away again."""

import os
import subprocess
import sys
import tempfile
import threading
import time

import pytest

from anniaudio import tempdirs
from anniaudio.sandbox import SandboxError, SandboxMixer


@pytest.fixture(autouse=True)
def own_temp(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def aged(folder, days):
    (folder / "logs").mkdir()
    (folder / "logs" / "mixer.log").write_text("old")
    then = time.time() - days * 24 * 3600
    os.utime(folder, (then, then))
    return folder


def test_a_folder_held_for_a_moment_is_still_deleted():
    folder = tempdirs.make("sandbox")
    held = (folder / "mixer.log").open("w")
    threading.Timer(0.5, held.close).start()
    assert tempdirs.remove(folder)
    assert not folder.exists()


def test_a_folder_that_stays_in_use_is_given_up():
    folder = tempdirs.make("sandbox")
    with (folder / "mixer.log").open("w"):
        assert not tempdirs.remove(folder, timeout=0.3)
    assert tempdirs.remove(folder)


def test_sweep_deletes_only_old_folders_of_ours(own_temp):
    old = [aged(tempdirs.make(kind), days=2) for kind in tempdirs.KINDS]
    new = aged(tempdirs.make("sandbox"), days=0.5)
    other = own_temp / "anniaudio-mutations"
    other.mkdir()
    aged(other, days=9)
    assert tempdirs.sweep() == len(old)
    assert sorted(own_temp.iterdir()) == sorted([new, other])


def test_sweep_leaves_a_folder_a_program_runs_in():
    """`python -m anniaudio sandbox` may run for days."""
    folder = aged(tempdirs.make("sandbox"), days=3)
    wait = [sys.executable, "-c", "print('up', flush=True); input()"]
    p = subprocess.Popen(wait, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert p.stdout.readline().strip() == b"up"
        assert tempdirs.sweep() == 0
        assert (folder / "logs" / "mixer.log").read_text() == "old"
    finally:
        p.communicate(b"\n", timeout=10)
    # Windows can hold the folder for a moment longer; every sweep tries again.
    deadline = time.monotonic() + 10
    while folder.parent.exists() and tempdirs.sweep() == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not list(folder.parent.iterdir())


def test_sweep_does_a_part_at_a_time(own_temp):
    for _ in range(5):
        aged(tempdirs.make("watch"), days=2)
    assert tempdirs.sweep(most=3) == 3
    assert len(list(own_temp.iterdir())) == 2


def test_a_sandbox_that_never_ran_leaves_nothing(own_temp, tmp_path):
    SandboxMixer().stop()
    with pytest.raises(SandboxError), SandboxMixer(exe=tmp_path / "missing.exe"):
        pass
    assert list(own_temp.iterdir()) == []
