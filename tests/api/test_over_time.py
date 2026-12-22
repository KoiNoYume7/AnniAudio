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

"""Things that happen over time (0.13.5): a device lost again and again, a
device that fails or is slow to open, the engine killed in the middle of a
save, a config broken while the engine was stopped, a second engine on the
same port, many clients at once.

The faults come from the engine's test hooks (--test-hooks, POST
/api/test/*), never from real devices: nothing is unplugged and nothing is
audible (outputs muted at 0 %, --no-windows-volume).
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
from helpers import find, wait_for

from anniaudio.models import Health
from anniaudio.sandbox import SandboxError, SandboxMixer

MISSING_MIC = "zz AnniAudio unplugged test microphone"


def two_groups(out: str) -> dict:
    return {
        "outputs": [{"name": out, "master": 0, "muted": True}],
        "inputs": [],
        "groups": [
            {"id": 1, "name": "Main", "volume": 80, "inputIds": [], "outputIds": [out]},
            {"id": 2, "name": "Side", "volume": 30, "inputIds": [], "outputIds": [out]},
        ],
    }


def log_count(api: httpx.Client, text: str) -> int:
    entries = api.get("/api/logs", params={"limit": 2000}).json()["entries"]
    return sum(text in e.get("message", "") for e in entries)


def saved(sb: SandboxMixer) -> dict:
    for _ in range(50):
        try:
            return json.loads(sb.config_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            time.sleep(0.02)  # caught mid-write
    return json.loads(sb.config_path.read_text(encoding="utf-8"))


def saved_volume(sb: SandboxMixer, name: str) -> float:
    return round(find(saved(sb)["groups"], name=name)["volume"])


@pytest.fixture
def hooked(render_device):
    """A sandbox with test hooks, two groups on one muted output."""
    with (
        SandboxMixer(config=two_groups(render_device), test_hooks=True) as sb,
        httpx.Client(base_url=sb.base_url, timeout=10) as api,
    ):
        yield sb, api, render_device
        assert sb.alive(), f"mixer died:\n{sb.output()}"


def back_with_groups(api: httpx.Client, out: str) -> dict | None:
    o = find(api.get("/api/state").json()["outputs"], name=out)
    return o if o and o["status"] == "active" and o["mixingGroups"] == 2 else None


# -- devices ---------------------------------------------------------------------


def test_an_output_lost_again_and_again_comes_back_each_time(hooked):
    """Five unplugs in a row (a loose cable, a flaky Bluetooth link): each time
    the output reopens with both groups and its level; nothing piles up."""
    _sb, api, out = hooked
    for n in range(1, 6):
        assert api.post("/api/test/device-lost", json={"output": out}).status_code == 200
        back = f"output '{out}' is available again"
        assert wait_for(lambda n=n, back=back: log_count(api, back) == n, 15), (
            f"round {n}: not back"
        )
        o = wait_for(lambda: back_with_groups(api, out), 5)
        assert o, f"round {n}: {find(api.get('/api/state').json()['outputs'], name=out)}"
        assert o["muted"] and round(o["master"]) == 0
    assert len(api.get("/api/state").json()["outputs"]) == 1


def test_an_output_gone_before_it_starts_goes_offline_quietly(render_device):
    """0.13.9: a device that is gone when a route starts it (a display's audio
    with the screen off) is offline like an unplug: one info line, no error,
    no retry on every route change; it comes back with its group."""
    cfg = {
        "outputs": [{"name": render_device, "master": 0, "muted": True}],
        "inputs": [],
        "groups": [],
    }
    with (
        SandboxMixer(config=cfg, test_hooks=True) as sb,
        httpx.Client(base_url=sb.base_url, timeout=10) as api,
    ):
        out = render_device
        r = api.post("/api/groups", json={"name": "Main", "outputIds": [out]})
        assert r.status_code == 201, r.text
        gid = r.json()["id"]
        # Nothing routed: the output stops (it starts again with a route).
        assert api.patch(f"/api/groups/{gid}", json={"outputIds": []}).status_code == 200
        assert wait_for(
            lambda: find(api.get("/api/state").json()["outputs"], name=out)["status"] != "active"
        )
        assert api.post("/api/test/device-lost", json={"output": out}).status_code == 200
        assert api.patch(f"/api/groups/{gid}", json={"outputIds": [out]}).status_code == 200
        # More route changes while it is gone must not try (and log) again.
        for v in (10, 20, 30):
            api.patch(f"/api/groups/{gid}", json={"volume": v})
        o = wait_for(
            lambda: (
                lambda o: o if o and o["status"] == "active" and o["mixingGroups"] == 1 else None
            )(find(api.get("/api/state").json()["outputs"], name=out)),
            15,
        )
        assert o, find(api.get("/api/state").json()["outputs"], name=out)
        assert log_count(api, "the device went away before it started") == 1
        errors = api.get("/api/logs", params={"level": "error", "limit": 2000}).json()["entries"]
        assert errors == [], errors
        assert sb.alive(), f"mixer died:\n{sb.output()}"


def test_an_output_that_fails_to_open_says_why_and_is_tried_again(hooked):
    """A device that is there but cannot be opened (in exclusive use, a
    Bluetooth profile still setting up) shows as an error with the reason, and
    the output comes back on a later try."""
    _sb, api, out = hooked
    assert api.post("/api/test/device-open", json={"fail": 1}).status_code == 200
    assert api.post("/api/test/device-lost", json={"output": out}).status_code == 200

    def failed():
        o = find(api.get("/api/state").json()["outputs"], name=out)
        return o if o and o["status"] == "error" else None

    o = wait_for(failed, 10)
    assert o, "the failed open is not shown"
    assert o["error"] == "failed by a test hook"
    assert o["muted"] and round(o["master"]) == 0
    assert log_count(api, f"output '{out}' is connected but cannot be opened") == 1
    assert wait_for(lambda: back_with_groups(api, out), 20), "the output was not tried again"


def test_a_slow_device_does_not_hold_up_the_api(hooked):
    """A device that takes seconds to open (a waking Bluetooth headset) is
    opened outside the mixer's lock: the API keeps answering meanwhile. It used
    to wait for the device."""
    _sb, api, out = hooked
    assert api.post("/api/test/device-open", json={"delayMs": 3000}).status_code == 200
    assert api.post("/api/test/device-lost", json={"output": out}).status_code == 200
    assert wait_for(lambda: not back_with_groups(api, out), 5), "the loss was not noticed"
    slowest, n = 0.0, 0
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        t = time.monotonic()
        api.patch("/api/groups/1", json={"volume": n % 100})
        back = back_with_groups(api, out)
        slowest = max(slowest, time.monotonic() - t)
        n += 1
        if back:
            break
    else:
        pytest.fail("the output did not come back")
    # The open alone takes 3 s: a request that waited for it took that long.
    assert slowest < 1.5, f"a request took {slowest:.1f} s while the device opened"
    assert log_count(api, f"output '{out}' is available again") == 1


# -- the config ------------------------------------------------------------------


def test_a_crash_in_the_middle_of_a_save_loses_nothing_saved(hooked):
    """The engine dies half-way through writing the config (a crash, a power
    cut): the file it had saved before is still whole and loads as it was."""
    sb, api, _out = hooked
    assert api.patch("/api/groups/1", json={"volume": 55}).status_code == 200
    assert wait_for(lambda: saved_volume(sb, "Main") == 55, 5)
    assert api.post("/api/test/crash-during-save").status_code == 200
    api.patch("/api/groups/1", json={"volume": 33})
    assert wait_for(lambda: not sb.alive(), 10), "the hook did not end the engine"
    assert sb.proc is not None and sb.proc.returncode == 0xDEAD

    sb.start(fresh=False)
    st = api.get("/api/state").json()
    assert round(find(st["groups"], name="Main")["volume"]) == 55
    assert round(find(st["groups"], name="Side")["volume"]) == 30
    assert api.get("/api/health").json()["problems"] == [], "the saved file was damaged"
    assert not Path(str(sb.config_path) + ".unreadable.json").exists()


def test_a_config_broken_while_stopped_starts_from_the_last_good_copy(hooked):
    """The config is not JSON any more (an edit by hand, a disk fault): the
    engine keeps the broken file, starts from the copy it saved last and says
    so in /api/health. It used to refuse to start, again and again under the
    watchdog."""
    sb, api, out = hooked
    assert api.patch("/api/groups/1", json={"volume": 55}).status_code == 200
    assert wait_for(lambda: saved_volume(sb, "Main") == 55, 5)
    sb.kill()
    broken = '{"groups": [ {"name": "Main", "volume": 90,, } '
    sb.config_path.write_text(broken, encoding="utf-8")

    sb.start(fresh=False)
    st = api.get("/api/state").json()
    assert [g["name"] for g in st["groups"]] == ["Main", "Side"]
    assert round(find(st["groups"], name="Main")["volume"]) == 55
    assert find(st["outputs"], name=out)["muted"]
    health = api.get("/api/health").json()
    problems = health["problems"]
    assert len(problems) == 1 and "could not be read" in problems[0], problems
    assert Health.from_json(health).problems == tuple(problems)  # what the TUI reads
    kept = Path(str(sb.config_path) + ".unreadable.json")
    assert kept.read_text(encoding="utf-8") == broken, "the broken file is kept as it was"
    assert saved(sb)["groups"], "the config is readable again"


def test_a_broken_config_with_no_good_copy_starts_an_empty_mixer(render_device):
    sb = SandboxMixer(test_hooks=True)
    try:
        sb.config_path.parent.mkdir(parents=True, exist_ok=True)
        sb.config_path.write_text("not json at all", encoding="utf-8")
        sb.start(fresh=False)
        with httpx.Client(base_url=sb.base_url, timeout=10) as api:
            st = api.get("/api/state").json()
            assert st["groups"] == [] and st["outputs"] == []
            problems = api.get("/api/health").json()["problems"]
            assert len(problems) == 1 and "an empty mixer" in problems[0], problems
        kept = Path(str(sb.config_path) + ".unreadable.json")
        assert kept.read_text(encoding="utf-8") == "not json at all"
    finally:
        sb.stop()


# -- the port --------------------------------------------------------------------


def test_a_second_engine_on_the_same_port_stops_before_opening_devices(render_device):
    """Starting the engine while one runs (a second autostart, a double click)
    used to start a second mixer on the same port, both playing. Now the second
    one stops at once with exit code 3, before it opens any device."""
    with SandboxMixer(config={"outputs": [], "inputs": [], "groups": []}) as first:
        second = SandboxMixer(port=first.port, config=two_groups(render_device))
        try:
            # start() returns once the port answers, which the first one does.
            second.start()
            assert wait_for(lambda: not second.alive(), 10), "a second engine runs on the same port"
            assert second.proc is not None and second.proc.returncode == 3
            log = second.log_path.read_text(encoding="utf-8", errors="replace")
            assert "is in use (is AnniAudio already running?)" in log
            assert "loaded" not in log, "it loaded its config (and opened devices) first"
            assert first.alive()
        finally:
            second.stop()


def test_a_port_held_by_another_program_stops_the_engine_with_code_3(render_device):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        sb = SandboxMixer(port=port, config=two_groups(render_device))
        try:
            with pytest.raises(SandboxError, match="exited with 3"):
                sb.start()
        finally:
            sb.stop()


# -- many clients ----------------------------------------------------------------


def test_many_clients_at_once_each_get_what_they_asked_for(render_device):
    """Several clients change things at the same time (GUI, TUI, Loupedeck,
    hotkeys) while another adds and removes inputs and one listens to the state
    stream. Every request succeeds, each client's last value is what stays (in
    the state and in the saved file), and the stream keeps up."""
    n_groups = 6
    cfg = {
        "outputs": [{"name": render_device, "master": 0, "muted": True}],
        "inputs": [],
        "groups": [
            {"id": i, "name": f"G{i}", "volume": 50, "inputIds": [], "outputIds": [render_device]}
            for i in range(1, n_groups + 1)
        ],
    }
    with (
        SandboxMixer(config=cfg) as sb,
        httpx.Client(base_url=sb.base_url, timeout=10) as api,
    ):
        errors: list[str] = []
        last: dict[int, tuple[int, bool]] = {}
        events: list[dict] = []
        stop = threading.Event()

        def owner(gid: int) -> None:
            with httpx.Client(base_url=sb.base_url, timeout=10) as c:
                for i in range(30):
                    vol, muted = (gid * 7 + i * 3) % 100, i % 2 == 0
                    r = c.patch(f"/api/groups/{gid}", json={"volume": vol, "muted": muted})
                    if r.status_code != 200:
                        errors.append(f"G{gid}: {r.status_code} {r.text}")
                    last[gid] = (vol, muted)

        def churn() -> None:
            with httpx.Client(base_url=sb.base_url, timeout=10) as c:
                for i in range(15):
                    r = c.post(
                        "/api/inputs",
                        json={"name": f"churn{i}", "type": "device", "source": MISSING_MIC},
                    )
                    if r.status_code not in (200, 201):
                        errors.append(f"add input: {r.status_code} {r.text}")
                        continue
                    r = c.delete(f"/api/inputs/{r.json()['id']}")
                    if r.status_code not in (200, 204):
                        errors.append(f"remove input: {r.status_code} {r.text}")

        def listen() -> None:
            try:
                with httpx.stream("GET", sb.base_url + "/api/events", timeout=30) as r:
                    for line in r.iter_lines():
                        if line.startswith("data: "):
                            events.append(json.loads(line[6:]))
                        if stop.is_set():
                            return
            except httpx.HTTPError as e:
                errors.append(f"stream: {e!r}")

        listener = threading.Thread(target=listen)
        listener.start()
        workers = [threading.Thread(target=owner, args=(g,)) for g in range(1, n_groups + 1)]
        workers.append(threading.Thread(target=churn))
        for t in workers:
            t.start()
        for t in workers:
            t.join()

        assert not errors, errors[:5]
        st = api.get("/api/state").json()
        got = {g["id"]: (round(g["volume"]), g["muted"]) for g in st["groups"]}
        assert got == last
        assert st["inputs"] == [], "inputs left over from the add/remove client"
        o = find(st["outputs"], name=render_device)
        assert o["mixingGroups"] == n_groups and o["muted"] and round(o["master"]) == 0

        def stream_caught_up() -> bool:
            if not events:
                return False
            final = {g["id"]: (round(g["volume"]), g["muted"]) for g in events[-1]["groups"]}
            return final == last

        assert wait_for(stream_caught_up, 5), "the state stream did not catch up"
        stop.set()
        api.patch("/api/groups/1", json={"volume": last[1][0]})  # one more event ends the listener
        listener.join(10)

        def file_caught_up() -> bool:
            groups = saved(sb)["groups"]
            return {g["id"]: (round(g["volume"]), g["muted"]) for g in groups} == last

        assert wait_for(file_caught_up, 5), "the saved config does not hold the last values"
        assert sb.alive()
