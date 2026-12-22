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

"""Fixtures for the mixer control API suite.

Every test talks to a sandbox mixer (own process, free port, temp config); the
live mixer on 8850 and config/mixers/main.json are never touched. Outputs are
added muted at 0% master, so nothing is audible.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import httpx
import pytest

from anniaudio.paths import engine_path, live_config_path

CABLE_HINTS = ("virtual audio cable", "vb-audio", "cable input")
LIVE = "http://127.0.0.1:8850"


def live_cable_use() -> set[str]:
    """The cables the live mixer relies on: its single cable and its mic cable.
    Tests leave them alone: a test player on the live single cable would be
    added to the live mixer, and test audio on the mic cable would reach apps
    as the user's mic. Read-only: a GET of the live state, or while no mixer
    runs (the user rebuilding it) the live config file, so a stopped mixer's
    cables are left alone too (until 0.13.9 they counted as free)."""
    try:
        s = httpx.get(LIVE + "/api/state", timeout=2).json()
    except (httpx.HTTPError, ValueError):
        try:
            s = json.loads(live_config_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return set()
    if not isinstance(s, dict):
        return set()
    used: set[str] = set()
    for key, field in (("singleCable", "device"), ("micPath", "output")):
        name = (s.get(key) or {}).get(field, "")
        if name:
            used.add(name.lower())
    return used


def reset(client: httpx.Client) -> None:
    client.put("/api/single-cable", json={"device": "", "defaultGroup": "", "restoreDefault": ""})
    client.put("/api/mic-path", json={"group": "", "restoreDefault": ""})
    s = client.get("/api/state").json()
    for g in s["groups"]:
        client.delete(f"/api/groups/{g['id']}")
    for i in s["inputs"]:
        client.delete(f"/api/inputs/{i['id']}")
    for o in s["outputs"]:
        client.request("DELETE", "/api/outputs", json={"name": o["name"]})


@pytest.fixture
def api(sandbox):
    """HTTP client against a sandbox whose state is empty at test start."""
    with httpx.Client(base_url=sandbox.base_url, timeout=10) as client:
        reset(client)
        yield client
    assert sandbox.alive(), f"mixer died during the test:\n{sandbox.output()}"


@pytest.fixture
def out(api, render_device):
    """A muted output at 0% master."""
    r = api.post("/api/outputs", json={"name": render_device})
    assert r.status_code == 201, r.text
    r = api.post("/api/outputs/master", json={"name": render_device, "volume": 0, "muted": True})
    assert r.status_code == 200, r.text
    return render_device


@pytest.fixture(scope="session")
def cable_device(endpoints):
    """A virtual cable's playback side that the live mixer does not use."""
    renders = [e for e in endpoints if e["isRender"]]
    wanted = os.environ.get("ANNI_TEST_CABLE")
    if wanted:
        names = [e["name"] for e in renders if e["name"] == wanted]
    else:
        names = [e["name"] for e in renders if any(h in e["name"].lower() for h in CABLE_HINTS)]
    if not names:
        pytest.skip("no virtual cable installed (set ANNI_TEST_CABLE to use another output)")
    used = live_cable_use()
    free = [n for n in names if n.lower() not in used]
    if not free:
        pytest.skip(f"every virtual cable is in use by the live mixer: {', '.join(names)}")
    return free[0]


@pytest.fixture
def silent_player(tmp_path):
    """start(exe name, device): a uniquely named app playing silence on device."""
    exe = engine_path().parent / "anniaudio-silent-player.exe"
    if not exe.exists():
        pytest.skip(f"test helper not built: {exe}")
    procs = []

    def start(name, device, seconds=60):
        path = tmp_path / name
        shutil.copyfile(exe, path)
        p = subprocess.Popen(
            [str(path), device, str(seconds)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        procs.append(p)
        return p

    yield start
    for p in procs:
        p.kill()
        p.wait()
