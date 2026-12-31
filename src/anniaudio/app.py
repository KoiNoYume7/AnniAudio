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

"""The AnniAudio Textual app: one window, one mixer connection, several views.

Layout (AnniZip style): a top bar with the brand and status pills, a sidebar
to navigate (keys 1-6), and the active view. Colours come from the shared Anni
palettes (``anni.tui.AnniApp``): F2 cycles them, F3 reloads, F4 shows them.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.notifications import SeverityLevel
from textual.reactive import reactive
from textual.screen import Screen
from textual.theme import Theme
from textual.widgets import ContentSwitcher, Footer, Static

from anni.tui import AnniApp

from . import __version__
from .client import MixerClient, MixerError
from .models import Health, LogEntry, MixerState
from .paths import DEFAULT_PORT
from .views.base import View
from .widgets.nav import VIEWS, NavItem
from .widgets.steady import SteadyStatic
from .widgets.style import format_uptime, tones
from .widgets.topbar import TopBar

if TYPE_CHECKING:
    from .sandbox import SandboxMixer


@dataclass(frozen=True)
class Target:
    """Which mixer the app talks to."""

    label: str  # "live" or "sandbox"
    port: int
    api_key: str | None = None


VIEW_IDS = tuple(v.id for v in VIEWS)
#: Health answers missed in a row (every 2 s) before a mixer whose state stream
#: still runs is shown as not running.
CRASH_IS_NEWS_S = 120  # said when the engine started this soon after its crash
HEALTH_MISSES = 3


class MainScreen(Screen[None]):
    """Without Textual's own first focus: it goes to any widget, even in a hidden
    view, and _focus_view then moved it once more, on a slow start after the
    user had already pressed Tab."""

    AUTO_FOCUS = ""


class AnniAudioApp(AnniApp):
    CSS_PATH = "app.tcss"
    TITLE = "AnniAudio"
    SUB_TITLE = f"v{__version__}"
    DEFAULT_PALETTE = "sakura-night"

    BINDINGS: ClassVar[list[BindingType]] = [
        *AnniApp.BINDINGS,
        Binding("q", "quit", "Quit"),
        Binding("ctrl+t", "toggle_target", "Target"),
        *(Binding(v.key, f"show_view('{v.id}')", v.title, show=False) for v in VIEWS),
    ]

    # Connection and live data, watched by the views, which redraw what they
    # show themselves. repaint=False matters: a reactive on the app repaints the
    # whole screen on every change otherwise, and mixer_state changes five times
    # a second (0.13.10: that was most of the TUI's input delay).
    target: reactive[Target] = reactive(Target("live", DEFAULT_PORT), init=False, repaint=False)
    connected: reactive[bool] = reactive(False, repaint=False)
    mixer_state: reactive[MixerState | None] = reactive(None, repaint=False)
    health: reactive[Health | None] = reactive(None, repaint=False)
    # Bumped whenever the client is replaced, so stream consumers restart.
    generation: reactive[int] = reactive(0, repaint=False)

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        api_key: str | None = None,
        start_view: str = "mixer",
        label: str = "live",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._initial = Target(label, port, api_key)
        self._start_view = start_view if start_view in VIEW_IDS else "mixer"
        self.client = MixerClient(port=port, api_key=api_key)
        self.sandbox: SandboxMixer | None = None  # while a sandbox mixer runs
        self._announced: set[tuple[int, str]] = set()  # (engine pid, problem) said once
        self._health_misses = 0
        self.live_target = self._initial
        # Before the views mount: they read it to know whose groups they show.
        self.set_reactive(AnniAudioApp.target, self._initial)

    # -- layout --------------------------------------------------------------
    def compose(self) -> ComposeResult:
        from .views.api import ApiView
        from .views.events import EventsView
        from .views.logs import LogsView
        from .views.mixer import MixerView
        from .views.process import ProcessView
        from .views.tests import ChecksView

        yield TopBar(id="topbar")
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                section = ""
                for info in VIEWS:
                    if info.section != section:
                        section = info.section
                        yield Static(section, classes="side-heading")
                    yield NavItem(info)
                yield Static(classes="side-spacer")
                yield Static("ENGINE", classes="side-heading")
                yield SteadyStatic(id="side-engine")
            with ContentSwitcher(initial=self._start_view, id="views"):
                yield MixerView(id="mixer")
                yield LogsView(id="logs")
                yield ChecksView(id="tests")
                yield ProcessView(id="process")
                yield EventsView(id="events")
                yield ApiView(id="api")
        yield Footer()

    def on_mount(self) -> None:
        super().on_mount()
        self.theme_changed_signal.subscribe(self, self._theme_changed)
        for attr in ("target", "connected", "health"):
            self.watch(self, attr, lambda *_: self._refresh_side(), init=False)
        self._mark_nav(self._start_view)
        self.call_after_refresh(self._focus_view, self._start_view)
        self._refresh_side()
        self._connect()
        self.set_interval(2.0, self._poll_health)

    def _theme_changed(self, _theme: Theme) -> None:
        for view in self.query(View):
            view.on_theme_changed()
        for item in self.query(NavItem):
            item.refresh()
        self._refresh_side()

    def _refresh_side(self) -> None:
        try:
            side = self.query_one("#side-engine", Static)
        except NoMatches:
            return
        t = tones(self)
        out = Text()
        h = self.health
        if self.connected and h is not None:
            out.append("● ", style=t.success)
            out.append(f"v{h.version}\n", style=t.foreground)
            out.append(f"  pid {h.pid}\n", style=t.muted)
            out.append(f"  up {format_uptime(h.uptime_sec)}\n", style=t.muted)
            if h.problems:
                # Worked around at startup (a config replaced): stays until
                # the engine restarts, so it cannot be missed (docs/CONFIG.md).
                n = len(h.problems)
                out.append(f"⚠ {n} problem{'s' if n > 1 else ''}\n", style=f"bold {t.warning}")
                out.append("  see the Engine tab\n", style=t.muted)
        else:
            out.append("○ ", style=t.error)
            out.append("not running\n", style=t.muted)
        out.append(f"  port {self.target.port}\n\n", style=t.muted)
        other = "live" if self.target.label == "sandbox" else "sandbox"
        key = f"bold {t.foreground} on {t.panel}"
        out.append(" ctrl+t ", style=key)
        out.append(f"  {other}\n", style=t.muted)
        out.append("   F2   ", style=key)
        out.append("  theme", style=t.muted)
        side.update(out)

    # -- navigation ----------------------------------------------------------
    def get_default_screen(self) -> Screen[None]:
        return MainScreen(id="_default")

    @property
    def current_view(self) -> str | None:
        return self.query_one("#views", ContentSwitcher).current

    def action_show_view(self, view: str) -> None:
        if view not in VIEW_IDS:
            return
        self.query_one("#views", ContentSwitcher).current = view
        self.query_one(f"#{view}", View).on_shown()
        self._mark_nav(view)
        self.call_after_refresh(self._focus_view, view)

    def _mark_nav(self, view: str) -> None:
        for item in self.query(NavItem):
            item.set_class(item.info.id == view, "-active")
            item.refresh()

    def _focus_view(self, view: str) -> None:
        try:
            widget = self.query_one(f"#{view}", View)
            if widget.FOCUS:
                widget.query_one(widget.FOCUS).focus()
        except NoMatches:
            pass

    @on(NavItem.Selected)
    def _nav_clicked(self, event: NavItem.Selected) -> None:
        self.action_show_view(event.view)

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
            h: Health | None = await client.health()
        except MixerError:
            h = None
        except Exception:  # anything else from a half-open connection
            h = None
        if client is not self.client:
            return
        if h is None and self.connected and self.health is not None:
            # One late answer (a busy laptop) is not a stopped mixer while the
            # state stream still runs: the sidebar said "not running" for it.
            self._health_misses += 1
            if self._health_misses < HEALTH_MISSES:
                return
        else:
            self._health_misses = 0
        self.announce_problems(h)
        self.health = h

    def announce_problems(self, h: Health | None) -> None:
        """Say each startup problem once per engine (they repeat in every poll)."""
        if h is None:
            return
        said = list(h.problems)
        # A crash just before this engine started: that is why it started.
        if h.last_crash and h.started_at - h.last_crash.at < CRASH_IS_NEWS_S:
            said.append(
                f"it crashed and was started again: {h.last_crash.what} (see the Engine tab)"
            )
        for p in said:
            key = (h.pid, p)
            if key not in self._announced:
                self._announced.add(key)
                self.notify(
                    p, title="The engine worked around a problem", severity="warning", timeout=12
                )

    async def switch_target(self, target: Target) -> None:
        """Point every view at another mixer (live or sandbox)."""
        old = self.client
        self.client = MixerClient(port=target.port, api_key=target.api_key)
        self.target = target
        self.generation += 1
        self._connect()
        await old.close()
        self.notify(f"Now controlling the {target.label} mixer on port {target.port}")

    async def action_toggle_target(self) -> None:
        if self.target.label == "sandbox":
            await self.switch_target(self.live_target)
        else:
            if self.sandbox is None or not self.sandbox.alive():
                self.notify("Start a sandbox first (Engine view, 'Sandbox').", severity="warning")
                return
            await self.switch_target(Target("sandbox", self.sandbox.port))

    async def on_unmount(self) -> None:
        await self.client.close()
        if self.sandbox is not None:
            await asyncio.to_thread(self.sandbox.stop)

    # -- helpers for views ---------------------------------------------------
    def notify(
        self,
        message: str,
        *,
        title: str = "",
        severity: SeverityLevel = "information",
        timeout: float | None = None,
        markup: bool = True,
    ) -> None:
        """Show a toast; warnings and errors also go to the Logs view (component
        "tui"), so a refused or failed action can still be read afterwards."""
        super().notify(message, title=title, severity=severity, timeout=timeout, markup=markup)
        if severity == "information":
            return
        try:
            from .views.logs import LogsView

            logs = self.query_one(LogsView)
        except NoMatches:
            return
        level = "error" if severity == "error" else "warn"
        text = Text.from_markup(message).plain if markup else message
        logs.add_entry(LogEntry(-1, int(time.time() * 1000), level, "tui", text))

    def report_error(self, err: Exception, what: str = "") -> None:
        msg = getattr(err, "message", None) or str(err)
        self.notify(f"{what}: {msg}" if what else msg, severity="error", timeout=6)
