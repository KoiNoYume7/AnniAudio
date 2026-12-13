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
from helpers import find, state


def test_create_group(api, out):
    r = api.post(
        "/api/groups",
        json={
            "name": "Music",
            "color": "#ff00ff",
            "outputIds": [out],
            "volume": 70,
            "knobIndex": 3,
        },
    )
    assert r.status_code == 201, r.text
    g = r.json()
    assert (g["name"], g["color"], g["volume"], g["knobIndex"], g["outputIds"]) == (
        "Music",
        "#ff00ff",
        70,
        3,
        [out],
    )


def test_patch_group(api, out):
    gid = api.post("/api/groups", json={"name": "G", "outputIds": [out]}).json()["id"]
    r = api.patch(
        f"/api/groups/{gid}", json={"volume": 120, "muted": True, "outputGains": {out: 40}}
    )
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["volume"] == pytest.approx(120)
    assert g["muted"] is True
    assert g["outputGains"][out] == pytest.approx(40)
    assert g["name"] == "G", "partial update keeps other fields"


@pytest.mark.parametrize("vol", [-10, 200.5, 500, "50", None])
def test_volume_out_of_range_rejected(api, vol):
    gid = api.post("/api/groups", json={"name": "G"}).json()["id"]
    r = api.patch(f"/api/groups/{gid}", json={"volume": vol})
    assert r.status_code == 400
    assert find(state(api)["groups"], id=gid)["volume"] == 100
    assert api.post("/api/groups", json={"name": "H", "volume": vol}).status_code == 400


@pytest.mark.parametrize("vol", [0, 200])
def test_volume_bounds_accepted(api, vol):
    gid = api.post("/api/groups", json={"name": "G"}).json()["id"]
    assert api.patch(f"/api/groups/{gid}", json={"volume": vol}).status_code == 200


def test_send_gain_range(api, out):
    gid = api.post("/api/groups", json={"name": "G", "outputIds": [out]}).json()["id"]
    assert api.patch(f"/api/groups/{gid}", json={"outputGains": {out: 250}}).status_code == 400
    assert api.patch(f"/api/groups/{gid}", json={"outputGains": {out: "x"}}).status_code == 400
    assert api.patch(f"/api/groups/{gid}", json={"outputGains": [1]}).status_code == 400


def test_unknown_input_ids_rejected(api):
    r = api.post("/api/groups", json={"name": "G", "inputIds": [12345]})
    assert r.status_code == 404
    assert "12345" in r.json()["error"]
    gid = api.post("/api/groups", json={"name": "G"}).json()["id"]
    assert api.patch(f"/api/groups/{gid}", json={"inputIds": [12345]}).status_code == 404
    assert api.patch(f"/api/groups/{gid}", json={"inputIds": ["a"]}).status_code == 400


def test_wrong_types_rejected(api):
    gid = api.post("/api/groups", json={"name": "G"}).json()["id"]
    for body in (
        {"muted": "yes"},
        {"name": 1},
        {"outputIds": "x"},
        {"outputIds": [1]},
        {"knobIndex": "a"},
    ):
        assert api.patch(f"/api/groups/{gid}", json=body).status_code == 400, body


def test_empty_patch_rejected(api):
    gid = api.post("/api/groups", json={"name": "G"}).json()["id"]
    assert api.patch(f"/api/groups/{gid}", json={}).status_code == 400


def test_group_needs_name(api):
    assert api.post("/api/groups", json={}).status_code == 400


def test_knob_index_null_clears(api):
    gid = api.post("/api/groups", json={"name": "G", "knobIndex": 2}).json()["id"]
    assert api.patch(f"/api/groups/{gid}", json={"knobIndex": None}).json()["knobIndex"] is None


def test_delete_group(api):
    gid = api.post("/api/groups", json={"name": "G"}).json()["id"]
    assert api.delete(f"/api/groups/{gid}").status_code == 204
    assert api.delete(f"/api/groups/{gid}").status_code == 404
