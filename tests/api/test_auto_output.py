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

"""The automatic output's API: its order, which devices may play it, choosing one.

A sandbox never adds the automatic output itself: it would open a real device
(it never plays on a virtual cable). Choosing a device only changes the
sandbox's order; the ranking is tested in the C++ unit tests.
"""

from __future__ import annotations

AUTO = "Automatic output"


def test_state_and_endpoints_describe_it(api) -> None:
    s = api.get("/api/state").json()
    auto = s["autoOutput"]
    assert auto["name"] == AUTO
    assert isinstance(auto["order"], list) and isinstance(auto["device"], str)
    eps = api.get("/api/endpoints").json()
    eps = eps if isinstance(eps, list) else eps["endpoints"]
    for e in eps:
        assert isinstance(e["canFollow"], bool) and isinstance(e["formFactor"], int)
        if (
            not e["isRender"]
            or e["bus"].upper() == "ROOT"
            or "virtual audio cable" in e["name"].lower()
        ):
            assert not e["canFollow"], e
    # The order holds only devices that may play it.
    names = {e["name"] for e in eps if e["canFollow"]}
    assert auto["device"] == "" or auto["device"] in names
    assert auto["device"] == "" or auto["device"] in auto["order"]


def test_choosing_a_device(api, cable_device) -> None:
    for body in ({}, {"device": ""}, {"device": 5}):
        assert api.post("/api/outputs/auto", json=body).status_code == 400
    r = api.post("/api/outputs/auto", json={"device": cable_device})
    assert r.status_code == 400 and "virtual cable" in r.json()["error"]
    r = api.post("/api/outputs/auto", json={"device": "No Such Device"})
    assert r.status_code == 400

    eps = api.get("/api/endpoints").json()
    eps = eps if isinstance(eps, list) else eps["endpoints"]
    real = [e["name"] for e in eps if e["canFollow"]]
    if not real:
        return
    last = real[-1]
    r = api.post("/api/outputs/auto", json={"device": last.upper()})  # any case
    assert r.status_code == 200, r.text
    assert r.json()["device"] == last and r.json()["order"][0] == last
    assert api.get("/api/state").json()["autoOutput"]["device"] == last
