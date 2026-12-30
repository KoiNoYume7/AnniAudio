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

"""Scenes, presets and autosave."""

import json
import time
from pathlib import Path

import httpx
import pytest
from helpers import find, read_config, state, wait_for

from anniaudio.sandbox import SandboxMixer


def test_autosave_writes_change(api, sandbox):
    api.post("/api/groups", json={"name": "Saved", "volume": 42})
    assert wait_for(lambda: find(read_config(sandbox)["groups"], name="Saved"), timeout=3)
    assert find(read_config(sandbox)["groups"], name="Saved")["volume"] == pytest.approx(42)


def test_autosave_is_debounced_and_atomic(api, sandbox):
    gid = api.post("/api/groups", json={"name": "Knob"}).json()["id"]
    wait_for(lambda: find(read_config(sandbox)["groups"], name="Knob"))
    mtimes = set()
    for v in range(60):
        api.patch(f"/api/groups/{gid}", json={"volume": v})
        mtimes.add(sandbox.config_path.stat().st_mtime_ns)
        read_config(sandbox)  # never a half-written file
    assert wait_for(
        lambda: abs(find(read_config(sandbox)["groups"], name="Knob")["volume"] - 59) < 0.01,
        timeout=3,
    )
    assert len(mtimes) < 30, f"expected coalesced writes, saw {len(mtimes)} distinct mtimes"
    assert not list(sandbox.config_path.parent.glob("*.tmp"))


@pytest.mark.slow
def test_autosave_retries_when_the_file_is_held_open(api, sandbox):
    """Another program holding the config open (a virus scanner, a backup
    tool) makes Windows refuse the save. The change must not be lost: the
    engine keeps it pending and saves it once the file is free."""
    api.post("/api/groups", json={"name": "Before"})
    assert wait_for(lambda: find(read_config(sandbox)["groups"], name="Before"))
    with sandbox.config_path.open("rb"):  # no delete sharing: replacing it fails
        api.post("/api/groups", json={"name": "Held"})
        time.sleep(1.0)  # the save and its quick retries fail meanwhile
        assert not find(json.loads(sandbox.config_path.read_bytes())["groups"], name="Held")
    assert wait_for(lambda: find(read_config(sandbox)["groups"], name="Held"), timeout=5)
    assert "autosave works again" in sandbox.log_path.read_text(encoding="utf-8")


def test_scene_roundtrip(api, sandbox, out):
    gid = api.post("/api/groups", json={"name": "G", "outputIds": [out], "volume": 80}).json()["id"]
    r = api.post("/api/scenes/save", json={"name": "night"})
    assert r.status_code == 201
    assert (sandbox.scenes_dir / "night.json").exists()
    assert {"name": "night"} in api.get("/api/scenes").json()["scenes"]

    api.patch(f"/api/groups/{gid}", json={"volume": 10, "muted": True})
    r = api.post("/api/scenes/apply", json={"name": "night"})
    assert r.status_code == 200
    assert r.json()["applied"] >= 1
    g = find(state(api)["groups"], id=gid)
    assert g["volume"] == pytest.approx(80) and g["muted"] is False


def test_scene_reports_missing(api):
    api.post("/api/groups", json={"name": "Temp"})
    api.post("/api/scenes/save", json={"name": "withtemp"})
    for g in state(api)["groups"]:
        api.delete(f"/api/groups/{g['id']}")
    r = api.post("/api/scenes/apply", json={"name": "withtemp"})
    assert "Temp" in r.json()["missing"]


@pytest.mark.parametrize("name", ["../escape", "a/b", "", "x" * 65, "semi;colon"])
def test_scene_names_validated(api, name):
    assert api.post("/api/scenes/save", json={"name": name}).status_code == 400


def test_unknown_scene(api):
    assert api.post("/api/scenes/apply", json={"name": "nope"}).status_code == 404


def test_preset_save_keeps_autosave_target(api, sandbox):
    before = api.get("/api/health").json()["autosavePath"]
    mixers = Path(before).parent
    r = api.post("/api/presets/save", json={"path": "copy.json"})
    assert r.status_code == 200, r.text
    assert Path(r.json()["path"]) == mixers / "copy.json" and (mixers / "copy.json").exists()
    assert api.get("/api/health").json()["autosavePath"] == before


def test_a_preset_name_is_saved_next_to_the_live_config(api, sandbox):
    """0.13.9: a bare name goes to the mixers folder as <name>.json, never to
    the engine's working folder (a stray 'main' file in the repo came from
    that); an empty path saves the autosave file (it was refused)."""
    mixers = Path(api.get("/api/health").json()["autosavePath"]).parent
    r = api.post("/api/presets/save", json={"path": "evening"})
    assert r.status_code == 200, r.text
    assert (mixers / "evening.json").exists()
    assert not (sandbox.dir / "evening").exists() and not (sandbox.dir / "evening.json").exists()
    assert api.post("/api/presets/load", json={"path": "evening"}).status_code == 200
    r = api.post("/api/presets/save", json={"path": ""})
    assert r.status_code == 200, r.text
    assert Path(r.json()["path"]) == Path(api.get("/api/health").json()["autosavePath"])


def test_preset_load_applies_without_retargeting(api, sandbox):
    preset = sandbox.dir / "config" / "mixers" / "preset.json"
    preset.write_text(
        json.dumps({"groups": [{"id": 7, "name": "FromPreset", "volume": 55}]}), encoding="utf-8"
    )
    original = preset.read_text(encoding="utf-8")

    r = api.post("/api/presets/load", json={"path": "preset.json"})
    assert r.status_code == 200, r.text
    g = find(state(api)["groups"], name="FromPreset")
    assert g and g["volume"] == pytest.approx(55)

    # Editing afterwards goes to the live config, never into the preset file.
    api.patch(f"/api/groups/{g['id']}", json={"volume": 99})
    time.sleep(0.6)
    assert preset.read_text(encoding="utf-8") == original
    assert find(read_config(sandbox)["groups"], name="FromPreset")["volume"] == pytest.approx(99)


@pytest.mark.parametrize("path", ["C:/Windows/evil.json", "../evil.json", "config/../../evil.json"])
def test_preset_paths_validated(api, path):
    assert api.post("/api/presets/save", json={"path": path}).status_code == 400
    assert api.post("/api/presets/load", json={"path": path}).status_code == 400


def test_preset_load_missing(api):
    assert (
        api.post("/api/presets/load", json={"path": "config/mixers/nope.json"}).status_code == 404
    )


def test_an_output_without_a_group_stays_closed_after_a_start(render_device):
    """Until 0.13.12 every start opened all outputs and played silence on those
    no group uses, until the next change of a route closed them."""
    muted = {"name": render_device, "master": 0.0, "muted": True}
    group = {"id": 1, "name": "G", "inputIds": [], "outputIds": []}
    for routed, status in (([], "idle"), ([render_device], "active")):
        cfg = {"inputs": [], "groups": [group | {"outputIds": routed}], "outputs": [muted]}
        with SandboxMixer(config=cfg) as sb:
            s = httpx.get(sb.base_url + "/api/state", timeout=10).json()
            o = find(s["outputs"], name=render_device)
            assert o["status"] == status and o["muted"], o
