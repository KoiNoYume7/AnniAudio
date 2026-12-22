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

"""Events view: what changed in mixer state, event by event (meters ignored)."""

from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Any, ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.widgets import Checkbox, RichLog, Static

from ..models import MixerState
from ..widgets.steady import SteadyStatic
from ..widgets.style import Tones
from .base import View

#: Measured values: they move in every state message, so they are not changes.
#: A new measured field belongs here too (0.13.10: the latencies were missing,
#: which made 35 lines a second out of nothing).
NOISY = {
    "peak",
    "rms",
    "capture_ms",
    "period_ms",
    "buffer_ms",
    "source_ms",
    "path_ms",
    "drift_ppm",
}
MAX_LINES = 2000


def _fields(obj: Any) -> dict[str, Any]:
    return (
        {k: v for k, v in vars(obj).items() if k not in NOISY}
        if hasattr(obj, "__dict__")
        else {k: getattr(obj, k) for k in obj.__dataclass_fields__ if k not in NOISY}
    )


def diff_states(old: MixerState | None, new: MixerState | None) -> list[tuple[str, str]]:
    """List of (kind, line) describing the difference, ignoring measured values.

    kind is one of "added", "removed", "changed", "problem" or "info".
    """
    if old is None and new is None:
        return []
    if new is None:
        return [("removed", "disconnected")]
    if old is None:
        return [
            (
                "added",
                f"snapshot: {len(new.inputs)} inputs, {len(new.groups)} groups, "
                f"{len(new.outputs)} outputs",
            )
        ]
    out: list[tuple[str, str]] = []
    if old.running != new.running:
        out.append(("info", f"running {old.running} → {new.running}"))
    for kind, key, label in (
        ("inputs", "id", "input"),
        ("groups", "id", "group"),
        ("outputs", "name", "output"),
    ):
        a = {getattr(x, key): x for x in getattr(old, kind)}
        b = {getattr(x, key): x for x in getattr(new, kind)}
        for k in b.keys() - a.keys():
            out.append(
                ("added", f"+ {label} {b[k].name!r}" + (f" (id {k})" if key == "id" else ""))
            )
        for k in a.keys() - b.keys():
            out.append(("removed", f"- {label} {a[k].name!r}"))
        for k in a.keys() & b.keys():
            fa, fb = _fields(a[k]), _fields(b[k])
            changes = [f"{f}: {fa[f]!r} → {fb[f]!r}" for f in fb if fa.get(f) != fb[f]]
            if changes:
                style = (
                    "problem"
                    if any(c.startswith(("status", "error")) for c in changes)
                    else "changed"
                )
                out.append((style, f"~ {label} {b[k].name!r}  " + ", ".join(changes)))
    return out


def kind_style(t: Tones, kind: str) -> str:
    return {
        "added": t.success,
        "removed": t.error,
        "changed": t.secondary,
        "problem": f"bold {t.error}",
        "info": t.warning,
        "meters": t.faint,
    }.get(kind, t.foreground)


class EventsView(View):
    FOCUS = "#ev-log"
    BINDINGS: ClassVar[list[BindingType]] = [Binding("c", "clear", "Clear")]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.prev: MixerState | None = None
        self.events = 0
        self.changes = 0
        self.unwritten: deque[tuple[str, str, str]] = deque(maxlen=MAX_LINES)

    def compose(self) -> ComposeResult:
        with Horizontal(id="ev-bar", classes="toolbar"):
            yield Checkbox("Show meter-only events", value=False, id="ev-noisy")
            yield SteadyStatic(id="ev-count")
        yield RichLog(id="ev-log", wrap=True, max_lines=MAX_LINES, classes="panel")

    def on_mount(self) -> None:
        self.query_one(
            "#ev-log", RichLog
        ).border_title = "State changes: what became different in the mixer"
        self.watch(self.app, "mixer_state", self.on_state, init=False)
        self.update_count()

    def on_state(self, new: MixerState | None) -> None:
        self.events += 1
        lines = diff_states(self.prev, new)
        self.prev = new
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        if lines:
            self.changes += 1
            self.unwritten.extend((ts, kind, line) for kind, line in lines)
        elif self.query_one("#ev-noisy", Checkbox).value:
            self.unwritten.append((ts, "meters", "(meters only)"))
        self.write_lines()

    def on_shown(self) -> None:
        self.write_lines()

    def write_lines(self) -> None:
        """Write what is waiting, if the view is on screen: writing wraps and
        styles each line, which a hidden view would do for nobody."""
        if not self.showing:
            return
        tn = self.tones
        log = self.query_one(RichLog)
        while self.unwritten:
            ts, kind, line = self.unwritten.popleft()
            t = Text(f"{ts}  ", style=tn.faint)
            t.append(line, style=kind_style(tn, kind))
            log.write(t)
        self.update_count()

    def update_count(self) -> None:
        self.query_one("#ev-count", Static).update(
            f"{self.events} events · {self.changes} with changes"
        )

    @on(Checkbox.Changed)
    def _noop(self) -> None:
        pass

    def action_clear(self) -> None:
        self.query_one(RichLog).clear()
        self.unwritten.clear()
        self.events = self.changes = 0
        self.update_count()
