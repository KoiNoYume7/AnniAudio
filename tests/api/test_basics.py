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


def test_health(api, sandbox):
    h = api.get("/api/health").json()
    assert h["ok"] is True
    assert h["version"]
    assert h["pid"] == sandbox.proc.pid
    assert h["uptimeSec"] >= 0
    assert h["autosavePath"].endswith("sandbox.json")
    assert h["logFile"].endswith("mixer.log")


def test_state_shape(api):
    s = api.get("/api/state").json()
    assert set(s) >= {"running", "controlPort", "inputs", "groups", "outputs"}


def test_endpoints_have_names_and_flags(api):
    # May be empty: CI runners have no audio devices.
    eps = api.get("/api/endpoints").json()["endpoints"]
    assert isinstance(eps, list)
    for e in eps:
        assert e["name"] and isinstance(e["isRender"], bool) and isinstance(e["isDefault"], bool)


def test_a_render_endpoint_is_the_default(api, render_device):
    eps = api.get("/api/endpoints").json()["endpoints"]
    assert any(e["isRender"] and e["isDefault"] for e in eps)


def test_endpoint_names_are_clean_utf8(api):
    # Device names with non-ASCII characters (e.g. the (R) sign) must not be double-encoded.
    for e in api.get("/api/endpoints").json()["endpoints"]:
        assert "Â" not in e["name"], e["name"]


def test_applications(api):
    apps = api.get("/api/applications").json()["applications"]
    assert isinstance(apps, list)
    pids = [a["processId"] for a in apps]
    assert len(pids) == len(set(pids)), "one entry per process"
    for a in apps:
        assert {
            "name",
            "displayName",
            "windowTitle",
            "endpoint",
            "isInput",
            "isActive",
            "isMuted",
            "volume",
            "isSystem",
        } <= set(a)


def test_unknown_route_404(api):
    assert api.get("/api/nope").status_code == 404


def test_options_lets_no_web_page_in(api):
    """Until 0.13.11 the answer was "*": every web page may. Pages that may use
    the API are tested in test_access.py."""
    r = api.options("/api/groups")
    assert r.status_code == 204
    assert "access-control-allow-origin" not in r.headers


def test_bad_route_ids(api):
    assert api.patch("/api/groups/abc", json={}).status_code == 404  # regex route doesn't match
    assert api.patch("/api/groups/99999999999999999999", json={"volume": 1}).status_code == 400
