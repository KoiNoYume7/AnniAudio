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

"""Who may use the control API: programs on this PC yes, web pages only when
listed, other devices only with a key. The rules one by one are unit tests
(engine/tests/unit/test_api_access.cpp); here a real engine answers."""

import json
import socket

import httpx
import pytest
from helpers import WsClient, read_config, state, wait_for

from anniaudio.sandbox import SandboxMixer

PAGE = {"Origin": "https://example.com", "Content-Type": "text/plain"}
LISTED = "http://localhost:5199"
EMPTY = {"inputs": [], "groups": [], "outputs": []}


def test_a_web_page_cannot_use_the_api(api, sandbox):
    """What any open website could do until 0.13.11: a browser sends these
    requests without asking first."""
    r = api.post("/api/groups", content=json.dumps({"name": "FromAPage"}), headers=PAGE)
    assert r.status_code == 403 and PAGE["Origin"] in r.json()["error"]
    assert not any(g["name"] == "FromAPage" for g in state(api)["groups"])

    r = api.get("/api/logs", headers=PAGE)
    assert r.status_code == 403 and "entries" not in r.text
    assert "access-control-allow-origin" not in r.headers

    assert api.post("/api/shutdown", headers=PAGE).status_code == 403
    assert api.request("OPTIONS", "/api/groups", headers=PAGE).status_code == 403
    # An <img> or a link sends no Origin, but the browser marks it.
    assert api.get("/api/state", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert sandbox.alive()


def test_a_foreign_host_name_is_refused(api):
    """DNS rebinding: a page's own name, pointed at this PC."""
    assert api.get("/api/state", headers={"Host": "example.com:8850"}).status_code == 403
    assert api.get("/api/state", headers={"Host": "localhost:8850"}).status_code == 200


def test_a_web_page_cannot_read_the_websocket(sandbox):
    with pytest.raises(ConnectionError, match="403"):
        WsClient(sandbox.port, {"Origin": "https://example.com"})
    with WsClient(sandbox.port) as ws:
        assert "groups" in ws.state()


def test_a_refused_body_is_not_read_as_a_request(sandbox):
    """A second request hidden in the body of a refused one stays a body."""
    hidden = b"POST /api/shutdown HTTP/1.1\r\nHost: localhost\r\nContent-Length: 0\r\n\r\n"
    head = (
        "POST /api/groups HTTP/1.1\r\nHost: localhost\r\nOrigin: https://example.com\r\n"
        f"Content-Type: text/plain\r\nContent-Length: {len(hidden)}\r\n\r\n"
    ).encode()
    answer = b""
    with socket.create_connection(("127.0.0.1", sandbox.port), timeout=10) as s:
        s.sendall(head + hidden)
        s.shutdown(socket.SHUT_WR)
        while chunk := s.recv(4096):
            answer += chunk
    assert answer.startswith(b"HTTP/1.1 403")
    assert answer.count(b"HTTP/1.1 ") == 1, answer
    assert sandbox.alive()


def test_a_listed_page_may_use_it():
    with SandboxMixer(config=EMPTY | {"allowedOrigins": [LISTED]}) as sb:
        page = {"Origin": LISTED}
        with httpx.Client(base_url=sb.base_url, timeout=10) as api:
            # The browser's question first, then the request itself.
            r = api.request("OPTIONS", "/api/mic-path", headers=page)
            assert r.status_code == 204
            assert r.headers["access-control-allow-origin"] == LISTED
            assert "PUT" in r.headers["access-control-allow-methods"]
            r = api.post("/api/groups", json={"name": "Mine"}, headers=page)
            assert r.status_code == 201
            assert r.headers["access-control-allow-origin"] == LISTED
            assert api.get("/api/state", headers=PAGE).status_code == 403
        with WsClient(sb.port, page) as ws:
            assert ws.state()["groups"][0]["name"] == "Mine"
        # The list survives the engine's own saves (the new group caused one).
        assert wait_for(lambda: read_config(sb)["groups"])
        assert read_config(sb)["allowedOrigins"] == [LISTED]


def test_no_network_without_a_key():
    """bindAddress for the whole network but no key: until 0.13.11 only a
    warning. The mixer still runs, for this PC only, and says so."""
    with SandboxMixer(config=EMPTY | {"bindAddress": "0.0.0.0"}) as sb:
        health = httpx.get(sb.base_url + "/api/health", timeout=10).json()
        assert any("apiKey" in p for p in health["problems"])
        # 127.0.0.2 is this PC too, but only an engine on all addresses answers there.
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.2", sb.port), timeout=5)


def test_an_address_this_pc_does_not_have():
    """The engine stopped with "port in use", and the watchdog started it again and
    again: no sound, and nothing named the cause. Now it runs, for this PC only."""
    config = EMPTY | {"bindAddress": "203.0.113.7", "apiKey": "secret"}  # an address for examples
    with SandboxMixer(config=config, api_key="secret") as sb:
        key = {"X-API-Key": "secret"}
        health = httpx.get(sb.base_url + "/api/health", timeout=10, headers=key).json()
        assert any("203.0.113.7" in p for p in health["problems"]), health["problems"]
        httpx.post(sb.base_url + "/api/groups", json={"name": "Mine"}, timeout=10, headers=key)
        assert wait_for(lambda: read_config(sb)["groups"])
        assert read_config(sb)["bindAddress"] == "203.0.113.7", "the setting itself stays"


def test_a_wrong_setting_does_not_take_the_key_along():
    """Until 0.13.11 one field of the wrong type made the engine skip those
    after it, the key too: the API was open."""
    config = EMPTY | {"bindAddress": 5, "apiKey": "secret"}
    with SandboxMixer(config=config, api_key="secret") as sb:
        url = sb.base_url + "/api/state"
        assert httpx.get(url, timeout=10).status_code == 401
        assert httpx.get(url, timeout=10, headers={"X-API-Key": "secret"}).status_code == 200


def test_with_a_key_everyone_needs_it():
    with SandboxMixer(config=EMPTY | {"apiKey": "secret"}, api_key="secret") as sb:
        url = sb.base_url + "/api/state"
        assert httpx.get(url, timeout=10).status_code == 401
        assert httpx.get(url, timeout=10, headers={"X-API-Key": "wrong"}).status_code == 401
        assert httpx.get(url, timeout=10, headers={"X-API-Key": "secret"}).status_code == 200
        with pytest.raises(ConnectionError, match="401"):
            WsClient(sb.port)
