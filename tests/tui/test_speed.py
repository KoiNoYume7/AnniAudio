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

"""What keeps the TUI quick, and what it shows after skipping work (0.13.10).

No mixer runs: states are handed to the app, so these tests count redraws and
writes instead of measuring time, which would depend on how busy the PC is.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest
from rich.text import Text
from textual._compositor import Compositor
from textual.widgets import DataTable, RichLog

from anniaudio import devtools
from anniaudio.app import HEALTH_MISSES, AnniAudioApp
from anniaudio.client import MixerClient, MixerUnavailable
from anniaudio.models import Group, Health, Input, MixerState, Output
from anniaudio.sandbox import free_port
from anniaudio.views.events import diff_states
from anniaudio.views.mixer import MixerView
from anniaudio.views.mixer_text import is_old_app_cable
from anniaudio.widgets.steady import same_content

STATE = MixerState(
    running=True,
    inputs=(Input(1, "Spotify.exe", "application", "Spotify.exe", status="active"),),
    groups=(
        Group(1, "Music", input_ids=(1,), output_ids=("Speakers",)),
        Group(2, "Chat", output_ids=("Speakers",)),
    ),
    outputs=(
        Output("Speakers", group_ids=(1, 2), status="active", mixing_groups=2),
        Output("Buds", status="offline"),
    ),
)


def moved(n: int) -> MixerState:
    """The same mixer a moment later: only measured values differ."""
    x = 0.1 + n * 0.05
    return replace(
        STATE,
        inputs=tuple(replace(i, peak=x, capture_ms=5 + x) for i in STATE.inputs),
        groups=tuple(replace(g, peak=x) for g in STATE.groups),
        outputs=tuple(
            replace(o, peak=x, path_ms=30 + x, drift_ppm=x, source_ms=9 + x, buffer_ms=20 + x)
            for o in STATE.outputs
        ),
    )


@pytest.fixture
def app_with(monkeypatch, tmp_path):
    """An app nothing connects: the test sets its state."""
    monkeypatch.setenv("ANNIAUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(AnniAudioApp, "_connect", lambda self: None)
    port = free_port()

    def make(view: str = "mixer", label: str = "sandbox") -> AnniAudioApp:
        return AnniAudioApp(port=port, start_view=view, label=label, settings_dir=tmp_path)

    return make


async def test_a_state_message_never_repaints_the_whole_screen(app_with, monkeypatch):
    app = app_with()
    async with app.run_test(size=(160, 45)) as pilot:
        app.mixer_state = STATE
        await pilot.pause(0.3)
        full: list[int] = []
        original = Compositor.render_full_update

        def spy(self, *args, **kwargs):
            full.append(1)
            return original(self, *args, **kwargs)

        monkeypatch.setattr(Compositor, "render_full_update", spy)
        table = app.query_one("#mx-groups", DataTable)
        before = table.get_cell("g:1", "meter")
        for n in range(1, 6):
            app.mixer_state = moved(n)
            await pilot.pause(0.05)
        assert table.get_cell("g:1", "meter") != before  # the meters did move
        assert full == []


async def test_hidden_views_do_no_work_and_catch_up(app_with, monkeypatch):
    drawn: list[int] = []
    asked: list[int] = []
    monkeypatch.setattr(MixerView, "update_cards", lambda self, st: drawn.append(1))
    monkeypatch.setattr(
        devtools, "mixer_status", lambda port: asked.append(1) or devtools.MixerStatus(port)
    )
    app = app_with("api")
    async with app.run_test(size=(160, 45)) as pilot:
        await pilot.pause()
        written: list[object] = []
        log = app.query_one("#ev-log", RichLog)
        original = log.write
        monkeypatch.setattr(
            log, "write", lambda c, *a, **k: written.append(c) or original(c, *a, **k)
        )
        app.mixer_state = STATE
        louder = replace(STATE.groups[0], volume=55.0)
        app.mixer_state = replace(moved(3), groups=(louder, STATE.groups[1]))
        app.health = Health(version="1.2.3")
        await pilot.pause(0.2)
        assert (drawn, asked, written) == ([], [], [])

        app.action_show_view("mixer")
        await pilot.pause(0.2)
        assert "55%" in str(app.query_one("#mx-groups", DataTable).get_cell("g:1", "pct"))
        app.action_show_view("events")
        await pilot.pause(0.2)
        assert any("volume: 100.0 → 55.0" in str(line) for line in written)
        app.action_show_view("process")
        await pilot.pause(0.2)
        assert asked


def test_measured_values_are_not_events():
    assert diff_states(STATE, moved(3)) == []


async def test_a_row_gets_its_colour_back_when_its_device_does(app_with):
    app = app_with()
    async with app.run_test(size=(160, 45)) as pilot:
        app.mixer_state = STATE
        await pilot.pause(0.1)
        table = app.query_one("#mx-outputs", DataTable)
        grey = table.get_cell("o:Buds", "name").style
        back = replace(STATE.outputs[1], status="active")
        app.mixer_state = replace(STATE, outputs=(STATE.outputs[0], back))
        await pilot.pause(0.1)
        colour = table.get_cell("o:Buds", "name").style
        assert colour != grey
        assert colour == table.get_cell("o:Speakers", "name").style


def test_same_content_sees_colours():
    assert same_content(Text("a", style="red"), Text("a", style="red"))
    assert not same_content(Text("a", style="red"), Text("a", style="blue"))
    assert same_content("a", "a") and not same_content("a", "b")


async def test_open_groups_are_remembered(app_with):
    """Per live mixer, in the state folder; a sandbox starts closed."""
    for label, opened in (("live", set()), ("live", {1}), ("sandbox", set())):
        app = app_with(label=label)
        async with app.run_test(size=(160, 45)) as pilot:
            app.mixer_state = STATE
            await pilot.pause(0.1)
            view = app.query_one(MixerView)
            assert view.expanded == opened, label
            if not opened:
                view.action_expand()  # the first group is selected
                assert view.expanded == {1}


async def test_one_late_health_answer_is_not_a_stopped_mixer(app_with, monkeypatch):
    app = app_with()
    async with app.run_test(size=(160, 45)):
        app.connected = True
        app.health = Health(version="1.2.3")

        async def late() -> Health:
            raise MixerUnavailable("timed out")

        monkeypatch.setattr(app.client, "health", late)
        for _ in range(HEALTH_MISSES - 1):
            await app._poll_health()
            assert app.health is not None
        await app._poll_health()
        assert app.health is None


def test_an_old_cable_input_is_not_taken_for_an_app():
    old = Input(1, "rustdesk.exe", "device", "System (Virtual Audio Cable)", status="offline")
    assert is_old_app_cable(old)
    assert not is_old_app_cable(Input(2, "rustdesk.exe", "application", "rustdesk.exe"))
    assert not is_old_app_cable(Input(3, "Line 1", "device", "Line 1 (Virtual Audio Cable)"))


# -- the client against a tiny server ------------------------------------------------


async def test_a_slow_reader_gets_the_newest_state():
    """States that arrived while the TUI was busy are skipped, not queued."""
    sent = asyncio.Event()
    last = 40

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
        for n in range(last + 1):
            writer.write(b"data: " + json.dumps({"controlPort": n}).encode() + b"\n\n")
            await writer.drain()
            if n == 0:
                await asyncio.sleep(0.05)  # the first one is read on its own
        sent.set()
        await reader.read()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    got: list[int] = []
    async with server, asyncio.timeout(30), MixerClient(port=port) as client:
        async for state in client.state_events():
            got.append(state.control_port)
            if got[-1] == last:
                break
            await asyncio.wait_for(sent.wait(), 10)  # busy until all were sent
            await asyncio.sleep(0.2)
    assert got[-1] == last and len(got) <= 3, got


async def test_a_read_on_a_closed_connection_is_asked_again():
    """The mixer closes idle connections; a read that hits that is repeated,
    a write is not (it may have been done)."""
    seen: list[bytes] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        seen.append(head.split(b" ")[0])
        if len(seen) != 2 and seen[-1] == b"GET":
            body = b'{"version":"1"}'
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server, MixerClient(port=port) as client:
        assert (await client.health()).version == "1"
        assert (await client.health()).version == "1"  # dropped once, asked again
        with pytest.raises(MixerUnavailable):
            await client.request("POST", "/api/shutdown")
    assert seen == [b"GET", b"GET", b"GET", b"POST"]
