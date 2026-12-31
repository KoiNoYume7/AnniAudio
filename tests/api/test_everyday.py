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

"""Everyday actions in realistic situations (0.13.3 safety net).

The other API tests mostly start from an empty sandbox. Real mixers are not
empty: an output is unplugged, a cable is also an output, an app is not
running, the config was written by an older version. 0.13.2 shipped a bug
(no group feeding an unplugged output could get another output) that 140
clean-sandbox tests did not notice. Here every everyday action runs in the
situations most likely to break it, and after each one the same invariants
are checked:

* the engine is alive and its state is consistent (groups name only known
  outputs and inputs);
* the saved config says what the state says;
* a group the action did not touch is unchanged (a missing device never
  blocks or bends an unrelated change);
* a refused request changes nothing, neither the state nor the saved file.

Nothing is audible: real outputs are muted at 0 % (and the engine runs with
--no-windows-volume); missing devices do not exist; the cable only gets
silence. The tests check behaviour through the API, not engine internals.
"""

from __future__ import annotations

import ctypes
import json
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from helpers import find, wait_for

from anniaudio.sandbox import SandboxMixer

MISSING = "zz AnniAudio unplugged test output"
MISSING_MIC = "zz AnniAudio unplugged test microphone"
NOT_RUNNING = "AnniAudioNotRunning.exe"

# Ordered by risk: unplugged devices and old configs broke real setups.
SITUATIONS = ["clean", "unplugged", "app_not_running", "cable_output", "old_config"]


def situation_config(name: str, out: str, cable: str) -> dict:
    """A config as a user might have it. Every situation has the group Main
    (id 1, feeding `out`) that actions change, and the group Side (id 2) that
    they must leave alone."""
    outputs: list = [{"name": out, "master": 0, "muted": True}]
    inputs: list = []
    groups = [
        {"id": 1, "name": "Main", "volume": 80, "inputIds": [], "outputIds": [out]},
        {"id": 2, "name": "Side", "volume": 30, "inputIds": [], "outputIds": [out]},
    ]
    if name == "unplugged":
        outputs.append({"name": MISSING, "master": 50, "muted": False})
        inputs.append({"id": 5, "name": "Old mic", "type": "device", "source": MISSING_MIC})
        groups[0]["outputIds"] = [MISSING, out]
        groups[0]["inputIds"] = [5]
        groups.append({"id": 3, "name": "Ghost", "inputIds": [], "outputIds": [MISSING]})
    elif name == "app_not_running":
        inputs.append({"id": 6, "name": "Game", "type": "application", "source": NOT_RUNNING})
        groups[0]["inputIds"] = [6]
    elif name == "cable_output":
        # A group playing into a cable, e.g. recorded by OBS as its own track.
        outputs.append({"name": cable, "master": 0, "muted": True})
        groups.append({"id": 3, "name": "Rec", "inputIds": [], "outputIds": [cable]})
    elif name == "old_config":
        # Shaped like a real config from July 2026: groups with their own
        # cables, inputs capturing those cables, outputs with group lists and
        # leftover meter fields, a plain-string output, a "running" flag.
        return {
            "running": True,
            "outputs": [
                {"name": out, "master": 0.0, "masterPeak": 0.01, "groupIds": [1, 2], "muted": True},
                MISSING,
            ],
            "inputs": [
                {
                    "id": 23,
                    "name": "brave.exe",
                    "type": "device",
                    "source": MISSING_MIC,
                    "peak": 0.02,
                },
            ],
            "groups": [
                {
                    "id": 1,
                    "name": "Main",
                    "cable": "Media (Virtual Audio Cable)",
                    "color": "#3b82f6",
                    "inputIds": [23],
                    "outputIds": [out, MISSING],
                    "knobIndex": None,
                    "peak": 0.0,
                    "rms": 0.0,
                    "volume": 80.0,
                },
                {
                    "id": 2,
                    "name": "Side",
                    "cable": "",
                    "inputIds": [],
                    "outputIds": [out],
                    "volume": 30.0,
                },
            ],
        }
    return {"outputs": outputs, "inputs": inputs, "groups": groups}


def read_shared(path: Path) -> bytes:
    """Read a file while letting its writer replace it.

    Python's open() does not share delete access, so while it reads, the
    engine cannot rename its new config over the file; it then waits 2 s and
    tries again. A test that reads to see whether a save has landed would
    itself hold the save back (that made the 'refused request rewrote the
    config' check flaky). FILE_SHARE_DELETE lets the rename go through."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    generic_read, share_all, open_existing = 0x80000000, 0x7, 3
    for _ in range(50):
        h = k32.CreateFileW(str(path), generic_read, share_all, None, open_existing, 0, None)
        if h not in (None, wintypes.HANDLE(-1).value):
            try:
                size = ctypes.c_longlong()
                k32.GetFileSizeEx(h, ctypes.byref(size))
                buf = ctypes.create_string_buffer(size.value)
                got = wintypes.DWORD()
                k32.ReadFile(h, buf, size.value, ctypes.byref(got), None)
                return buf.raw[: got.value]
            finally:
                k32.CloseHandle(h)
        time.sleep(0.02)  # between the engine's delete and rename
    raise OSError(f"cannot read {path}")


@dataclass
class Mix:
    """A running sandbox in one situation."""

    situation: str
    sb: SandboxMixer
    api: httpx.Client
    out: str
    cable: str

    def state(self) -> dict:
        return self.api.get("/api/state").json()

    def group(self, name: str) -> dict:
        g = find(self.state()["groups"], name=name)
        assert g is not None, f"group {name} is gone"
        return g

    def saved(self) -> dict:
        """The autosaved config (read without holding the engine's save back)."""
        for _ in range(50):
            try:
                return json.loads(read_shared(self.sb.config_path))
            except ValueError:
                time.sleep(0.02)  # caught mid-write
        return json.loads(read_shared(self.sb.config_path))


def only_in(*situations: str):
    """Run a test in these situations only (it makes no sense in the others)."""
    return pytest.mark.parametrize("mix", situations, indirect=True)


@pytest.fixture(params=SITUATIONS)
def mix(request, render_device, cable_device):
    if request.param == "cable_output":
        request.getfixturevalue("both_outputs")
    cfg = situation_config(request.param, render_device, cable_device)
    with (
        SandboxMixer(config=cfg, test_hooks=True) as sb,
        httpx.Client(base_url=sb.base_url, timeout=10) as api,
    ):
        m = Mix(request.param, sb, api, render_device, cable_device)
        side = m.group("Side")
        # The engine only saves after a change, so the file still holds our
        # start config (other shape, other line endings). A no-op change brings
        # the saved file in step with the state before any test compares them.
        assert api.patch("/api/groups/2", json={"volume": side["volume"]}).status_code == 200
        synced(m)
        yield m
        check_invariants(m)
        after = m.group("Side")
        for key in ("volume", "muted", "outputIds", "inputIds", "name"):
            assert after[key] == side[key], f"Side's {key} changed: {side[key]} -> {after[key]}"
        assert sb.alive(), f"mixer died:\n{sb.output()}"


def user_view(d: dict) -> dict:
    """What the user set, from /api/state or the saved config alike (the engine
    writes the same field names). Meters, status and formatting are left out,
    so comparing two views never depends on timing or on how a file is written."""

    def r(x: float) -> float:
        return round(float(x), 2)

    return {
        "groups": sorted(
            (
                g["id"],
                g["name"],
                tuple(g.get("inputIds", [])),
                tuple(g.get("outputIds", [])),
                tuple(sorted((k, r(v)) for k, v in g.get("outputGains", {}).items())),
                r(g.get("volume", 100)),
                bool(g.get("muted", False)),
            )
            for g in d.get("groups", [])
        ),
        "inputs": sorted(
            (
                i["id"],
                i["name"],
                i["type"],
                i["source"],
                r(i.get("volume", 100)),
                bool(i.get("muted", False)),
                bool(i.get("denoise", False)),
                i.get("eqPreset", ""),
                bool(i.get("spatial", False)),
            )
            for i in d.get("inputs", [])
        ),
        "outputs": sorted(
            (o["name"], r(o.get("master", 100)), bool(o.get("muted", False)))
            if isinstance(o, dict)
            else (o, 100.0, False)  # an old config's plain output name
            for o in d.get("outputs", [])
        ),
        "singleCable": {k: d.get("singleCable", {}).get(k) for k in ("device", "defaultGroup")},
        "micPath": {k: d.get("micPath", {}).get(k) for k in ("group", "output", "capture")},
    }


def synced(m: Mix, timeout: float = 10) -> dict:
    """Wait until the saved config means the same as the live state; return
    that state. A condition, not a delay: it holds however slow the save."""
    last: dict = {}

    def same() -> bool:
        nonlocal last
        last = m.state()
        return user_view(m.saved()) == user_view(last)

    if not wait_for(same, timeout=timeout):
        want, got = user_view(last), user_view(m.saved())
        diff = {k: (got[k], want[k]) for k in want if got[k] != want[k]}
        raise AssertionError(f"the saved config differs from the state (saved, state): {diff}")
    return last


def check_invariants(m: Mix) -> None:
    """Rules that hold after any action, in any situation."""
    st = synced(m)
    outputs = {o["name"] for o in st["outputs"]}
    inputs = {i["id"] for i in st["inputs"]}
    for g in st["groups"]:
        assert set(g["outputIds"]) <= outputs, f"{g['name']} names unknown outputs"
        assert set(g["inputIds"]) <= inputs, f"{g['name']} names unknown inputs"
    # Every open output mixes each group routed to it: fewer is a route that
    # shows in the state but plays nothing (0.13.4).
    for o in st["outputs"]:
        if o["status"] in ("offline", "error"):
            continue
        assert o["mixingGroups"] == len(o["groupIds"]), (
            f"output {o['name']} mixes {o['mixingGroups']} of its {len(o['groupIds'])} groups"
        )


def refused(m: Mix, method: str, path: str, body) -> httpx.Response:
    """Send a request that must be refused; check it changed nothing, neither
    the live state nor (once any earlier save has landed) the saved config."""
    before = user_view(synced(m))
    r = m.api.request(method, path, json=body)
    assert 400 <= r.status_code < 500, f"{method} {path} {body}: {r.status_code} {r.text}"
    assert "error" in r.json(), "a refusal says why"
    after = user_view(m.state())
    changed = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
    assert not changed, f"a refused request changed the state: {changed}"
    assert user_view(m.saved()) == before, "a refused request changed the saved config"
    return r


def add_output(m: Mix, name: str) -> None:
    if find(m.state()["outputs"], name=name):
        return
    r = m.api.post("/api/outputs", json={"name": name})
    assert r.status_code == 201, r.text
    r = m.api.post("/api/outputs/master", json={"name": name, "volume": 0, "muted": True})
    assert r.status_code == 200, r.text


# -- routing ----------------------------------------------------------------------


def test_route_a_group_to_another_output_and_back(both_outputs, mix):
    before = mix.group("Main")["outputIds"]
    add_output(mix, mix.cable)
    r = mix.api.patch("/api/groups/1", json={"outputIds": [*before, mix.cable]})
    assert r.status_code == 200, r.text
    assert mix.group("Main")["outputIds"] == [*before, mix.cable]
    r = mix.api.patch("/api/groups/1", json={"outputIds": before})
    assert r.status_code == 200, r.text
    assert mix.group("Main")["outputIds"] == before


@only_in("unplugged")
def test_a_group_on_an_unplugged_output_gets_another(mix):
    for outs in ([MISSING, mix.out], [MISSING]):  # and back
        r = mix.api.patch("/api/groups/3", json={"outputIds": outs})
        assert r.status_code == 200, r.text
        assert mix.group("Ghost")["outputIds"] == outs


def test_routing_to_unknown_outputs_is_refused_and_named(mix):
    before = mix.group("Main")["outputIds"]
    r = refused(mix, "PATCH", "/api/groups/1", {"outputIds": [*before, "zz no such output"]})
    assert "zz no such output" in r.json()["error"]
    # The Automatic output only exists once added; tests never add it (it opens
    # a real device), so here it is just another unknown output.
    refused(mix, "PATCH", "/api/groups/1", {"outputIds": ["Automatic output"]})


def test_one_bad_field_changes_nothing(mix):
    """A request refused for one bad field applies none of its other fields."""
    refused(mix, "PATCH", "/api/groups/1", {"volume": 12, "outputIds": ["zz no such output"]})
    refused(mix, "PATCH", "/api/groups/1", {"name": "Renamed", "muted": True, "volume": "loud"})
    refused(mix, "PATCH", "/api/groups/1", {"volume": 13, "knobIndex": "left"})
    refused(mix, "PATCH", "/api/groups/1", {"volume": 13, "knobIndex": 2**32 + 1})
    refused(mix, "PATCH", "/api/groups/1", {"volume": 13, "knobIndex": 2**64 - 1})
    refused(mix, "POST", "/api/groups", {"name": "Half", "outputIds": ["zz no such output"]})


def test_send_level_into_each_output(mix):
    for o in mix.group("Main")["outputIds"]:
        r = mix.api.patch("/api/groups/1", json={"outputGains": {o: 40}})
        assert r.status_code == 200, r.text
        assert round(mix.group("Main")["outputGains"][o]) == 40


# -- levels -----------------------------------------------------------------------


def test_group_volume_and_mute(mix):
    r = mix.api.patch("/api/groups/1", json={"volume": 55, "muted": True})
    assert r.status_code == 200, r.text
    g = mix.group("Main")
    assert round(g["volume"]) == 55 and g["muted"]
    r = mix.api.patch("/api/groups/1", json={"muted": False})
    assert r.status_code == 200 and not mix.group("Main")["muted"]
    refused(mix, "PATCH", "/api/groups/1", {"volume": "loud"})
    refused(mix, "PATCH", "/api/groups/99", {"volume": 10})


def test_output_level_and_mute(mix):
    for name in [o["name"] for o in mix.state()["outputs"]]:  # unplugged ones too
        r = mix.api.post("/api/outputs/master", json={"name": name, "volume": 0, "muted": True})
        assert r.status_code == 200, f"{name}: {r.text}"
        o = find(mix.state()["outputs"], name=name)
        assert o["muted"] and round(o["master"]) == 0
    refused(mix, "POST", "/api/outputs/master", {"name": "zz no such output", "volume": 10})


# -- adding and removing ----------------------------------------------------------


def test_add_and_remove_an_output(both_outputs, mix):
    add_output(mix, mix.cable)
    r = mix.api.patch(
        "/api/groups/1", json={"outputIds": [*mix.group("Main")["outputIds"], mix.cable]}
    )
    assert r.status_code == 200, r.text
    r = mix.api.request("DELETE", "/api/outputs", json={"name": mix.cable})
    assert r.status_code == 204, r.text
    assert not find(mix.state()["outputs"], name=mix.cable)
    for g in mix.state()["groups"]:
        assert mix.cable not in g["outputIds"], f"{g['name']} still feeds the removed output"
    refused(mix, "DELETE", "/api/outputs", {"name": "zz no such output"})


@only_in("unplugged", "old_config")
def test_remove_an_unplugged_output(mix):
    r = mix.api.request("DELETE", "/api/outputs", json={"name": MISSING})
    assert r.status_code == 204, r.text
    assert MISSING not in mix.group("Main")["outputIds"]
    assert mix.out in mix.group("Main")["outputIds"]


def test_add_and_remove_a_device_input_and_an_app(mix):
    ids = []
    for body in (
        {"name": "New mic", "type": "device", "source": MISSING_MIC},
        {"name": "New app", "type": "application", "source": NOT_RUNNING},
    ):
        r = mix.api.post("/api/inputs", json=body)
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    main = mix.group("Main")["inputIds"]
    r = mix.api.patch("/api/groups/1", json={"inputIds": [*main, *ids]})
    assert r.status_code == 200, r.text
    st = mix.state()
    for i in ids:
        assert find(st["inputs"], id=i)["status"] == "offline", "missing and not running: offline"
    for i in ids:
        assert mix.api.delete(f"/api/inputs/{i}").status_code in (200, 204)
    assert mix.group("Main")["inputIds"] == main
    refused(
        mix, "POST", "/api/inputs", {"name": "Bad", "type": "application", "source": "C:\\x\\y.exe"}
    )
    refused(mix, "PATCH", "/api/groups/1", {"inputIds": [9999]})


def test_add_rename_and_delete_a_group(mix):
    r = mix.api.post(
        "/api/groups", json={"name": "New", "outputIds": mix.group("Main")["outputIds"]}
    )
    assert r.status_code == 201, r.text
    gid = r.json()["id"]
    assert mix.api.patch(f"/api/groups/{gid}", json={"name": "Renamed"}).status_code == 200
    assert mix.api.delete(f"/api/groups/{gid}").status_code in (200, 204)
    assert not find(mix.state()["groups"], name="Renamed")


# -- scenes -----------------------------------------------------------------------


def test_scene_save_change_apply(mix):
    assert mix.api.post("/api/scenes/save", json={"name": "everyday"}).status_code in (200, 201)
    mix.api.patch("/api/groups/1", json={"volume": 5, "muted": True})
    r = mix.api.post("/api/scenes/apply", json={"name": "everyday"})
    assert r.status_code == 200, r.text
    g = mix.group("Main")
    assert round(g["volume"]) == 80 and not g["muted"]
    refused(mix, "POST", "/api/scenes/apply", {"name": "zz no such scene"})


# -- one-cable mode and the mic path ------------------------------------------------


def test_one_cable_mode(mix):
    body = {"device": mix.cable, "defaultGroup": "Main"}
    if find(mix.state()["outputs"], name=mix.cable):
        # The cable apps play into is listened to, so it can't be an output too.
        r = refused(mix, "PUT", "/api/single-cable", body)
        assert "mixer output" in r.json()["error"]
        return
    r = mix.api.put("/api/single-cable", json=body)
    assert r.status_code == 200, r.text
    assert mix.state()["singleCable"]["enabled"]
    assert wait_for(lambda: mix.saved().get("singleCable", {}).get("device") == mix.cable)
    refused(mix, "PUT", "/api/single-cable", {"defaultGroup": "zz no such group"})
    r = mix.api.put("/api/single-cable", json={"device": ""})
    assert r.status_code == 200 and not mix.state()["singleCable"]["enabled"]


def test_mic_path_into_a_cable(both_outputs, mix, cable_capture):
    capture = cable_capture
    r = mix.api.put(
        "/api/mic-path", json={"group": "Main", "output": mix.cable, "capture": capture}
    )
    assert r.status_code == 200, r.text
    assert mix.cable in mix.group("Main")["outputIds"], "the group plays into the cable"
    o = find(mix.state()["outputs"], name=mix.cable)
    if mix.situation != "cable_output":
        mix.api.post("/api/outputs/master", json={"name": mix.cable, "volume": 0, "muted": True})
    assert o is not None
    r = mix.api.put("/api/mic-path", json={"group": ""})
    assert r.status_code == 200 and not mix.state()["micPath"]["enabled"]
    refused(
        mix,
        "PUT",
        "/api/mic-path",
        {"group": "zz no such group", "output": mix.cable, "capture": capture},
    )


def test_restart_keeps_everything(mix):
    """What the user set survives a restart in every situation."""
    mix.api.patch("/api/groups/1", json={"volume": 66})
    st = mix.state()
    synced(mix)
    cfg = mix.saved()
    with SandboxMixer(config=cfg) as again:
        st2 = httpx.get(again.base_url + "/api/state").json()
    pick = lambda s: sorted((g["name"], g["outputIds"], round(g["volume"])) for g in s["groups"])  # noqa: E731
    assert pick(st2) == pick(st)
    assert sorted(o["name"] for o in st2["outputs"]) == sorted(o["name"] for o in st["outputs"])


# -- per-group cables, removed in 0.13.3 ------------------------------------------


def test_an_old_group_cable_is_ignored_logged_and_dropped(render_device, cable_device):
    """A config from before 0.13.3 keeps loading: the group's own cable is
    ignored (with one log line saying so) and not written back."""
    cfg = situation_config("old_config", render_device, cable_device)
    with SandboxMixer(config=cfg) as sb, httpx.Client(base_url=sb.base_url, timeout=10) as api:
        g = find(api.get("/api/state").json()["groups"], name="Main")
        assert "cable" not in g
        assert api.patch("/api/groups/1", json={"volume": 70}).status_code == 200
        m = Mix("old_config", sb, api, render_device, cable_device)
        synced(m)
        saved = m.saved()
        assert all("cable" not in grp for grp in saved["groups"])
        log = sb.log_path.read_text(encoding="utf-8", errors="replace")
        assert "its own cable 'Media (Virtual Audio Cable)' is no longer used" in log


@only_in("clean")
def test_setting_a_group_cable_is_refused(mix):
    r = refused(mix, "PATCH", "/api/groups/1", {"cable": "Line 1 (Virtual Audio Cable)"})
    assert "removed in 0.13.3" in r.json()["error"]
    r = mix.api.post("/api/groups", json={"name": "X", "cable": "Line 1 (Virtual Audio Cable)"})
    assert r.status_code == 400 and "removed in 0.13.3" in r.json()["error"]
    # An older client's empty cable ("none") is harmless.
    r = mix.api.patch("/api/groups/1", json={"cable": "", "volume": 60})
    assert r.status_code == 200, r.text


@only_in("cable_output")
def test_a_group_plays_into_a_cable_as_an_output(mix):
    """Cables as outputs stay: a group playing into a cable that OBS (or any
    app) records as the group's own track; the mic path works the same way."""
    rec = mix.group("Rec")
    assert rec["outputIds"] == [mix.cable]
    o = find(mix.state()["outputs"], name=mix.cable)
    assert o["status"] in ("active", "idle"), o
    r = mix.api.patch(f"/api/groups/{rec['id']}", json={"outputIds": [mix.cable, mix.out]})
    assert r.status_code == 200, r.text
    r = mix.api.patch(f"/api/groups/{rec['id']}", json={"outputIds": [mix.cable]})
    assert r.status_code == 200, r.text


# -- devices coming and going (0.13.4) -----------------------------------------------


def logged(m: Mix, text: str) -> bool:
    return any(text in e.get("message", "") for e in m.api.get("/api/logs").json()["entries"])


def test_a_lost_output_comes_back_with_its_groups(mix):
    """The device of a playing output disappears and is back at once (a
    driver reset, sleep/resume): the output reopens and still mixes every group
    routed to it. It used to come back playing silence."""
    r = mix.api.post("/api/test/device-lost", json={"output": mix.out})
    assert r.status_code == 200, r.text
    assert wait_for(lambda: logged(mix, f"output '{mix.out}' is available again"), timeout=10), (
        "the output did not come back"
    )
    o = wait_for(lambda: find(mix.state()["outputs"], name=mix.out, status="active"), timeout=5)
    assert o, "the output is not playing again"
    assert o["mixingGroups"] == len(o["groupIds"]) > 0, o
    # What the user set survives it.
    assert o["muted"] and round(o["master"]) == 0


@only_in("clean")
def test_the_volume_link_leaves_the_latency_alone(mix):
    name = mix.out
    r = mix.api.post("/api/outputs/master", json={"name": name, "latencyMs": 60})
    assert r.status_code == 200, r.text
    for follow in (False, True):
        r = mix.api.post("/api/outputs/master", json={"name": name, "windowsVolume": follow})
        assert r.status_code == 200, r.text
        assert find(mix.state()["outputs"], name=name)["latencyMs"] == 60, (
            f"windowsVolume {follow} changed the latency"
        )
    assert find(synced(mix)["outputs"], name=name)["latencyMs"] == 60


@only_in("clean")
def test_adding_an_output_twice_by_part_of_its_name_is_refused(mix):
    # A part of a name opens the device it matches: here one that is already an
    # output. Replacing it dropped the routes of the groups playing there.
    feeding = sum(mix.out in g["outputIds"] for g in mix.state()["groups"])
    assert feeding > 0
    refused(mix, "POST", "/api/outputs", {"name": mix.out[:-1]})
    assert find(mix.state()["outputs"], name=mix.out)["mixingGroups"] == feeding


def test_test_hooks_are_off_unless_asked_for():
    with (
        # Test devices bring the hooks with them: here without, also when the
        # other tests run on test devices.
        SandboxMixer(config={"outputs": [], "inputs": [], "groups": []}, test_devices=False) as sb,
        httpx.Client(base_url=sb.base_url, timeout=10) as api,
    ):
        r = api.post("/api/test/device-lost", json={"output": "Any"})
        assert r.status_code == 404, r.text


def test_a_config_with_unreadable_parts_loads_the_rest(render_device, cable_device):
    """Wrong types in one entry skip that entry, with a log line and a copy of
    the file as it was; the engine used to stop on it."""
    cfg = situation_config("clean", render_device, cable_device)
    cfg["inputs"] = [
        {"id": 7, "name": "Fine", "type": "device", "source": MISSING_MIC},
        {"id": 8, "name": "Broken", "type": "device", "source": MISSING_MIC, "volume": "loud"},
    ]
    cfg["groups"].append({"id": 4, "name": "Bad", "inputIds": "all"})
    cfg["groups"][0]["inputIds"] = [7]
    with SandboxMixer(config=cfg) as sb, httpx.Client(base_url=sb.base_url, timeout=10) as api:
        st = api.get("/api/state").json()
        assert [i["name"] for i in st["inputs"]] == ["Fine"]
        assert [g["name"] for g in st["groups"]] == ["Main", "Side"]
        kept = Path(str(sb.config_path) + ".unreadable.json")
        assert kept.exists(), "the file as it was is kept"
        assert json.loads(kept.read_text(encoding="utf-8"))["groups"][-1]["name"] == "Bad"
        msgs = [e["message"] for e in api.get("/api/logs").json()["entries"]]
        assert any("could not be read and were skipped" in m for m in msgs), msgs[-10:]
        problems = api.get("/api/health").json()["problems"]
        assert len(problems) == 1 and "2 part(s)" in problems[0], problems
        assert sb.alive()
