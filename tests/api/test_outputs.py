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

import pytest
from helpers import find, state, wait_for


def output(api, name):
    return find(state(api)["outputs"], name=name)


def test_add_output_starts_idle(api, out):
    o = output(api, out)
    assert o["status"] == "idle", "no group routed here yet"
    assert o["muted"] is True and o["master"] == 0


def test_add_duplicate_output(api, out):
    assert api.post("/api/outputs", json={"name": out}).status_code == 409
    assert sum(o["name"] == out for o in state(api)["outputs"]) == 1


def test_add_missing_output_explains(api):
    r = api.post("/api/outputs", json={"name": "No Such Device 123"})
    assert r.status_code == 400
    assert "not connected" in r.json()["error"]


def test_master_unknown_output_is_404_not_crash(api, sandbox):
    # Regression: this used to crash the whole mixer (iterator mismatch).
    for _ in range(5):
        r = api.post("/api/outputs/master", json={"name": "Nope", "volume": 10})
        assert r.status_code == 404
    assert sandbox.alive()


@pytest.mark.parametrize(
    "body",
    [
        {"volume": -1},
        {"volume": 201},
        {"volume": "10"},
        {"muted": "yes"},
        {},
    ],
)
def test_master_validation(api, out, body):
    assert api.post("/api/outputs/master", json={"name": out} | body).status_code == 400


def test_master_volume_and_mute(api, out):
    r = api.post("/api/outputs/master", json={"name": out, "volume": 25})
    assert r.status_code == 200
    assert r.json() == {
        "name": out,
        "master": pytest.approx(25),
        "muted": True,
        "windowsVolume": True,
        "windowsVolumeActive": False,
        "latencyMs": 0,
    }
    o = output(api, out)
    assert o["master"] == pytest.approx(25) and o["muted"] is True


def test_output_active_when_routed(api, out):
    gid = api.post("/api/groups", json={"name": "G", "outputIds": [out]}).json()["id"]
    assert wait_for(lambda: output(api, out)["status"] == "active")
    api.patch(f"/api/groups/{gid}", json={"outputIds": []})
    assert wait_for(lambda: output(api, out)["status"] == "idle")


def test_output_restarts_after_reroute(api, out):
    # Regression: stopping an output released its device, so routing a group
    # back to it left it silent until the mixer restarted.
    gid = api.post("/api/groups", json={"name": "G", "outputIds": [out]}).json()["id"]
    for _ in range(3):
        api.patch(f"/api/groups/{gid}", json={"outputIds": []})
        assert wait_for(lambda: output(api, out)["status"] == "idle")
        api.patch(f"/api/groups/{gid}", json={"outputIds": [out]})
        assert wait_for(lambda: output(api, out)["status"] == "active"), output(api, out)


def test_delete_output_disconnects_groups(api, out):
    gid = api.post("/api/groups", json={"name": "G", "outputIds": [out]}).json()["id"]
    assert api.request("DELETE", "/api/outputs", json={"name": out}).status_code == 204
    assert find(state(api)["groups"], id=gid)["outputIds"] == []
    assert api.request("DELETE", "/api/outputs", json={"name": out}).status_code == 404


def test_sound_test_refuses_bad_requests(api, out):
    # Every case is refused before anything plays (the output stays muted).
    r = api.post("/api/outputs/sound-test", json={})
    assert r.status_code == 400
    r = api.post("/api/outputs/sound-test", json={"name": "No Such Output 123"})
    assert r.status_code == 404
    r = api.post("/api/outputs/sound-test", json={"name": out, "level": 0})
    assert r.status_code == 400
    r = api.post("/api/outputs/sound-test", json={"name": out, "level": 150})
    assert r.status_code == 400
    r = api.post("/api/outputs/sound-test", json={"name": out, "input": 5})
    assert r.status_code == 400
    r = api.post("/api/outputs/sound-test", content=b"not json")
    assert r.status_code == 400
    r = api.post("/api/outputs/sound-test", json={"name": out})
    assert r.status_code == 409 and "muted" in r.json()["error"]
    o = output(api, out)
    assert o["soundTest"] is None
    assert o["status"] == "idle", "a refused test does not start the output"


def test_measured_latency_fields(api, out):
    o = output(api, out)
    assert o["pathMs"] == 0, "nothing plays here"
    assert "soundTest" in o
