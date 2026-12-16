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

"""The GUI and the shared C# client against the sandbox mixer.

Skipped until the GUI is built: dotnet build gui/AnniAudio.slnx -c Release.
"""

from collections.abc import Iterator

import httpx
import pytest

from anniaudio.paths import client_tests_path, gui_path


@pytest.fixture(scope="session")
def gui_exe():
    exe = gui_path()
    if not exe.exists():
        pytest.skip(f"GUI not built: {exe} (dotnet build gui/AnniAudio.slnx -c Release)")
    return exe


@pytest.fixture(scope="session")
def client_tests_exe():
    exe = client_tests_path()
    if not exe.exists():
        pytest.skip(f"client tests not built: {exe} (dotnet build gui/AnniAudio.slnx -c Release)")
    return exe


@pytest.fixture
def mixer(sandbox, render_device) -> Iterator[httpx.Client]:
    """The sandbox with two groups, a muted output at 0 % and a scene."""
    with httpx.Client(base_url=sandbox.base_url, timeout=10) as c:
        s = c.get("/api/state").json()
        for g in s["groups"]:
            c.delete(f"/api/groups/{g['id']}")
        for o in s["outputs"]:
            c.request("DELETE", "/api/outputs", json={"name": o["name"]})
        r = c.post("/api/outputs", json={"name": render_device})
        assert r.status_code == 201, r.text
        r = c.post("/api/outputs/master", json={"name": render_device, "volume": 0, "muted": True})
        assert r.status_code == 200, r.text
        for body in (
            {"name": "Music", "color": "#22c55e", "outputIds": [render_device], "volume": 70},
            {"name": "Chat", "color": "#8b5cf6", "muted": True},
        ):
            assert c.post("/api/groups", json=body).status_code == 201
        assert c.post("/api/scenes/save", json={"name": "gui-test"}).status_code in (200, 201)
        yield c
