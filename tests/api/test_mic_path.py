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

"""Mic path (/api/mic-path) and output latency.

These use a virtual cable the live mixer does not rely on (see cable_device).
The mic group has no microphone in it, so the sandbox only writes *silence* to
the cable. The Windows default recording device is never changed: only the
validation of POST /api/endpoints/default is exercised.
"""

import pytest
from helpers import find, read_config, state, wait_for


@pytest.fixture(scope="session")
def cable_capture(endpoints, cable_device):
    """The recording side of cable_device (Virtual Audio Cable: the same name)."""
    for e in endpoints:
        if not e["isRender"] and e["name"].lower() == cable_device.lower():
            return e["name"]
    pytest.skip(f"no recording device named like {cable_device}")


@pytest.fixture
def mic_group(api):
    return api.post("/api/groups", json={"name": "Mic"}).json()["id"]


def output(api, name):
    return find(state(api)["outputs"], name=name)


def test_off_by_default(api):
    r = api.get("/api/mic-path")
    assert r.status_code == 200
    assert r.json()["enabled"] is False
    assert r.json()["problems"] == []
    assert state(api)["micPath"]["enabled"] is False


def test_validation(api, mic_group, cable_device, cable_capture):
    put = lambda **b: api.put("/api/mic-path", json=b)  # noqa: E731
    full = {"group": "Mic", "output": cable_device, "capture": cable_capture}
    assert put(**(full | {"group": "Nope"})).status_code == 400
    assert put(**(full | {"output": "No Such Device 123"})).status_code == 400
    assert put(**(full | {"capture": "No Such Mic 123"})).status_code == 400
    assert put(**(full | {"capture": ""})).status_code == 400
    assert put(group=5).status_code == 400
    assert api.put("/api/mic-path", content="nope").status_code == 400
    assert api.get("/api/mic-path").json()["enabled"] is False


def test_turn_on_sets_up_the_cable(api, mic_group, cable_device, cable_capture, sandbox):
    r = api.put(
        "/api/mic-path", json={"group": "mic", "output": cable_device, "capture": cable_capture}
    )
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["enabled"] and j["group"] == "Mic"  # the group's own spelling
    assert j["capture"] == cable_capture and j["capturePresent"]
    assert j["latencyMs"] == 0  # automatic: the lowest that works
    assert "'Mic' has no microphone in it" in j["problems"]

    # The engine added the cable as an output and routed the group to it; it
    # plays (silence: no mic in the group).
    o = output(api, cable_device)
    assert o is not None and o["latencyMs"] == 0
    assert cable_device in find(state(api)["groups"], name="Mic")["outputIds"]
    assert wait_for(lambda: output(api, cable_device)["status"] == "active")
    assert wait_for(lambda: 0 < output(api, cable_device)["bufferMs"] <= 45, timeout=5)

    def saved():
        cfg = read_config(sandbox)
        return cfg.get("micPath", {}).get("group") == "Mic"

    assert wait_for(saved)

    # Off clears the setting only: the output and the route stay.
    r = api.put("/api/mic-path", json={"group": ""})
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert output(api, cable_device) is not None
    assert cable_device in find(state(api)["groups"], name="Mic")["outputIds"]


def test_signal_check_reads_the_recording_side(api, mic_group, cable_device, cable_capture):
    """The engine reads the cable's recording side. With no microphone in the
    group only silence is sent, so the verdict is "quiet" (nothing to
    compare); the ok/missing verdicts are unit-tested on the engine side."""
    path = {"group": "Mic", "output": cable_device, "capture": cable_capture}
    assert api.put("/api/mic-path", json=path).status_code == 200
    j = wait_for(lambda: (s := api.get("/api/mic-path").json())["signal"] == "quiet" and s, 5)
    assert j, api.get("/api/mic-path").json()
    # Nothing is sent. receivedPeak is not checked: a cable that is also the
    # Windows default output carries every app's audio on its recording side.
    assert j["sentPeak"] == 0
    assert not any("does not come out" in p for p in j["problems"])
    # Off: no check.
    j = api.put("/api/mic-path", json={"group": ""}).json()
    assert j["signal"] == ""


def test_keeps_a_latency_already_set(api, mic_group, cable_device, cable_capture):
    api.post("/api/outputs", json={"name": cable_device})
    api.post("/api/outputs/master", json={"name": cable_device, "latencyMs": 50})
    r = api.put(
        "/api/mic-path", json={"group": "Mic", "output": cable_device, "capture": cable_capture}
    )
    assert r.json()["latencyMs"] == 50


def test_problems_and_rename(api, mic_group, cable_device, cable_capture):
    api.put(
        "/api/mic-path", json={"group": "Mic", "output": cable_device, "capture": cable_capture}
    )
    api.patch(f"/api/groups/{mic_group}", json={"muted": True, "name": "Voice"})
    j = api.get("/api/mic-path").json()
    assert j["group"] == "Voice"
    assert "'Voice' is muted" in j["problems"]
    api.post("/api/outputs/master", json={"name": cable_device, "muted": True})
    assert f"'{cable_device}' is muted" in api.get("/api/mic-path").json()["problems"]
    api.request("DELETE", "/api/outputs", json={"name": cable_device})
    j = api.get("/api/mic-path").json()
    assert f"'{cable_device}' is not a mixer output" in j["problems"]


def test_the_mic_cable_is_not_the_single_cable(api, mic_group, cable_device, cable_capture):
    r = api.put(
        "/api/mic-path", json={"group": "Mic", "output": cable_device, "capture": cable_capture}
    )
    assert r.status_code == 200
    # It is now a mixer output, which the single cable must not be either.
    r = api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "Mic"})
    assert r.status_code == 400

    api.put("/api/mic-path", json={"group": ""})
    api.request("DELETE", "/api/outputs", json={"name": cable_device})
    assert (
        api.put(
            "/api/single-cable", json={"device": cable_device, "defaultGroup": "Mic"}
        ).status_code
        == 200
    )
    r = api.put(
        "/api/mic-path", json={"group": "Mic", "output": cable_device, "capture": cable_capture}
    )
    assert r.status_code == 400
    assert "single cable" in r.json()["error"]


def test_latency_validation(api, out):
    for bad in (5, 201, -1, "30", None):
        r = api.post("/api/outputs/master", json={"name": out, "latencyMs": bad})
        assert r.status_code == 400, bad
    for ok in (0, 10, 200, 30):
        r = api.post("/api/outputs/master", json={"name": out, "latencyMs": ok})
        assert r.status_code == 200 and r.json()["latencyMs"] == ok
    assert output(api, out)["latencyMs"] == 30
    r = api.post("/api/outputs/master", json={"name": "No Such Output", "latencyMs": 30})
    assert r.status_code == 404


def test_latency_is_what_is_queued(api, cable_device):
    """Automatic (0) keeps little queued at the device (two periods, or a
    short-period device's small buffer), 200 keeps the whole device buffer.
    Measured on the cable, playing silence."""
    api.post("/api/outputs", json={"name": cable_device})
    api.post("/api/groups", json={"name": "Probe", "outputIds": [cable_device]})
    assert wait_for(lambda: output(api, cable_device)["status"] == "active")
    assert output(api, cable_device)["latencyMs"] == 0
    assert wait_for(lambda: 0 < output(api, cable_device)["bufferMs"] <= 45, timeout=5)
    api.post("/api/outputs/master", json={"name": cable_device, "latencyMs": 200})
    assert wait_for(lambda: output(api, cable_device)["bufferMs"] > 150, timeout=5)
    api.post("/api/outputs/master", json={"name": cable_device, "latencyMs": 0})
    assert wait_for(lambda: 0 < output(api, cable_device)["bufferMs"] <= 45, timeout=5)
    o = output(api, cable_device)
    assert "sourceMs" in o and "driftPpm" in o
    assert o["periodMs"] > 0 and isinstance(o["shortPeriod"], bool)
    assert o["glitches"] >= 0 and o["underruns"] >= 0


def test_default_recording_device_validation(api):
    """Only the refusals: a test never changes a Windows default device (the
    sandbox refuses every change, test_single_cable.py)."""
    r = api.post("/api/endpoints/default", json={"name": "No Such Mic 123", "capture": True})
    assert r.status_code == 403
    r = api.post("/api/endpoints/default", json={"name": "x", "capture": "yes"})
    assert r.status_code == 400
