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

"""The AnniAudio Textual app: one window, one mixer connection, several tabs."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.reactive import reactive
from textual.widgets import Footer, TabbedContent, TabPane

from .client import MixerClient, MixerUnavailable
from .models import Health, MixerState
from .paths import DEFAULT_PORT
from .widgets.header import StatusHeader


@dataclass(frozen=True)
class Target:
    """Which mixer the app talks to."""
    label: str           # "live" or "sandbox"
    port: int
    api_key: str | None = None


TABS = (("mixer", "Mixer"), ("logs", "Logs"), ("tests", "Tests"),
        ("process", "Process"), ("events", "Events"), ("api", "API"))


class AnniAudioApp(App):
    CSS_PATH = "app.tcss"
    TITLE = "AnniAudio"

    BINDINGS = [
        Binding("q", "quit", "Quit", priority=False),
        Binding("f1", "show_tab('mixer')", "Mixer", show=False),
        Binding("f2", "show_tab('logs')", "Logs", show=False),
        Binding("f3", "show_tab('tests')", "Tests", show=False),
        Binding("f4", "show_tab('process')", "Process", show=False),
        Binding("f5", "show_tab('events')", "Events", show=False),
        Binding("f6", "show_tab('api')", "API", show=False),
        Binding("ctrl+t", "toggle_target", "Live/Sandbox"),
    ]

    # Connection and live data, watched by the tabs.
    target: reactive[Target] = reactive(Target("live", DEFAULT_PORT), init=False)
    connected: reactive[bool] = reactive(False)
    mixer_state: reactive[MixerState | None] = reactive(None)
    health: reactive[Health | None] = reactive(None)
    # Bumped whenever the client is replaced, so stream consumers restart.
    generation: reactive[int] = reactive(0)

    def __init__(self, port: int = DEFAULT_PORT, api_key: str | None = None, start_tab: str = "mixer",
                 label: str = "live"):
        super().__init__()
        self._initial = Target(label, port, api_key)
        self._start_tab = start_tab
        self.client = MixerClient(port=port, api_key=api_key)
        self.sandbox = None          # anniaudio.sandbox.SandboxMixer while running
        self._live_target = self._initial

    # -- layout --------------------------------------------------------------
    def compose(self) -> ComposeResult:
        from .tabs.api_console import ApiConsole
        from .tabs.events import EventsPane
        from .tabs.logs import LogsPane
        from .tabs.mixer import MixerPane
        from .tabs.process import ProcessPane
        from .tabs.tests import TestsPane

        yield StatusHeader()
        with TabbedContent(initial=self._start_tab, id="tabs"):
            with TabPane("Mixer [dim]F1[/]", id="mixer"):
                yield MixerPane()
            with TabPane("Logs [dim]F2[/]", id="logs"):
                yield LogsPane()
            with TabPane("Tests [dim]F3[/]", id="tests"):
                yield TestsPane()
            with TabPane("Process [dim]F4[/]", id="process"):
                yield ProcessPane()
            with TabPane("Events [dim]F5[/]", id="events"):
                yield EventsPane()
            with TabPane("API [dim]F6[/]", id="api"):
                yield ApiConsole()
        yield Footer()

    def on_mount(self) -> None:
        self.target = self._initial
        self._connect()
        self.set_interval(2.0, self._poll_health)

    # -- connection ----------------------------------------------------------
    def _connect(self) -> None:
        self.connected = False
        self.mixer_state = None
        self.health = None
        self.workers.cancel_group(self, "connection")
        self._state_stream()
        self.call_later(self._poll_health)

    @work(group="connection", exclusive=False, exit_on_error=False)
    async def _state_stream(self) -> None:
        client = self.client

        def on_status(ok: bool) -> None:
            if client is self.client:
                self.connected = ok
                if not ok:
                    self.mixer_state = None

        async for st in client.state_events(on_status=on_status):
            if client is not self.client:
                return
            self.mixer_state = st

    async def _poll_health(self) -> None:
        client = self.client
        try:
            h = await client.health()
        except MixerUnavailable:
            h = None
        except Exception:
            h = None
        if client is self.client:
            self.health = h

    async def switch_target(self, target: Target) -> None:
        """Point every tab at another mixer (live or sandbox)."""
        old = self.client
        self.client = MixerClient(port=target.port, api_key=target.api_key)
        self.target = target
        self.generation += 1
        self._connect()
        await old.close()
        self.notify(f"Now controlling the {target.label} mixer on port {target.port}")

    async def action_toggle_target(self) -> None:
        if self.target.label == "sandbox":
            await self.switch_target(self._live_target)
        else:
            if self.sandbox is None or not self.sandbox.alive():
                self.notify("Start a sandbox first (Process tab, 'Start sandbox').", severity="warning")
                return
            await self.switch_target(Target("sandbox", self.sandbox.port))

    # Where focus lands when a tab is shown.
    TAB_FOCUS = {"mixer": "#mx-groups", "logs": "#log-view", "tests": "#tests-table",
                 "process": "#p-build", "events": "#ev-log", "api": "#api-path"}

    def action_show_tab(self, tab: str) -> None:
        # Drop focus first: if a widget in the old tab kept it, Textual would
        # move focus to its hidden sibling, which re-activates the old tab.
        self.set_focus(None)
        self.query_one("#tabs", TabbedContent).active = tab
        self.call_after_refresh(self._focus_tab, tab)

    def _focus_tab(self, tab: str) -> None:
        try:
            self.query_one(self.TAB_FOCUS[tab]).focus()
        except Exception:
            pass

    def on_tabbed_content_tab_activated(self, ev: TabbedContent.TabActivated) -> None:
        if ev.pane.id and self.focused is None:
            self._focus_tab(ev.pane.id)

    async def on_unmount(self) -> None:
        await self.client.close()
        if self.sandbox is not None:
            await asyncio.to_thread(self.sandbox.stop)

    # -- helpers for tabs ------------------------------------------------------
    def report_error(self, err: Exception, what: str = "") -> None:
        msg = getattr(err, "message", None) or str(err)
        self.notify(f"{what}: {msg}" if what else msg, severity="error", timeout=6)
