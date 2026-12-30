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

"""SSE state events and the log API."""

import contextlib
import json
import socket
import threading
import time

import httpx
import pytest
from helpers import WsClient, wait_for

from anniaudio.sandbox import SandboxMixer


def collect_sse(url, seconds, out, ready):
    try:
        with httpx.stream("GET", url, timeout=seconds + 5) as r:
            ready.set()
            end = time.monotonic() + seconds
            for line in r.iter_lines():
                if line.startswith("data: "):
                    out.append(json.loads(line[6:]))
                if time.monotonic() > end:
                    break
    except httpx.HTTPError as e:
        out.append({"error": repr(e)})
        ready.set()


@pytest.mark.slow
def test_state_events(api, sandbox):
    events, ready = [], threading.Event()
    t = threading.Thread(
        target=collect_sse, args=(sandbox.base_url + "/api/events", 2.0, events, ready)
    )
    t.start()
    ready.wait(3)
    time.sleep(0.3)
    api.post("/api/groups", json={"name": "Evented", "volume": 33})
    t.join(6)
    assert events, "expected the initial state event"
    assert "groups" in events[0]
    assert any(any(g["name"] == "Evented" for g in e.get("groups", [])) for e in events)


def test_many_open_streams_leave_the_api_answering(sandbox):
    """Each open stream holds a server thread. With 8 threads in all, a few
    clients made /api/health go unanswered, and the watchdog restarted a
    healthy engine (0.13.10)."""
    with contextlib.ExitStack() as streams:
        limits = httpx.Limits(max_connections=None)
        client = streams.enter_context(httpx.Client(base_url=sandbox.base_url, limits=limits))
        for path in ("/api/events", "/api/logs/stream?since=0") * 20:
            r = streams.enter_context(client.stream("GET", path, timeout=10))
            assert r.status_code == 200, path
        for _ in range(5):  # as the watchdog asks: a new connection, 2 s
            assert httpx.get(sandbox.base_url + "/api/health", timeout=2).status_code == 200


def volume_of(st, name):
    return next((round(g["volume"]) for g in st["groups"] if g["name"] == name), None)


@pytest.mark.slow
def test_a_stuck_websocket_client_holds_up_nobody_else(api, sandbox):
    """A program that stops reading (frozen, or in a debugger). Until 0.13.11
    the engine waited 5 s for it, and every other client with it; then it sent
    it nothing more without a word, so once it read again it showed the past."""
    since = api.get("/api/logs").json()["lastSeq"]

    def closed_by_the_engine():
        entries = api.get("/api/logs", params={"since": since}).json()["entries"]
        return any("stopped reading" in e["message"] for e in entries)

    gid = api.post("/api/groups", json={"name": "Watched"}).json()["id"]
    for i in range(40):  # a big state, so the stuck one's buffers fill soon
        api.post("/api/groups", json={"name": f"Filler {i} " + "x" * 80})
    with (
        WsClient(sandbox.port, receive_buffer=2048) as stuck,
        WsClient(sandbox.port) as other,
    ):
        slowest = 0.0
        i = 0
        give_up = time.monotonic() + 30
        while i < 120 or (i % 20 or not closed_by_the_engine()):
            assert time.monotonic() < give_up, "the stuck client is never given up"
            i += 1
            volume = 10 + i % 90
            api.patch(f"/api/groups/{gid}", json={"volume": volume})
            t0 = time.monotonic()
            while volume_of(other.state(), "Watched") != volume:
                pass
            slowest = max(slowest, time.monotonic() - t0)
        assert slowest < 3, f"another client waited {slowest:.1f} s"

        # It reads again: old states, then it learns that the connection ended,
        # and a new one starts with today's.
        stuck.read_until_closed()
        api.patch(f"/api/groups/{gid}", json={"volume": 5})
        with WsClient(sandbox.port) as again:
            assert volume_of(again.state(), "Watched") == 5


def test_the_engine_stops_quickly_with_clients_connected():
    """Also with programs that no longer read or answer: until 0.13.11 the
    engine waited for them, and stop-mixer.bat killed it after 10 s."""
    with SandboxMixer() as sb, contextlib.ExitStack() as clients:
        client = clients.enter_context(httpx.Client(base_url=sb.base_url))
        clients.enter_context(WsClient(sb.port))
        clients.enter_context(WsClient(sb.port))
        for path in ("/api/events", "/api/logs/stream"):
            clients.enter_context(client.stream("GET", path))
        t0 = time.monotonic()
        assert sb.stop() == 0
        assert time.monotonic() - t0 < 5


def test_logs_tail(api):
    api.patch("/api/groups/424242", json={"volume": 1})  # 404 -> logged as warn by the request log
    j = api.get("/api/logs", params={"limit": 50}).json()
    assert j["lastSeq"] >= 1
    assert j["entries"]
    e = j["entries"][-1]
    assert {"seq", "time", "level", "component", "message"} <= set(e)
    assert any(x["component"] == "http" and "424242" in x["message"] for x in j["entries"])


@pytest.mark.slow
def test_an_odd_address_does_not_end_the_engine(api, sandbox):
    """%FF is not valid text. The request log keeps the address, and a log
    stream that sent it on ended the whole engine (until 0.13.11)."""
    pid = api.get("/api/health").json()["pid"]
    seq = api.get("/api/logs").json()["lastSeq"]
    events, ready = [], threading.Event()
    url = sandbox.base_url + f"/api/logs/stream?since={seq}"
    t = threading.Thread(target=collect_sse, args=(url, 1.5, events, ready))
    t.start()
    ready.wait(3)
    raw = b"GET /%FF/\xff%0Aline HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
    with socket.create_connection(("127.0.0.1", sandbox.port), timeout=10) as s:
        s.sendall(raw)
        assert s.recv(12) == b"HTTP/1.1 404"
    api.patch("/api/groups/848484", json={"volume": 1})
    t.join(8)
    messages = [e.get("message", "") for e in events]
    assert any("848484" in m for m in messages), "the stream goes on after it"
    assert any("/%FF/" in m and "\n" not in m for m in messages), messages
    assert any("/%FF/" in e["message"] for e in api.get("/api/logs").json()["entries"])
    assert api.get("/api/health").json()["pid"] == pid


def test_logs_since_and_level(api):
    seq = api.get("/api/logs").json()["lastSeq"]
    api.patch("/api/groups/525252", json={"volume": 1})
    new = api.get("/api/logs", params={"since": seq}).json()["entries"]
    assert new and all(e["seq"] > seq for e in new)
    assert all(
        e["level"] in ("warn", "error")
        for e in api.get("/api/logs", params={"level": "warn"}).json()["entries"]
    )


def test_logs_bad_params(api):
    assert api.get("/api/logs", params={"since": "x"}).status_code == 400
    assert api.get("/api/logs", params={"level": "loud"}).status_code == 400


@pytest.mark.slow
def test_log_stream(api, sandbox):
    seq = api.get("/api/logs").json()["lastSeq"]
    events, ready = [], threading.Event()
    t = threading.Thread(
        target=collect_sse,
        args=(sandbox.base_url + f"/api/logs/stream?since={seq}", 2.0, events, ready),
    )
    t.start()
    ready.wait(3)
    api.patch("/api/groups/636363", json={"volume": 1})
    t.join(6)
    assert any("636363" in e.get("message", "") for e in events), events[-3:]


def test_log_file_written(api, sandbox):
    api.patch("/api/groups/747474", json={"volume": 1})
    assert wait_for(
        lambda: "747474" in sandbox.log_path.read_text(encoding="utf-8", errors="replace")
    )


def test_a_client_after_a_quiet_time_misses_no_change(api, sandbox):
    """With nobody listening the engine builds no state (0.13.12). It must not
    compare the next client's state with one from before that: here the group
    goes back to the name it had when the last client left."""
    gid = api.post("/api/groups", json={"name": "Before"}).json()["id"]

    def rename(name):
        assert api.patch(f"/api/groups/{gid}", json={"name": name}).status_code == 200

    def names(ws):
        return [g["name"] for g in ws.state()["groups"]]

    for _ in range(5):  # a broadcast between the two steps would hide the mistake
        with WsClient(sandbox.port) as ws:
            assert names(ws) == ["Before"]
            time.sleep(0.25)  # the broadcast has sent it as well
        time.sleep(0.25)  # it noticed that the client left
        rename("Meanwhile")
        with WsClient(sandbox.port) as ws:
            assert names(ws) == ["Meanwhile"]
            rename("Before")
            while names(ws) != ["Before"]:
                pass  # the timeout of WsClient ends a wait for nothing
