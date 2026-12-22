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

"""Single-cable mode: apps playing on one virtual cable are put in groups.

The end-to-end test needs a virtual cable (a render device with "Virtual Audio
Cable", "VB-Audio" or "CABLE Input" in its name, or ANNI_TEST_CABLE). A test
helper writes *silence* to it, so nothing is ever heard.
"""

import json
import uuid

import pytest
from helpers import find, read_config, state, wait_for


@pytest.fixture
def rules(sandbox):
    """Writes the sandbox's app-rules.json; removed afterwards."""
    path = sandbox.dir / "config" / "app-rules.json"

    def write(data):
        path.write_text(json.dumps(data), encoding="utf-8")

    yield write
    path.unlink(missing_ok=True)


def group_id(api, name):
    r = api.post("/api/groups", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_off_by_default(api):
    sc = api.get("/api/single-cable").json()
    assert sc["enabled"] is False and sc["device"] == ""
    assert sc["problems"] == [] and sc["unassigned"] == []
    assert state(api)["singleCable"]["enabled"] is False
    # Keeping the cable the Windows default (0.13.8): on by default, idle while off.
    assert sc["keepDefault"] is True
    assert sc["keeper"]["state"] == "off" and sc["keeper"]["tookBack"] == 0
    assert state(api)["singleCable"]["keeper"] == "off"


def test_keep_default_is_saved_and_checked(api, sandbox):
    """The setting is a boolean, saved with the config; no cable needed."""
    r = api.put("/api/single-cable", json={"keepDefault": "yes"})
    assert r.status_code == 400 and "keepDefault" in r.json()["error"]
    r = api.put("/api/single-cable", json={"keepDefault": False})
    assert r.status_code == 200, r.text
    assert r.json()["keepDefault"] is False
    # Off is off at once: it said "waiting" until the next pass, up to 2 s (0.13.11).
    assert r.json()["keeper"]["state"] == "off"
    assert wait_for(lambda: read_config(sandbox).get("singleCable", {}).get("keepDefault") is False)
    r = api.put("/api/single-cable", json={"keepDefault": True})
    assert r.json()["keepDefault"] is True and r.json()["keeper"]["state"] == "off"
    assert wait_for(lambda: read_config(sandbox).get("singleCable", {}).get("keepDefault") is True)


def test_a_sandbox_never_changes_a_windows_default(api):
    """Test and sandbox mixers run with --no-default-changes: any default
    change is refused before the device is even looked up (so this test
    could not change a default even if the guard broke: the name is unknown)."""
    for capture in (False, True):
        r = api.post(
            "/api/endpoints/default", json={"name": "No Such Device 123", "capture": capture}
        )
        assert r.status_code == 403, r.text
        assert "--no-default-changes" in r.json()["error"]


def test_needs_an_existing_default_group(api, cable_device):
    r = api.put("/api/single-cable", json={"device": cable_device})
    assert r.status_code == 400 and "default group" in r.json()["error"]
    r = api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "Nope"})
    assert r.status_code == 400 and "does not exist" in r.json()["error"]


def test_device_must_be_a_connected_output(api):
    group_id(api, "System")
    r = api.put("/api/single-cable", json={"device": "No Such Cable", "defaultGroup": "System"})
    assert r.status_code == 400 and "not a connected output" in r.json()["error"]


def test_the_cable_must_not_be_a_mixer_output(api, cable_device):
    group_id(api, "System")
    api.post("/api/outputs", json={"name": cable_device})
    api.post("/api/outputs/master", json={"name": cable_device, "volume": 0, "muted": True})
    r = api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "System"})
    assert r.status_code == 400 and "mixer output" in r.json()["error"]


def test_a_cable_that_is_not_the_default_is_not_taken(api, cable_device):
    """Turning the mode on never makes the cable the default by itself: the
    keeper only takes back a default that moved away from the cable."""
    group_id(api, "System")
    r = api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "System"})
    assert r.status_code == 200, r.text
    assert r.json()["isDefault"] is False  # the test cable is never the default
    # The next maintenance pass (every 2 s) looks at it and only waits.
    assert wait_for(lambda: api.get("/api/single-cable").json()["keeper"]["state"] == "waiting")
    assert api.get("/api/single-cable").json()["keeper"]["tookBack"] == 0
    api.put("/api/single-cable", json={"device": ""})


@pytest.mark.parametrize(("keep", "expected"), [(True, "not-allowed"), (False, "off")])
def test_a_config_loaded_at_startup_keeps_the_cable_the_default(cable_device, keep, expected):
    """0.13.9: one-cable mode loaded with keepDefault on counts as agreed, so a
    default that moved while the engine was not running is taken back. The
    test cable is not the default and a sandbox may not change it: the keeper
    says it would (not-allowed), instead of waiting to see the cable as the
    default first as 0.13.8 did."""
    import httpx

    from anniaudio.sandbox import SandboxMixer

    cfg = {
        "inputs": [],
        "groups": [{"id": 1, "name": "System", "inputIds": [], "outputIds": []}],
        "outputs": [],
        "singleCable": {"device": cable_device, "defaultGroup": "System", "keepDefault": keep},
    }
    with SandboxMixer(config=cfg) as sb:

        def keeper():
            return httpx.get(sb.base_url + "/api/single-cable", timeout=10).json()["keeper"]

        if httpx.get(sb.base_url + "/api/single-cable", timeout=10).json()["isDefault"]:
            pytest.skip(f"{cable_device} is the Windows default output right now")
        assert wait_for(lambda: keeper()["state"] == expected)
        assert keeper()["tookBack"] == 0


def test_turn_on_and_off(api, sandbox, cable_device):
    group_id(api, "System")
    r = api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "system"})
    assert r.status_code == 200, r.text
    sc = r.json()
    assert sc["enabled"] and sc["present"] and sc["defaultGroup"] == "System"
    if not sc["isDefault"]:
        assert any("not the Windows default" in p for p in sc["problems"])
    st = state(api)["singleCable"]  # compare what matters: the block grows (0.13.8 keeper)
    assert (st["device"], st["defaultGroup"], st["enabled"]) == (cable_device, "System", True)
    saved = wait_for(
        lambda: read_config(sandbox).get("singleCable", {}).get("device") == cable_device
    )
    assert saved

    r = api.put("/api/single-cable", json={"device": ""})
    assert r.status_code == 200 and r.json()["enabled"] is False


def test_default_group_follows_a_rename(api, cable_device):
    gid = group_id(api, "System")
    api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "System"})
    api.patch(f"/api/groups/{gid}", json={"name": "Everything"})
    assert api.get("/api/single-cable").json()["defaultGroup"] == "Everything"
    api.delete(f"/api/groups/{gid}")
    problems = api.get("/api/single-cable").json()["problems"]
    assert any("'Everything' does not exist" in p for p in problems)


def test_apps_on_the_cable_are_put_in_groups(api, rules, cable_device, silent_player):
    tag = uuid.uuid4().hex[:6]
    ruled, other, ignored = (f"anni-{tag}-{n}.exe" for n in ("music", "other", "ignored"))
    rules({"rules": [{"match": f"anni-{tag}-mus*.exe", "group": "Music"}], "ignore": [ignored]})
    music, system = group_id(api, "Music"), group_id(api, "System")
    r = api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "System"})
    assert r.status_code == 200, r.text

    for name in (ruled, other, ignored):
        silent_player(name, cable_device)

    def inputs_by_source():
        return {i["source"]: i for i in state(api)["inputs"]}

    got = wait_for(lambda: {ruled, other} <= inputs_by_source().keys() and inputs_by_source(), 10)
    assert got, state(api)["inputs"]
    s = state(api)
    assert got[ruled]["id"] in find(s["groups"], id=music)["inputIds"]
    assert got[other]["id"] in find(s["groups"], id=system)["inputIds"]
    assert got[ruled]["type"] == "application" and got[ruled]["name"] == ruled
    assert ignored not in got

    unassigned = wait_for(lambda: api.get("/api/single-cable").json()["unassigned"], 5)
    assert {"exe": ignored, "group": "", "reason": "ignored by the app rules"} in unassigned

    # Assigned once: later passes leave the inputs alone.
    count = len(state(api)["inputs"])
    assert not wait_for(lambda: len(state(api)["inputs"]) != count, 3)


def test_an_app_that_quits_and_starts_again_is_captured_once(
    api, out, rules, cable_device, silent_player
):
    """An app closed and opened again (a game restart, a browser update) keeps
    its one input and group, and its new process is captured: not a second
    input, not the old process."""
    exe = f"anni-{uuid.uuid4().hex[:6]}-again.exe"
    rules({"rules": [], "ignore": []})
    system = group_id(api, "System")
    # Routed to an output (muted at 0 %): an input nothing hears is not captured.
    assert api.patch(f"/api/groups/{system}", json={"outputIds": [out]}).status_code == 200
    r = api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "System"})
    assert r.status_code == 200, r.text

    def mine():
        return [i for i in state(api)["inputs"] if i["source"] == exe]

    def captured(pid):
        ins = mine()
        return (
            ins if len(ins) == 1 and ins[0]["status"] == "active" and ins[0]["pid"] == pid else None
        )

    first = silent_player(exe, cable_device)
    got = wait_for(lambda: captured(first.pid), 10)
    assert got, mine()
    input_id = got[0]["id"]

    first.kill()
    first.wait()
    assert wait_for(lambda: not captured(first.pid), 10), (
        "the old process is still shown as captured"
    )

    again = silent_player(exe, cable_device)
    got = wait_for(lambda: captured(again.pid), 15)
    assert got, mine()
    assert got[0]["id"] == input_id
    assert input_id in find(state(api)["groups"], id=system)["inputIds"]
    assert not wait_for(lambda: len(mine()) != 1, 3), "a second input appeared"
