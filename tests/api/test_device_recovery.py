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

"""Devices that are missing (unplugged at startup) stay in the config.

Uses a dedicated sandbox whose config names devices that do not exist, so no
real device is opened and nothing is played.
"""

import json
import time

import httpx
import pytest

from anniaudio.sandbox import SandboxMixer

MISSING_OUT = "zz AnniAudio test output that does not exist"
MISSING_IN = "zz AnniAudio test input that does not exist"

CONFIG = {
    "outputs": [{"name": MISSING_OUT, "master": 37, "muted": True}],
    "inputs": [{"id": 1, "name": "Ghost mic", "type": "device", "source": MISSING_IN}],
    "groups": [
        {"id": 1, "name": "Ghosts", "volume": 80, "inputIds": [1], "outputIds": [MISSING_OUT]}
    ],
}


@pytest.fixture
def ghost():
    with SandboxMixer(config=CONFIG) as sb:
        yield sb


def output(state, name):
    return next((o for o in state["outputs"] if o["name"] == name), None)


def test_missing_output_is_kept_with_its_settings(ghost):
    state = httpx.get(ghost.base_url + "/api/state").json()
    out = output(state, MISSING_OUT)
    assert out is not None, "a missing output must not vanish from the state"
    assert out["status"] == "offline", "unplugged is offline, not an error"
    assert "not connected" in out["error"]
    assert out["master"] == pytest.approx(37)
    assert out["muted"] is True
    group = state["groups"][0]
    assert group["outputIds"] == [MISSING_OUT]


def test_missing_output_survives_autosave(ghost):
    # Any mutation triggers an autosave; the missing output must be written back.
    httpx.patch(ghost.base_url + "/api/groups/1", json={"volume": 70})
    deadline = time.monotonic() + 3
    saved = {}
    while time.monotonic() < deadline:
        try:
            saved = json.loads(ghost.config_path.read_text(encoding="utf-8"))
            if saved["groups"][0]["volume"] == pytest.approx(70):
                break
        except (OSError, ValueError, KeyError, IndexError):
            pass
        time.sleep(0.05)
    names = [o["name"] for o in saved["outputs"]]
    assert MISSING_OUT in names
    assert saved["groups"][0]["outputIds"] == [MISSING_OUT]


def test_missing_output_can_be_adjusted_and_removed(ghost):
    r = httpx.post(
        ghost.base_url + "/api/outputs/master",
        json={"name": MISSING_OUT, "volume": 55, "muted": False},
    )
    assert r.status_code == 200
    out = output(httpx.get(ghost.base_url + "/api/state").json(), MISSING_OUT)
    assert out["master"] == pytest.approx(55) and out["muted"] is False

    r = httpx.request("DELETE", ghost.base_url + "/api/outputs", json={"name": MISSING_OUT})
    assert r.status_code == 204
    state = httpx.get(ghost.base_url + "/api/state").json()
    assert output(state, MISSING_OUT) is None
    assert state["groups"][0]["outputIds"] == []


@pytest.mark.slow
def test_missing_devices_are_retried_without_spamming_the_log(ghost):
    # Retries back off (5 s, 10 s, ... up to a minute), so over ~7 s the
    # missing output is attempted at most twice, not every maintenance tick.
    time.sleep(7)
    logs = httpx.get(ghost.base_url + "/api/logs", params={"limit": 500}).json()
    entries = logs["entries"] if isinstance(logs, dict) else logs
    attempts = [e for e in entries if MISSING_OUT in e.get("message", "")]
    assert len(attempts) <= 4, [e["message"] for e in attempts]
    assert ghost.alive()


MISSING_OUT2 = "zz AnniAudio second test output that does not exist"


def test_a_group_on_an_offline_output_can_get_another(tmp_path):
    """A group feeding an unplugged output must still accept a new output.

    0.13.2: the engine checked the new list against the open outputs only, so
    a list that still named the offline one was refused ("no valid fields to
    update") and the group could never be routed anywhere else.
    """
    config = json.loads(json.dumps(CONFIG))
    config["outputs"].append({"name": MISSING_OUT2, "master": 0, "muted": True})
    with SandboxMixer(config=config) as sb:
        base = sb.base_url
        r = httpx.patch(base + "/api/groups/1", json={"outputIds": [MISSING_OUT, MISSING_OUT2]})
        assert r.status_code == 200, r.text
        assert r.json()["outputIds"] == [MISSING_OUT, MISSING_OUT2]
        r = httpx.patch(
            base + "/api/groups/1", json={"outputIds": [MISSING_OUT, "zz no such output"]}
        )
        assert r.status_code == 400 and "unknown output 'zz no such output'" in r.json()["error"]
        r = httpx.patch(base + "/api/groups/1", json={"outputIds": [MISSING_OUT2]})
        assert r.status_code == 200, r.text
        assert httpx.get(base + "/api/state").json()["groups"][0]["outputIds"] == [MISSING_OUT2]
