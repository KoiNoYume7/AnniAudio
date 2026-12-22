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
import threading
import time

import httpx
from helpers import wait_for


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


def test_logs_tail(api):
    api.patch("/api/groups/424242", json={"volume": 1})  # 404 -> logged as warn by the request log
    j = api.get("/api/logs", params={"limit": 50}).json()
    assert j["lastSeq"] >= 1
    assert j["entries"]
    e = j["entries"][-1]
    assert {"seq", "time", "level", "component", "message"} <= set(e)
    assert any(x["component"] == "http" and "424242" in x["message"] for x in j["entries"])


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
