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

"""Application inputs that follow an executable name across restarts.

A copy of ping.exe under a unique name stands in for an app: it plays nothing,
but process loopback capture attaches to it like to any other process.
"""

import os
import shutil
import subprocess
import uuid
from pathlib import Path

import httpx
import pytest
from helpers import find, state, wait_for

from anniaudio.sandbox import SandboxMixer

PING = Path(r"C:\Windows\System32\PING.EXE")


@pytest.fixture
def fake_app(tmp_path):
    """(exe name, start()) for a stand-in app; started copies are killed afterwards."""
    exe = f"annitest-{uuid.uuid4().hex[:8]}.exe"
    path = tmp_path / exe
    shutil.copyfile(PING, path)
    procs: list[subprocess.Popen] = []

    def start() -> subprocess.Popen:
        p = subprocess.Popen(
            [str(path), "-n", "120", "127.0.0.1"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        procs.append(p)
        return p

    yield exe, start
    for p in procs:
        p.kill()
        p.wait()


def app_input(api, iid):
    return find(state(api)["inputs"], id=iid)


@pytest.mark.slow
def test_application_input_follows_the_app(api, out, fake_app):
    if os.environ.get("ANNI_TEST_DEVICES") == "1":
        # GitHub's machine for these tests has no sound at all (seen 2026-12-31).
        pytest.skip("recording a program needs Windows' own sound, not test devices")
    exe, start = fake_app
    r = api.post("/api/inputs", json={"name": "App", "type": "application", "source": exe})
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]})

    # Not running yet: offline, like an unplugged device, not an error.
    inp = wait_for(lambda: (i := app_input(api, iid))["status"] == "offline" and i, 5)
    assert inp and "is not running" in inp["error"] and inp["pid"] == 0

    first = start()
    inp = wait_for(lambda: (i := app_input(api, iid))["status"] == "active" and i, 8)
    assert inp, app_input(api, iid)
    assert inp["pid"] == first.pid and inp["source"] == exe

    first.kill()
    first.wait()
    assert wait_for(lambda: app_input(api, iid)["status"] == "offline", 8), app_input(api, iid)

    second = start()
    inp = wait_for(lambda: (i := app_input(api, iid))["pid"] == second.pid and i, 8)
    assert inp and inp["status"] == "active", app_input(api, iid)


@pytest.mark.parametrize("source", ["spotify", r"C:\Games\game.exe", "dir/game.exe", ".exe"])
def test_application_source_must_be_exe_or_pid(api, source):
    r = api.post("/api/inputs", json={"name": "A", "type": "application", "source": source})
    assert r.status_code == 400, r.text
    assert "executable name" in r.json()["error"]


def test_pid_inputs_are_migrated_to_exe_names(fake_app):
    """Configs before 0.7.0 stored application inputs by process id."""
    exe, start = fake_app
    running = start()
    cfg = {
        "inputs": [
            {"id": 1, "name": "Running", "type": "application", "source": str(running.pid)},
            {"id": 2, "name": "brave.exe", "type": "application", "source": "4294967281"},
            {"id": 3, "name": "Unknown", "type": "application", "source": "4294967285"},
        ],
        "groups": [],
        "outputs": [],
    }
    with SandboxMixer(config=cfg) as sb:
        inputs = httpx.get(sb.base_url + "/api/state", timeout=10).json()["inputs"]
    sources = {i["name"]: i["source"] for i in inputs}
    assert sources == {"Running": exe, "brave.exe": "brave.exe", "Unknown": "4294967285"}
