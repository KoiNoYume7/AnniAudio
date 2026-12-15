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

"""Outputs follow their device's Windows volume.

The shared sandbox runs with --no-windows-volume, so it never touches a Windows
volume. The linked tests start their own mixers and only *read* Windows'
volume: adding an output and loading a config must not change it. The one test
that changes a volume (and restores it) runs only when ANNI_TEST_WINDOWS_VOLUME
names a device to use.
"""

import json
import os

import httpx
import pytest
from helpers import find, state, wait_for

from anniaudio.sandbox import SandboxMixer


def output(api, name):
    return find(state(api)["outputs"], name=name)


def test_sandbox_outputs_keep_their_own_volume(api, out):
    o = output(api, out)
    assert o["windowsVolume"] is True  # the setting
    assert o["windowsVolumeActive"] is False  # but --no-windows-volume
    # Own volume: the full 0-200 % range, as before.
    r = api.post("/api/outputs/master", json={"name": out, "volume": 150})
    assert r.status_code == 200
    assert r.json()["master"] == 150
    api.post("/api/outputs/master", json={"name": out, "volume": 0})


def test_own_volume_setting_is_saved(api, out, sandbox):
    r = api.post("/api/outputs/master", json={"name": out, "windowsVolume": False})
    assert r.status_code == 200, r.text
    assert r.json()["windowsVolume"] is False
    assert output(api, out)["windowsVolume"] is False

    def saved():
        try:  # the engine may be replacing the file right now
            cfg = json.loads(sandbox.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        o = find(cfg.get("outputs", []), name=out)
        return o is not None and o.get("windowsVolume") is False

    assert wait_for(saved)
    api.post("/api/outputs/master", json={"name": out, "windowsVolume": True})
    assert output(api, out)["windowsVolume"] is True


def test_windows_volume_validation(api, out):
    r = api.post("/api/outputs/master", json={"name": out, "windowsVolume": "yes"})
    assert r.status_code == 400
    r = api.post("/api/outputs/master", json={"name": "No Such Output", "windowsVolume": False})
    assert r.status_code == 404


@pytest.fixture
def linked():
    """Starts mixers that follow Windows volumes; stops them afterwards."""
    started = []

    def start(config=None):
        sb = SandboxMixer(config=config, windows_volume=True)
        sb.start()
        started.append(sb)
        return httpx.Client(base_url=sb.base_url, timeout=10)

    yield start
    for sb in started:
        assert sb.stop() == 0, sb.output()


def test_follows_the_windows_volume(linked, render_device):
    a = linked()
    assert a.post("/api/outputs", json={"name": render_device}).status_code == 201
    o = output(a, render_device)
    assert o["windowsVolumeActive"] is True
    assert 0 <= o["master"] <= 100

    # A second mixer reads the same value: it is Windows', not the engine's.
    b = linked()
    assert b.post("/api/outputs", json={"name": render_device}).status_code == 201
    other = output(b, render_device)
    assert other["master"] == pytest.approx(o["master"], abs=0.01)
    assert other["muted"] == o["muted"]

    # Writing the value it already has changes nothing.
    r = a.post("/api/outputs/master", json={"name": render_device, "volume": o["master"]})
    assert r.status_code == 200
    assert r.json()["windowsVolumeActive"] is True
    assert output(b, render_device)["master"] == pytest.approx(o["master"], abs=0.01)

    # Unlinked, the engine's own gain is unity and Windows keeps its level.
    r = a.post("/api/outputs/master", json={"name": render_device, "windowsVolume": False})
    assert r.json()["windowsVolumeActive"] is False
    assert r.json()["master"] == 100
    assert output(b, render_device)["master"] == pytest.approx(o["master"], abs=0.01)


def test_loading_a_config_keeps_the_windows_volume(linked, render_device):
    ref = linked()
    ref.post("/api/outputs", json={"name": render_device})
    windows = output(ref, render_device)
    # The saved level differs from Windows'; the loaded output must show
    # Windows' level and leave it alone.
    saved = 7.0 if windows["master"] > 50 else 93.0
    cfg = {
        "inputs": [],
        "groups": [],
        "outputs": [{"name": render_device, "master": saved, "muted": not windows["muted"]}],
    }
    a = linked(cfg)
    o = output(a, render_device)
    assert o["windowsVolumeActive"] is True
    assert o["master"] == pytest.approx(windows["master"], abs=0.01)
    assert o["muted"] == windows["muted"]
    assert output(ref, render_device)["master"] == pytest.approx(windows["master"], abs=0.01)


@pytest.mark.skipif(
    not os.environ.get("ANNI_TEST_WINDOWS_VOLUME"),
    reason="changes a Windows volume: set ANNI_TEST_WINDOWS_VOLUME to a device to use",
)
def test_changes_go_both_ways(linked):
    device = os.environ["ANNI_TEST_WINDOWS_VOLUME"]
    a = linked()
    b = linked()
    for c in (a, b):
        assert c.post("/api/outputs", json={"name": device}).status_code == 201
    before = output(a, device)
    target = before["master"] - 2 if before["master"] >= 2 else before["master"] + 2
    try:
        a.post("/api/outputs/master", json={"name": device, "volume": target})
        # b hears about it from Windows' change notification.
        assert wait_for(lambda: abs(output(b, device)["master"] - target) < 0.6)
        a.post("/api/outputs/master", json={"name": device, "muted": not before["muted"]})
        assert wait_for(lambda: output(b, device)["muted"] == (not before["muted"]))
        # Above Windows' 100 % is clamped.
        r = a.post("/api/outputs/master", json={"name": device, "volume": 150})
        assert r.json()["master"] <= 100
    finally:
        a.post(
            "/api/outputs/master",
            json={"name": device, "volume": before["master"], "muted": before["muted"]},
        )
    assert wait_for(lambda: abs(output(b, device)["master"] - before["master"]) < 0.6)
