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

"""Per-app volume: an input's own volume and mute, and Windows' per-app volume.

Windows' per-app volume is only set on the test's own silent player (playing
silence on a cable the live mixer does not use), never on a real app.
"""

from __future__ import annotations

import uuid

from helpers import find, read_config, state, wait_for


def add_input(api, **kw):
    body = {"name": "In", "type": "device", "source": "x"} | kw
    r = api.post("/api/inputs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_input_volume_and_mute(api, sandbox):
    i = add_input(api)
    assert i["volume"] == 100 and i["muted"] is False

    r = api.post(f"/api/inputs/{i['id']}/level", json={"volume": 40})
    assert r.status_code == 200, r.text
    assert r.json()["volume"] == 40 and r.json()["muted"] is False
    r = api.post(f"/api/inputs/{i['id']}/level", json={"muted": True})
    assert r.json()["volume"] == 40 and r.json()["muted"] is True

    # A PATCH of something else keeps them; a PATCH can set them too.
    r = api.patch(f"/api/inputs/{i['id']}", json={"name": "Renamed"})
    assert r.status_code == 200, r.text
    assert r.json()["volume"] == 40 and r.json()["muted"] is True
    r = api.patch(f"/api/inputs/{i['id']}", json={"volume": 150, "muted": False})
    assert r.json()["volume"] == 150 and r.json()["muted"] is False

    def saved():
        cfg = find(read_config(sandbox)["inputs"], name="Renamed")
        return cfg and cfg["volume"] == 150 and cfg["muted"] is False

    assert wait_for(saved)
    assert find(state(api)["inputs"], id=i["id"])["volume"] == 150

    # Created with a level.
    j = add_input(api, name="Quiet", volume=10, muted=True)
    assert j["volume"] == 10 and j["muted"] is True


def test_input_level_validation(api):
    i = add_input(api)
    for body in ({}, {"volume": -1}, {"volume": 201}, {"volume": "50"}, {"muted": 1}):
        assert api.post(f"/api/inputs/{i['id']}/level", json=body).status_code == 400, body
    assert api.post("/api/inputs/99999/level", json={"volume": 50}).status_code == 404
    assert api.patch(f"/api/inputs/{i['id']}", json={"volume": 300}).status_code == 400


def test_windows_app_volume(api, cable_device, silent_player):
    name = f"anni-vol-{uuid.uuid4().hex[:8]}.exe"
    p = silent_player(name, cable_device)

    def app():
        apps = api.get("/api/applications").json()["applications"]
        return next((a for a in apps if a["processId"] == p.pid), None)

    assert wait_for(app, timeout=10), "the silent player has no audio session"
    r = api.post("/api/applications/volume", json={"processId": p.pid, "volume": 35})
    assert r.status_code == 200, r.text
    assert abs(r.json()["volume"] - 0.35) < 0.01
    r = api.post("/api/applications/volume", json={"processId": p.pid, "muted": True})
    assert r.json()["isMuted"] is True
    assert wait_for(lambda: (a := app()) and a["isMuted"] and abs(a["volume"] - 0.35) < 0.01)
    r = api.post(
        "/api/applications/volume", json={"processId": p.pid, "volume": 100, "muted": False}
    )
    assert r.json()["isMuted"] is False and r.json()["volume"] == 1.0


def test_windows_app_volume_validation(api):
    for body in (
        {},
        {"processId": 1},
        {"processId": -1, "volume": 5},
        {"processId": 1, "volume": 101},
        {"processId": 1, "muted": "yes"},
    ):
        assert api.post("/api/applications/volume", json=body).status_code == 400, body
    r = api.post("/api/applications/volume", json={"processId": 4294967295, "volume": 50})
    assert r.status_code == 404
