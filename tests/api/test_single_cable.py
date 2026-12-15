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
import os
import shutil
import subprocess
import uuid

import pytest
from helpers import find, state, wait_for

from anniaudio.paths import engine_path

CABLE_HINTS = ("virtual audio cable", "vb-audio", "cable input")


@pytest.fixture(scope="session")
def cable_device(endpoints):
    renders = [e for e in endpoints if e["isRender"]]
    wanted = os.environ.get("ANNI_TEST_CABLE")
    if wanted:
        names = [e["name"] for e in renders if e["name"] == wanted]
    else:
        names = [e["name"] for e in renders if any(h in e["name"].lower() for h in CABLE_HINTS)]
    if not names:
        pytest.skip("no virtual cable installed (set ANNI_TEST_CABLE to use another output)")
    return names[0]


@pytest.fixture
def rules(sandbox):
    """Writes the sandbox's app-rules.json; removed afterwards."""
    path = sandbox.dir / "config" / "app-rules.json"

    def write(data):
        path.write_text(json.dumps(data), encoding="utf-8")

    yield write
    path.unlink(missing_ok=True)


@pytest.fixture
def silent_player(tmp_path):
    """start(exe name, device): a uniquely named app playing silence on device."""
    exe = engine_path().parent / "anniaudio-silent-player.exe"
    if not exe.exists():
        pytest.skip(f"test helper not built: {exe}")
    procs = []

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


def group_id(api, name):
    r = api.post("/api/groups", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_off_by_default(api):
    sc = api.get("/api/single-cable").json()
    assert sc["enabled"] is False and sc["device"] == ""
    assert sc["problems"] == [] and sc["unassigned"] == []
    assert state(api)["singleCable"]["enabled"] is False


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


def test_turn_on_and_off(api, sandbox, cable_device):
    group_id(api, "System")
    r = api.put("/api/single-cable", json={"device": cable_device, "defaultGroup": "system"})
    assert r.status_code == 200, r.text
    sc = r.json()
    assert sc["enabled"] and sc["present"] and sc["defaultGroup"] == "System"
    if not sc["isDefault"]:
        assert any("not the Windows default" in p for p in sc["problems"])
    assert state(api)["singleCable"] == {
        "device": cable_device,
        "defaultGroup": "System",
        "enabled": True,
    }
    saved = wait_for(
        lambda: (
            json.loads(sandbox.config_path.read_text(encoding="utf-8"))
            .get("singleCable", {})
            .get("device")
            == cable_device
        )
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
