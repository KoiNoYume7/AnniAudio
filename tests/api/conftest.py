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

import httpx
import pytest


def reset(client: httpx.Client) -> None:
    client.put("/api/single-cable", json={"device": "", "defaultGroup": "", "restoreDefault": ""})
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
