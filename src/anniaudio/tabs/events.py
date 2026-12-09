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

"""Events tab: what changed in mixer state, event by event (meters ignored)."""

from __future__ import annotations

from datetime import datetime

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Checkbox, RichLog, Static

from ..models import MixerState

NOISY = {"peak", "rms"}


def _fields(obj) -> dict:
    return {k: v for k, v in vars(obj).items() if k not in NOISY} if hasattr(obj, "__dict__") else \
        {k: getattr(obj, k) for k in obj.__dataclass_fields__ if k not in NOISY}


def diff_states(old: MixerState | None, new: MixerState | None) -> list[tuple[str, str]]:
    """List of (style, line) describing the difference, ignoring meters."""
    if old is None and new is None:
        return []
    if old is None:
        return [("green", f"snapshot: {len(new.inputs)} inputs, {len(new.groups)} groups, "
                          f"{len(new.outputs)} outputs")]
    if new is None:
        return [("red", "disconnected")]
    out: list[tuple[str, str]] = []
    if old.running != new.running:
        out.append(("yellow", f"running {old.running} → {new.running}"))
    for kind, key, label in (("inputs", "id", "input"), ("groups", "id", "group"), ("outputs", "name", "output")):
        a = {getattr(x, key): x for x in getattr(old, kind)}
        b = {getattr(x, key): x for x in getattr(new, kind)}
        for k in b.keys() - a.keys():
            out.append(("green", f"+ {label} {b[k].name!r}" + (f" (id {k})" if key == "id" else "")))
        for k in a.keys() - b.keys():
            out.append(("red", f"- {label} {a[k].name!r}"))
        for k in a.keys() & b.keys():
            fa, fb = _fields(a[k]), _fields(b[k])
            changes = [f"{f}: {fa[f]!r} → {fb[f]!r}" for f in fb if fa.get(f) != fb[f]]
            if changes:
                style = "bold red" if any(c.startswith(("status", "error")) for c in changes) else "cyan"
                out.append((style, f"~ {label} {b[k].name!r}  " + ", ".join(changes)))
    return out


class EventsPane(Vertical):
    BINDINGS = [Binding("c", "clear", "Clear")]
    DEFAULT_CSS = """
    EventsPane #ev-bar { height: 3; }
    EventsPane #ev-count { width: 1fr; padding: 1 1 0 1; color: $text-muted; }
    EventsPane RichLog { height: 1fr; border: round $primary-background; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.prev: MixerState | None = None
        self.events = 0
        self.changes = 0

    def compose(self) -> ComposeResult:
        with Horizontal(id="ev-bar"):
            yield Checkbox("Show unchanged (meter-only) events", value=False, id="ev-noisy")
            yield Static(id="ev-count")
        yield RichLog(id="ev-log", wrap=True, max_lines=5000)

    def on_mount(self) -> None:
        self.watch(self.app, "mixer_state", self.on_state, init=False)
        self.update_count()

    def on_state(self, new: MixerState | None) -> None:
        self.events += 1
        lines = diff_states(self.prev, new)
        self.prev = new
        log = self.query_one(RichLog)
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        if not lines:
            if self.query_one("#ev-noisy", Checkbox).value:
                log.write(Text(f"{ts}  (meters only)", style="dim"))
        else:
            self.changes += 1
            for style, line in lines:
                t = Text(f"{ts}  ", style="dim")
                t.append(line, style=style)
                log.write(t)
        self.update_count()

    def update_count(self) -> None:
        self.query_one("#ev-count", Static).update(f"{self.events} events · {self.changes} with changes")

    @on(Checkbox.Changed)
    def _noop(self) -> None:
        pass

    def action_clear(self) -> None:
        self.query_one(RichLog).clear()
        self.events = self.changes = 0
        self.update_count()
