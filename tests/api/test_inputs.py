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


def add_input(api, **kw):
    body = {"name": "In", "type": "device", "source": "x"} | kw
    return api.post("/api/inputs", json=body)


def test_add_device_input(api, capture_device):
    r = add_input(api, name="Mic", source=capture_device, denoise=True, eqPreset="voice")
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["name"] == "Mic" and j["denoise"] is True and j["eqPreset"] == "voice"
    assert j["status"] == "idle", "not routed anywhere yet"
    assert find(state(api)["inputs"], id=j["id"])


def test_routed_input_becomes_active(api, out, capture_device):
    iid = add_input(api, name="Mic", source=capture_device).json()["id"]
    r = api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]})
    assert r.status_code == 201, r.text
    inp = wait_for(lambda: find(state(api)["inputs"], id=iid, status="active"))
    assert inp, find(state(api)["inputs"], id=iid)
    assert inp["error"] == ""
    # The age of the captured audio when it arrives (0 until the first packet).
    assert 0 <= inp["captureMs"] < 1000


def test_missing_device_is_offline(api, out):
    """A device that is not connected is a normal state: offline, not error."""
    iid = add_input(api, name="Ghost", source="No Such Device 123").json()["id"]
    api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]})
    inp = find(state(api)["inputs"], id=iid)
    assert inp["status"] == "offline"
    assert "not connected" in inp["error"]


def test_error_clears_when_unrouted(api, out):
    iid = add_input(api, name="Ghost", source="No Such Device 123").json()["id"]
    gid = api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]}).json()[
        "id"
    ]
    api.patch(f"/api/groups/{gid}", json={"inputIds": []})
    assert find(state(api)["inputs"], id=iid)["status"] == "idle"


@pytest.mark.parametrize(
    "body,field",
    [
        ({"type": "nonsense"}, "type"),
        ({"eqPreset": "bass"}, "eqPreset"),
        ({"denoise": "yes"}, "denoise"),
        ({"azimuth": "left"}, "azimuth"),
        ({"name": 5}, "name"),
    ],
)
def test_add_input_validation(api, body, field):
    r = add_input(api, **body)
    assert r.status_code == 400
    assert field in r.json()["error"]


def test_add_input_requires_name_and_source(api):
    assert api.post("/api/inputs", json={"type": "device"}).status_code == 400
    assert api.post("/api/inputs", content=b"{not json").status_code == 400
    assert api.post("/api/inputs", json=[1, 2]).status_code == 400


def test_application_input(api):
    apps = api.get("/api/applications").json()["applications"]
    app = next((a for a in apps if not a["isSystem"] and not a["isInput"]), None)
    if app is None:
        pytest.skip("no application audio session running")
    r = add_input(api, name="App", type="application", source=str(app["processId"]))
    assert r.status_code == 201, r.text


def test_patch_is_partial(api, capture_device):
    iid = add_input(api, name="Mic", source=capture_device, eqPreset="voice").json()["id"]
    r = api.patch(f"/api/inputs/{iid}", json={"spatial": True, "azimuth": 45, "elevation": 10})
    assert r.status_code == 200, r.text
    j = r.json()
    assert (j["spatial"], j["azimuth"], j["elevation"], j["eqPreset"]) == (True, 45, 10, "voice")


def test_patch_validation_and_404(api, capture_device):
    iid = add_input(api, name="Mic", source=capture_device).json()["id"]
    assert api.patch(f"/api/inputs/{iid}", json={"type": "bogus"}).status_code == 400
    assert api.patch(f"/api/inputs/{iid}", json={"name": ""}).status_code == 400
    assert api.patch("/api/inputs/9999", json={"name": "x"}).status_code == 404


def test_direction(api, capture_device):
    iid = add_input(api, name="Mic", source=capture_device, spatial=True, elevation=10).json()["id"]
    r = api.post(f"/api/inputs/{iid}/direction", json={"azimuth": -90})
    assert r.status_code == 200
    assert (r.json()["azimuth"], r.json()["elevation"]) == (-90, 10)
    assert api.post(f"/api/inputs/{iid}/direction", json={"azimuth": "left"}).status_code == 400
    assert api.post(f"/api/inputs/{iid}/direction", json={}).status_code == 400
    assert api.post("/api/inputs/9999/direction", json={"azimuth": 0}).status_code == 404


@pytest.mark.slow
def test_direction_at_knob_rate(api, out, capture_device):
    iid = add_input(api, name="Mic", source=capture_device, spatial=True).json()["id"]
    api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]})
    for i in range(100):
        assert (
            api.post(
                f"/api/inputs/{iid}/direction", json={"azimuth": (i * 7) % 360 - 180}
            ).status_code
            == 200
        )


def test_delete_removes_from_groups(api, out, capture_device):
    iid = add_input(api, name="Mic", source=capture_device).json()["id"]
    gid = api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]}).json()[
        "id"
    ]
    assert api.delete(f"/api/inputs/{iid}").status_code == 204
    s = state(api)
    assert not find(s["inputs"], id=iid)
    assert find(s["groups"], id=gid)["inputIds"] == []
    assert api.delete(f"/api/inputs/{iid}").status_code == 404


def test_spatial_input_loads_hrtf(api, out, capture_device, sandbox):
    iid = add_input(api, name="Spatial", source=capture_device, spatial=True).json()["id"]
    api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]})
    assert wait_for(lambda: find(state(api)["inputs"], id=iid, status="active"))
    log = api.get("/api/logs", params={"limit": 200}).json()["entries"]
    assert any("'Spatial': spatial enabled" in e["message"] for e in log), [
        e["message"] for e in log if "Spatial" in e["message"]
    ]
