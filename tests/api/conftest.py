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

import os
import shutil
import subprocess

import httpx
import pytest
from helpers import no_device, test_cable

from anniaudio.paths import engine_path
from anniaudio.sandbox import one_device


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
    # An engine that looks for memory errors is slower (ANNI_TEST_TIMEOUT=60).
    timeout = float(os.environ.get("ANNI_TEST_TIMEOUT", "10"))
    with httpx.Client(base_url=sandbox.base_url, timeout=timeout) as client:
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
def cable_device(endpoints, render_device):
    """A virtual cable's playback side that the live mixer does not use, and
    that is not also the output the tests play into."""
    cable, why = test_cable(endpoints)
    if not cable:
        no_device(why)
    if cable == render_device:
        no_device(f"{cable} is the only playback device")
    return cable


@pytest.fixture(scope="session")
def both_outputs(render_device, cable_device):
    """For tests that play into both at the same time."""
    if one_device(render_device, cable_device):
        no_device("needs two outputs at once; this virtual cable can only play one")


@pytest.fixture(scope="session")
def cable_not_default(endpoints, cable_device):
    """The test cable, for tests that need another device to be the default."""
    if next(e for e in endpoints if e["isRender"] and e["name"] == cable_device)["isDefault"]:
        no_device(f"{cable_device} is the Windows default output")
    return cable_device


@pytest.fixture(scope="session")
def cable_capture(endpoints, cable_device):
    """The recording side of cable_device: the same name (Virtual Audio Cable),
    or the one in ANNI_TEST_CABLE_CAPTURE (VB-CABLE: "Input" and "Output")."""
    wanted = (os.environ.get("ANNI_TEST_CABLE_CAPTURE") or cable_device).lower()
    for e in endpoints:
        if not e["isRender"] and e["name"].lower() == wanted:
            return e["name"]
    no_device(f"no recording device named like {cable_device}")


@pytest.fixture
def silent_player(tmp_path):
    """start(exe name, device): a uniquely named app playing silence on device."""
    if os.environ.get("ANNI_TEST_DEVICES") == "1":
        pytest.skip("a program plays on Windows' devices, not on the engine's test devices")
    exe = engine_path().parent / "anniaudio-silent-player.exe"
    if not exe.exists():
        pytest.skip(f"test helper not built: {exe}")
    procs = []
    for dll in exe.parent.glob("clang_rt.asan*.dll"):  # an ANNI_ASAN build needs it
        shutil.copy(dll, tmp_path)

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
