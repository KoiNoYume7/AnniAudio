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

"""Garbage input and load must never take the mixer down."""

import json
import threading
import time

import httpx
import pytest
from helpers import wait_for

from anniaudio.sandbox import SandboxMixer

ROUTES = [
    ("POST", "/api/inputs"),
    ("PATCH", "/api/inputs/1"),
    ("POST", "/api/inputs/1/direction"),
    ("POST", "/api/groups"),
    ("PATCH", "/api/groups/1"),
    ("POST", "/api/outputs"),
    ("DELETE", "/api/outputs"),
    ("POST", "/api/outputs/master"),
    ("POST", "/api/scenes/save"),
    ("POST", "/api/scenes/apply"),
    ("POST", "/api/presets/save"),
    ("POST", "/api/presets/load"),
]
BODIES = [
    b"",
    b"null",
    b"[]",
    b"42",
    b'"str"',
    b"{",
    b'{"name": null}',
    b'{"name": {"a": 1}}',
    b'{"volume": 1e400}',
    b'{"inputIds": [-1]}',
    b'{"name": "' + b"x" * 100000 + b'"}',
]


@pytest.mark.parametrize("method,path", ROUTES)
def test_garbage_bodies_never_5xx(api, sandbox, method, path):
    for body in BODIES:
        r = api.request(method, path, content=body, headers={"Content-Type": "application/json"})
        assert r.status_code < 500, (body[:40], r.status_code, r.text[:200])
    assert sandbox.alive()


def test_concurrent_patches(api, sandbox):
    gid = api.post("/api/groups", json={"name": "G"}).json()["id"]
    errors = []

    def hammer(k):
        import httpx

        with httpx.Client(base_url=sandbox.base_url, timeout=10) as c:
            for i in range(40):
                r = c.patch(f"/api/groups/{gid}", json={"volume": (k * 13 + i) % 100})
                if r.status_code != 200:
                    errors.append(r.status_code)

    threads = [threading.Thread(target=hammer, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert sandbox.alive()


def test_structural_churn(api, out, sandbox):
    for i in range(20):
        gid = api.post("/api/groups", json={"name": f"c{i}", "outputIds": [out]}).json()["id"]
        assert api.delete(f"/api/groups/{gid}").status_code == 204
    assert sandbox.alive()
    assert api.get("/api/state").status_code == 200


@pytest.mark.slow
def test_live_dsp_toggles_do_not_crash(api, out, capture_device, sandbox):
    """Regression: changing denoise/EQ/spatial on a running input restarts its
    processor; it used to be freed while the output thread was still mixing
    from it (access violation, mixer gone)."""
    iid = api.post("/api/inputs", json={"name": "Churn", "source": capture_device}).json()["id"]
    api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]})
    steps = [
        {"denoise": True},
        {"denoise": False},
        {"eqPreset": "voice"},
        {"denoise": True},
        {"eqPreset": ""},
        {"spatial": True},
        {"denoise": False},
        {"spatial": False},
    ] * 3
    for body in steps:
        r = api.patch(f"/api/inputs/{iid}", json=body)
        assert r.status_code == 200, r.text
        time.sleep(0.05)
    assert sandbox.alive()
    assert api.get("/api/health").status_code == 200


def test_failed_input_is_not_retried_on_every_change(api, out):
    """A missing device used to be re-opened (and logged as an error) on every
    mutation, e.g. each volume tick while dragging a fader. Now it is reported
    once as offline (info); the throttled retries add at most a few debug lines."""
    seq = api.get("/api/health").json()["logSeq"]
    iid = api.post("/api/inputs", json={"name": "Ghost", "source": "No Such Device 4242"}).json()[
        "id"
    ]
    gid = api.post("/api/groups", json={"name": "G", "inputIds": [iid], "outputIds": [out]}).json()[
        "id"
    ]
    for v in range(20):
        assert api.patch(f"/api/groups/{gid}", json={"volume": v}).status_code == 200
    entries = [
        e
        for e in api.get("/api/logs", params={"since": seq, "level": "debug"}).json()["entries"]
        if "Ghost" in e["message"]
    ]
    assert not [e for e in entries if e["level"] in ("warn", "error")], entries
    offline = [e for e in entries if e["level"] == "info" and "offline" in e["message"]]
    assert len(offline) == 1, [e["message"] for e in entries]
    retries = [e for e in entries if e["level"] == "debug" and "still offline" in e["message"]]
    assert len(retries) <= 1, "not re-opened on every change"
    inp = next(i for i in api.get("/api/state").json()["inputs"] if i["id"] == iid)
    assert inp["status"] == "offline" and "not connected" in inp["error"]


def test_a_deeply_nested_body_is_refused(api, sandbox):
    """Copying such a value used up a thread's stack and ended the engine
    (until 0.13.11). 40 KB are enough for that."""
    deep = "[" * 20000 + "]" * 20000
    gid = api.post("/api/groups", json={"name": "Deep"}).json()["id"]
    body = '{"outputGains": {"x": ' + deep + "}}"
    r = api.request("PATCH", f"/api/groups/{gid}", content=body)
    assert r.status_code == 400 and "JSON" in r.json()["error"]
    assert api.post("/api/groups", content=deep).status_code == 400
    assert sandbox.alive()


def test_an_impossible_angle_is_refused(api):
    """1e300 became infinity and was saved as null; the next start then
    skipped the whole input (until 0.13.11)."""
    ghost = {"name": "Angle", "source": "No Such Device 4242"}
    assert api.post("/api/inputs", json=ghost | {"azimuth": 1e300}).status_code == 400
    iid = api.post("/api/inputs", json=ghost).json()["id"]
    for body in ({"azimuth": 1e300}, {"elevation": -361}, {"azimuth": "left"}):
        r = api.post(f"/api/inputs/{iid}/direction", json=body)
        assert r.status_code == 400 and "-360 to 360" in r.json()["error"]
        assert api.patch(f"/api/inputs/{iid}", json=body).status_code == 400
    assert api.post(f"/api/inputs/{iid}/direction", json={"azimuth": -360}).status_code == 200


def test_a_wrong_hotkey_entry_is_skipped():
    """hotkeys.json is edited by hand. One field of the wrong type ended the
    engine at every start (until 0.13.11). No entry here is a valid hotkey, so
    none is registered with Windows."""
    sb = SandboxMixer()
    config = sb.dir / "config"
    config.mkdir(parents=True, exist_ok=True)
    wrong = [{"keys": "ctrl+f1", "action": "toggle_group_mute", "delta": "5"}, "ctrl+m"]
    (config / "hotkeys.json").write_text(json.dumps({"hotkeys": wrong}), encoding="utf-8")
    with sb:

        def skipped():
            entries = httpx.get(sb.base_url + "/api/logs", timeout=10).json()["entries"]
            return [e for e in entries if e["component"] == "hotkeys" and "skipped" in e["message"]]

        # The hotkeys are loaded shortly after the API answers.
        assert wait_for(lambda: len(skipped()) == 2), skipped()
        assert sb.alive()
