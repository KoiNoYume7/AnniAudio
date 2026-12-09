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

"""One-line status header: target, connection, version, uptime, problems."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static

from ..models import Health, MixerState


def format_uptime(sec: int) -> str:
    h, rem = divmod(max(sec, 0), 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


def problems(state: MixerState | None) -> list[str]:
    """Human-readable list of broken inputs/outputs."""
    if state is None:
        return []
    out = [f"input {i.name}: {i.error or i.status}" for i in state.inputs if i.status in ("error", "lost")]
    out += [f"output {o.name}: {o.error or o.status}" for o in state.outputs if o.status == "lost"]
    return out


class StatusHeader(Static):
    DEFAULT_CSS = """
    StatusHeader { height: 1; background: $panel; padding: 0 1; }
    """

    def on_mount(self) -> None:
        for attr in ("target", "connected", "mixer_state", "health"):
            self.watch(self.app, attr, lambda *_: self.refresh_text(), init=False)
        self.refresh_text()

    def refresh_text(self) -> None:
        app = self.app
        t = Text()
        t.append(" AnniAudio ", style="bold reverse")
        t.append("  ")
        target = app.target
        t.append(f" {target.label.upper()} ", style="bold black on green" if target.label == "live"
                 else "bold black on magenta")
        t.append(f" :{target.port}  ", style="dim")
        if app.connected:
            t.append("● connected", style="green")
        else:
            t.append("○ no mixer", style="bold red")
        h: Health | None = app.health
        if h is not None:
            t.append(f"   v{h.version}", style="dim")
            t.append(f"   up {format_uptime(h.uptime_sec)}", style="dim")
            t.append(f"   pid {h.pid}", style="dim")
        st = app.mixer_state
        if st is not None:
            t.append(f"   {len(st.inputs)} in · {len(st.groups)} groups · {len(st.outputs)} out", style="dim")
            bad = problems(st)
            if bad:
                t.append(f"   ⚠ {len(bad)} problem(s)", style="bold yellow")
        self.update(t)
