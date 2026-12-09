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

"""Shared fixtures: one sandbox mixer per test session.

The sandbox is a separate route_cli process on a free port with a temporary
config; it never touches the live mixer or config/mixers/main.json.
"""

import httpx
import pytest

from anniaudio.sandbox import SandboxMixer


@pytest.fixture(scope="session")
def sandbox():
    sb = SandboxMixer(keep_dir=True)
    sb.start()
    yield sb
    code = sb.stop()
    # Graceful shutdown is part of the contract: POST /api/shutdown -> exit 0.
    assert code == 0, f"sandbox exited with {code}:\n{sb.output()}"


@pytest.fixture(scope="session")
def endpoints(sandbox):
    r = httpx.get(sandbox.base_url + "/api/endpoints", timeout=10)
    r.raise_for_status()
    return r.json()["endpoints"]


@pytest.fixture(scope="session")
def render_device(endpoints):
    """A render endpoint to use as a (muted) output. Prefers a non-default one."""
    renders = [e for e in endpoints if e["isRender"]]
    if not renders:
        pytest.skip("no render endpoint available")
    # Display (HDMI/DP) audio disappears whenever the monitor sleeps; prefer a
    # stable non-default device, then anything else.
    flaky = ("display audio", "hdmi", "displayport", "nvidia high definition")
    renders.sort(key=lambda e: (e["isDefault"], any(f in e["name"].lower() for f in flaky)))
    return renders[0]["name"]


@pytest.fixture(scope="session")
def second_render_device(endpoints, render_device):
    others = [e for e in endpoints if e["isRender"] and e["name"] != render_device]
    if not others:
        pytest.skip("needs two render endpoints")
    others.sort(key=lambda e: e["isDefault"])
    return others[0]["name"]


@pytest.fixture(scope="session")
def capture_device(endpoints):
    caps = [e for e in endpoints if not e["isRender"]]
    if not caps:
        pytest.skip("no capture endpoint available")
    caps.sort(key=lambda e: not e["isDefault"])
    return caps[0]["name"]
