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

"""The top bar: brand, which mixer is controlled, connection, problems, clock."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static

from .. import __version__
from ..models import MixerState
from .steady import SteadyStatic
from .style import Tones, format_uptime, gradient, tones

if TYPE_CHECKING:
    from ..app import AnniAudioApp

#: Equaliser bars: the AnniAudio mark.
MARK = "▁▃▅▇▅▂▄▆ "


def brand(t: Tones) -> Text:
    out = gradient(MARK, t.secondary, t.primary)
    out.append("anniaudio", style=f"bold {t.foreground}")
    out.append(f"  v{__version__}", style=t.faint)
    return out


def problems(state: MixerState | None) -> list[str]:
    """Human-readable list of broken inputs and outputs. Offline (unplugged)
    devices are normal and not listed."""
    if state is None:
        return []
    out = [f"input {i.name}: {i.error or i.status}" for i in state.inputs if i.status == "error"]
    out += [f"output {o.name}: {o.error or o.status}" for o in state.outputs if o.status == "error"]
    return out


class TopBar(Horizontal):
    """Three rows high; refreshed whenever the app's connection data changes."""

    _bad: list[str] | None = None  # the problems shown (None: not drawn yet)

    @property
    def anni(self) -> AnniAudioApp:
        return cast("AnniAudioApp", self.app)

    def compose(self) -> ComposeResult:
        yield SteadyStatic(id="brand")
        yield SteadyStatic(id="target-info")
        yield SteadyStatic(id="target-pill", classes="pill")
        yield SteadyStatic(id="conn-pill", classes="pill")
        yield SteadyStatic(id="problems-pill", classes="pill")
        yield SteadyStatic(id="clock")

    def on_mount(self) -> None:
        for attr in ("target", "connected", "health"):
            self.watch(self.app, attr, lambda *_: self.refresh_bar(), init=False)
        self.watch(self.app, "mixer_state", lambda *_: self.refresh_problems(), init=False)
        self.app.theme_changed_signal.subscribe(self, lambda _: self.refresh_bar())
        self.set_interval(1.0, self._tick)
        self.refresh_bar()

    def _tick(self) -> None:
        self.query_one("#clock", Static).update(datetime.now().strftime("%H:%M"))

    def refresh_bar(self) -> None:
        app = self.anni
        t = tones(app)
        self.query_one("#brand", Static).update(brand(t))

        target = app.target
        info = Text()
        info.append(f"127.0.0.1:{target.port}", style=t.muted)
        h = app.health
        if h is not None and app.connected:
            info.append(f"   engine v{h.version}", style=t.faint)
            info.append(f"   up {format_uptime(h.uptime_sec)}", style=t.faint)
        self.query_one("#target-info", Static).update(info)

        tp = self.query_one("#target-pill", Static)
        tp.update(target.label.upper())
        tp.set_class(target.label == "live", "-live")
        tp.set_class(target.label != "live", "-sandbox")

        cp = self.query_one("#conn-pill", Static)
        cp.update("● CONNECTED" if app.connected else "○ NO MIXER")
        cp.set_class(app.connected, "-ok")
        cp.set_class(not app.connected, "-bad")

        self.refresh_problems()
        self._tick()

    def refresh_problems(self) -> None:
        """The problems pill: all of the bar that a state message can change."""
        bad = problems(self.anni.mixer_state)
        if bad == self._bad:
            return
        self._bad = bad
        pp = self.query_one("#problems-pill", Static)
        pp.update(f"⚠ {len(bad)} PROBLEM{'S' if len(bad) != 1 else ''}")
        pp.display = bool(bad)
        tip = "\n".join(bad) if bad else None
        if pp.tooltip != tip:
            pp.tooltip = tip
