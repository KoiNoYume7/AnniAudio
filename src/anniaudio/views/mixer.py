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

"""Mixer view: groups (virtual cables) on the left, outputs on the right.

Keys follow the original curses TUI so muscle memory carries
over; every action is an API call, state comes back over SSE. Volume/mute
changes are shown optimistically for a moment so the UI doesn't rubber-band
against the ~200 ms SSE echo.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable
from dataclasses import dataclass, replace
from typing import Any, ClassVar

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Grid, Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from .. import routing
from ..client import LatestWins, MixerError
from ..models import (
    AUTO_MAX_LATENCY_MS,
    AUTO_OUTPUT,
    Application,
    Endpoint,
    Group,
    Input,
    MicPathStatus,
    MixerState,
    Output,
    SingleCableStatus,
)
from ..widgets.cards import MetricCard
from ..widgets.confirm import ConfirmScreen, PickScreen, PromptScreen
from ..widgets.steady import SteadyStatic
from ..widgets.style import Tones, fader, gradient, key_hint, level_to_pct, meter
from ..widgets.table import RowCachedTable
from ..widgets.topbar import MARK
from .base import View

__all__ = ["MixerView", "Overlay", "Row", "build_rows", "level_to_pct"]

OVERLAY_SECONDS = 1.5
MISMATCH_GRACE_SECONDS = 8.0
APPS_REFRESH_SECONDS = 2.5
# Apps are read every APPS_REFRESH_SECONDS: hold a level just set until then.
APP_HOLD_SECONDS = 2 * APPS_REFRESH_SECONDS


# -- pure helpers ----------------------------------------------------------------


CABLE_HINTS = ("virtual audio cable", "vb-audio", "cable input", "cable output", "voicemeeter")


def looks_like_cable(name: str) -> bool:
    return any(h in name.lower() for h in CABLE_HINTS)


def cable_capture_side(render: str, captures: list[str]) -> str | None:
    """The recording side of a virtual cable, when it can be told by name: the
    same name (Virtual Audio Cable's "Line 1"), or VB-Cable's Input/Output pair."""
    for c in captures:
        if c.lower() == render.lower():
            return c
    if "cable input" in render.lower():
        want = render.lower().replace("cable input", "cable output")
        for c in captures:
            if c.lower() == want:
                return c
    return None


def latency_line(o: Output) -> str:
    """The output's latency setting and, while it plays, what is measured."""
    setting = f"{o.latency_ms} ms" if o.latency_ms else "auto"
    if o.period_ms:
        setting += f" ({o.period_ms:.0f} ms periods{', short' if o.short_period else ''})"
    out = f"latency {setting}"
    if o.buffer_ms:
        if o.path_ms:
            out += f" · measured {o.path_ms:.0f} ms source → device"
            out += f" ({o.buffer_ms:.0f} queued, {o.source_ms:.0f} at the sources)"
        else:
            out += f" · {o.buffer_ms:.0f} ms queued"
            if o.source_ms:
                out += f" + {o.source_ms:.0f} ms at the sources"
        if abs(o.drift_ppm) >= 1:
            out += f" · clock {o.drift_ppm:+.0f} ppm"
    if o.glitches or o.underruns:
        out += f" · {o.glitches} glitches, {o.underruns} source gaps"
    st = o.sound_test
    if st:
        total = (o.path_ms or st.path_ms or st.queue_ms) + st.after_windows_ms
        out += (
            f"\nsound test (T): +{st.after_windows_ms:.0f} ms after Windows, ~{total:.0f} ms in all"
        )
    return out


def mic_caption(ms: MicPathStatus) -> str:
    """INPUTS card line for a working mic path: where it goes and whether the
    signal really comes out of the cable (checked on its recording side)."""
    short = ms.path.capture.split(" (")[0]
    verdict = {"ok": "signal ok", "quiet": "quiet", "unknown": "not checked"}.get(ms.signal, "")
    return f"mic → {short}" + (f" · {verdict}" if verdict else "")


def clamp_vol(v: float, top: float = 200.0) -> float:
    return max(0.0, min(top, v))


def master_top(o: Output) -> float:
    """An output that follows its Windows volume ends at Windows' 100 %."""
    return 100.0 if o.windows_volume_active else 200.0


class Overlay:
    """Short-lived optimistic values layered over server state."""

    def __init__(self, seconds: float = OVERLAY_SECONDS):
        self.seconds = seconds
        self._vals: dict[tuple[str, object, str], tuple[Any, float]] = {}

    def put(
        self, kind: str, ident: object, field: str, value: object, seconds: float | None = None
    ) -> None:
        hold = self.seconds if seconds is None else seconds
        self._vals[(kind, ident, field)] = (value, time.monotonic() + hold)

    def get(self, kind: str, ident: object, field: str, current: Any) -> Any:
        v = self._vals.get((kind, ident, field))
        if v is None:
            return current
        if time.monotonic() > v[1]:
            del self._vals[(kind, ident, field)]
            return current
        return v[0]

    def _fields(self, kind: str, ident: object) -> dict[str, Any]:
        now = time.monotonic()
        out = {}
        for (k, i, f), (val, exp) in list(self._vals.items()):
            if k == kind and i == ident:
                if now > exp:
                    del self._vals[(k, i, f)]
                else:
                    out[f] = val
        return out

    def apply(self, st: MixerState) -> MixerState:
        if not self._vals:
            return st
        return replace(
            st,
            groups=tuple(replace(g, **self._fields("group", g.id)) for g in st.groups),
            inputs=tuple(replace(i, **self._fields("input", i.id)) for i in st.inputs),
            outputs=tuple(replace(o, **self._fields("output", o.name)) for o in st.outputs),
        )


@dataclass(frozen=True)
class Row:
    key: str
    kind: str  # group | input | app
    group: Group
    input: Input | None = None
    app: Application | None = None


def build_rows(
    st: MixerState, expanded: set[int], apps_by_dest: dict[str, list[Application]]
) -> list[Row]:
    rows: list[Row] = []
    for g in st.groups:
        rows.append(Row(f"g:{g.id}", "group", g))
        if g.id not in expanded:
            continue
        for iid in g.input_ids:
            inp = st.input(iid)
            if inp:
                rows.append(Row(f"i:{g.id}:{iid}", "input", g, input=inp))
        if g.cable:
            for a in apps_by_dest.get(g.cable, []):
                rows.append(Row(f"a:{g.id}:{a.pid}", "app", g, app=a))
    return rows


def status_style(t: Tones, status: str) -> str:
    return {
        "active": t.success,
        "idle": t.faint,
        "offline": t.muted,
        "error": f"bold {t.error}",
    }.get(status, t.muted)


def group_tint(t: Tones, g: Group) -> str:
    return g.color if g.color.startswith("#") else t.primary


def pad_cells(cells: tuple[object, ...]) -> tuple[object, ...]:
    """Push every cell down one line: the blank line spaces groups apart."""
    out: list[object] = []
    for c in cells:
        if isinstance(c, Text):
            out.append(Text("\n").append_text(c))
        elif isinstance(c, str):
            out.append("\n" + c)
        else:
            out.append(c)
    return tuple(out)


def offline_splash(t: Tones) -> Text:
    art = Text(justify="center")
    art.append_text(gradient(MARK.strip() * 4, t.secondary, t.primary))
    art.append("\n\n")
    art.append("a n n i a u d i o", style=f"bold {t.foreground}")
    art.append("\n")
    art.append("no mixer is answering on this port", style=t.muted)
    art.append("\n\n\n")
    art.append_text(key_hint(t, "4", "Engine view: start the mixer or a sandbox"))
    art.append("\n\n")
    art.append_text(key_hint(t, "ctrl+t", "switch between the live mixer and a sandbox"))
    art.append("\n\n")
    art.append("or run .\\start-mixer.bat", style=t.faint)
    return art


# -- the pane ------------------------------------------------------------------------


class MixerView(View):
    FOCUS = "#mx-groups"

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("j", "cursor(1)", "Down", show=False),
        Binding("k", "cursor(-1)", "Up", show=False),
        Binding("plus,equals_sign", "nudge(5)", "+5%", show=False),
        Binding("minus", "nudge(-5)", "-5%", show=False),
        # The tables use row cursors, so left/right are free for the faders.
        Binding("right", "nudge(5)", "Volume ←→", show=False, priority=True),
        Binding("left", "nudge(-5)", "-5%", show=False, priority=True),
        Binding("shift+right", "nudge(1)", "+1%", show=False, priority=True),
        Binding("shift+left", "nudge(-1)", "-1%", show=False, priority=True),
        Binding("v", "set_volume", "Volume"),
        Binding("m", "mute", "Mute"),
        Binding("e", "expand", "Expand", show=False),
        Binding("c", "connect", "Connect"),
        Binding("x", "send_level", "Send", show=False),
        Binding("i", "add_source", "Add src", show=False),
        Binding("a", "add_app", "Add app", show=False),
        Binding("g", "add_group", "New group"),
        Binding("o", "add_output", "Add out", show=False),
        Binding("C", "set_cable", "Cable", show=False),
        Binding("r", "rename", "Rename", show=False),
        Binding("d,delete", "delete", "Delete"),
        Binding("n", "new_apps", "New apps", show=False),
        Binding("N", "toggle_denoise", "Denoise", show=False),
        Binding("E", "toggle_eq", "EQ", show=False),
        Binding("H", "toggle_spatial", "3D", show=False),
        Binding("Y", "aim", "Aim", show=False),
        Binding("S", "scenes", "Scenes", show=False),
        Binding("O", "single_cable", "One cable", show=False),
        Binding("W", "windows_volume", "Win volume", show=False),
        Binding("P", "mic_path", "Mic path", show=False),
        Binding("L", "latency", "Latency", show=False),
        Binding("T", "sound_test", "Sound test", show=False),
        Binding("D", "auto_device", "Device", show=False),
        Binding("s", "save_preset", "Save", show=False),
        Binding("R", "refresh", "Refresh", show=False),
        Binding("question_mark", "help", "Keys"),
    ]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.overlay = Overlay()
        self.expanded: set[int] = set()
        self.endpoints: list[Endpoint] = []
        self._shown_cells: dict[str, dict[str, tuple[object, ...]]] = {}
        self._detail_edge = ""
        self.apps: list[Application] = []
        self.configured: dict[int, str] = {}
        self.rules = routing.AppRules()
        self.tracker: routing.RouteTracker | None = None
        self.handled: set[int] = set()
        self.pending_new: list[Application] = []
        self.cable_status: SingleCableStatus | None = None
        self.mic_status: MicPathStatus | None = None
        self.mismatch_since: dict[int, float] = {}
        self.rows: list[Row] = []
        self.state: MixerState | None = None
        self.writes = LatestWins(on_error=lambda e: self.anni.report_error(e))
        self._group_keys: list[str] = []
        self._output_keys: list[str] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="mx-live"):
            with Grid(classes="cards"):
                yield MetricCard("GROUPS", id="card-groups", classes="-primary")
                yield MetricCard("INPUTS", id="card-inputs", classes="-secondary")
                yield MetricCard("OUTPUTS", id="card-outputs", classes="-success")
                yield MetricCard("APPS PLAYING", id="card-apps", classes="-warning")
            with Vertical(id="mx-main"):
                with Vertical(id="mx-groups-panel", classes="panel"):
                    yield RowCachedTable(
                        id="mx-groups",
                        cursor_type="row",
                        zebra_stripes=False,
                        cursor_foreground_priority="renderable",
                    )
                with Vertical(id="mx-outputs-panel", classes="panel"):
                    yield RowCachedTable(
                        id="mx-outputs",
                        cursor_type="row",
                        zebra_stripes=False,
                        cursor_foreground_priority="renderable",
                    )
            yield SteadyStatic(id="mx-detail")
        yield Static(id="mx-offline")

    def on_mount(self) -> None:
        self.query_one("#mx-groups-panel").border_title = "Groups"
        self.query_one("#mx-outputs-panel").border_title = "Outputs"
        g = self.query_one("#mx-groups", DataTable)
        for label, key, width in (
            ("", "arrow", 1),
            ("", "link", 1),
            ("NAME", "name", 18),
            ("VOLUME", "fader", 16),
            ("", "pct", 5),
            ("LEVEL", "meter", 12),
            ("", "mute", 4),
            ("ROUTING", "info", None),
        ):
            g.add_column(label, key=key, width=width)
        o = self.query_one("#mx-outputs", DataTable)
        for label, key, width in (
            ("", "link", 1),
            ("NAME", "name", 32),
            ("MASTER", "fader", 16),
            ("", "pct", 5),
            ("LEVEL", "meter", 12),
            ("STATE", "status", None),
        ):
            o.add_column(label, key=key, width=width)
        self.watch(self.app, "mixer_state", self.on_state, init=False)
        self.watch(self.app, "generation", lambda *_: self.on_target_changed(), init=False)
        self.on_target_changed()
        self.set_interval(APPS_REFRESH_SECONDS, self.refresh_apps)

    def on_theme_changed(self) -> None:
        self.query_one("#mx-offline", Static).update(offline_splash(self.tones))
        self._group_keys = []  # force a full redraw with the new colours
        self._output_keys = []
        self.render_tables()

    # -- data flow ---------------------------------------------------------------
    def on_target_changed(self) -> None:
        self.tracker = routing.RouteTracker(self.anni.target.port)
        self.handled.clear()
        self.pending_new.clear()
        self.expanded.clear()
        self._tracker_loaded = False
        self.on_state(self.anni.mixer_state)
        self.refresh_endpoints()

    def on_state(self, st: MixerState | None) -> None:
        self.set_class(st is None, "offline")
        self.state = st
        if st is None:
            self.query_one("#mx-offline", Static).update(offline_splash(self.tones))
            return
        if not self._tracker_loaded and self.tracker is not None and self.routing_enabled:
            self.tracker.load(st)
            self._tracker_loaded = True
        self.render_tables()

    @property
    def view(self) -> MixerState | None:
        return self.overlay.apply(self.state) if self.state else None

    @work(group="mx-endpoints", exclusive=True, exit_on_error=False)
    async def refresh_endpoints(self) -> None:
        with contextlib.suppress(MixerError):
            self.endpoints = await self.anni.client.endpoints()

    @work(group="mx-apps", exclusive=True, exit_on_error=False)
    async def refresh_apps(self) -> None:
        if self.state is None:
            return
        try:
            apps = await self.anni.client.applications()
        except MixerError:
            return  # keep the last good list
        self.apps = routing.routable_apps(apps)
        if self.state.single_cable.enabled:
            with contextlib.suppress(MixerError):
                self.cable_status = await self.anni.client.single_cable()
        else:
            self.cable_status = None
        if self.state.mic_path.enabled:
            with contextlib.suppress(MixerError):
                self.mic_status = await self.anni.client.mic_path()
        else:
            self.mic_status = None
        pids = [a.pid for a in apps if a.pid and not a.is_input and not a.is_system]
        with contextlib.suppress(MixerError):  # cheap; keeps the names current
            self.endpoints = await self.anni.client.endpoints()
        names = {e.id: e.name for e in self.endpoints if e.is_render}
        self.configured = await asyncio.to_thread(routing.configured_routes, pids, names)
        await self.scan_new_apps()
        self.render_tables()

    @property
    def routing_enabled(self) -> bool:
        """Windows per-app routing is system-wide, so only the live mixer may change it."""
        return self.anni.target.label == "live" and routing.router_available()

    async def scan_new_apps(self) -> None:
        if self.state is None or self.tracker is None or not self.routing_enabled:
            return
        if self.state.single_cable.enabled:
            self.pending_new = []  # the engine assigns apps on the cable itself
            return
        tracked = {r.pid for r in self.tracker.snapshot().values()}
        res = routing.scan_new_apps(
            self.apps,
            self.endpoints,
            self.state,
            self.rules,
            self.configured,
            self.handled,
            tracked,
        )
        for msg in res.problems:
            self.app.notify(msg, severity="warning")
        known = {a.pid for a in self.pending_new}
        self.pending_new += [a for a in res.new if a.pid not in known]
        for a, g in res.auto:
            if await self.assign_app(g, a, quiet=True):
                self.app.notify(f"Auto-routed {a.name} → {g.name}")

    # -- rendering -----------------------------------------------------------------
    def render_tables(self) -> None:
        st = self.view
        if st is None:
            return
        apps_by_dest = routing.apps_by_destination(self.apps, self.configured)
        self.rows = build_rows(st, self.expanded, apps_by_dest)
        rows: list[tuple[str, tuple[object, ...], int]] = []
        for n, r in enumerate(self.rows):
            nxt = self.rows[n + 1] if n + 1 < len(self.rows) else None
            last = nxt is None or nxt.group.id != r.group.id
            cells = self.group_cells(r, st, last)
            if r.kind == "group" and n > 0:
                rows.append((r.key, pad_cells(cells), 2))
            else:
                rows.append((r.key, cells, 1))
        self._fill(self.query_one("#mx-groups", RowCachedTable), rows, "_group_keys")
        self._fill(
            self.query_one("#mx-outputs", RowCachedTable),
            [(f"o:{o.name}", self.output_cells(o, st), 1) for o in st.outputs],
            "_output_keys",
        )
        panel = self.query_one("#mx-groups-panel")
        panel.border_subtitle = (
            f"{len(self.pending_new)} new app(s) · press n" if self.pending_new else "? keys"
        )
        ctx = self.context_group()
        self.query_one("#mx-outputs-panel").border_subtitle = (
            f"● = fed by {ctx.name}" if ctx and self.focused_pane() == "groups" else ""
        )
        self.update_cards(st)
        self.update_detail()

    def update_cards(self, st: MixerState) -> None:
        t = self.tones
        muted = sum(1 for g in st.groups if g.muted)
        unrouted = sum(1 for g in st.groups if not g.output_ids)
        cap = Text()
        if muted:
            cap.append(f"{muted} muted", style=t.muted)
        if unrouted:
            cap.append(("  ·  " if muted else "") + f"{unrouted} no output", style=t.warning)
        self.query_one("#card-groups", MetricCard).set(str(len(st.groups)), cap)

        active = sum(1 for i in st.inputs if i.status == "active")
        failing = sum(1 for i in st.inputs if i.status == "error")
        offline = sum(1 for i in st.inputs if i.status == "offline")
        ms = self.mic_status if st.mic_path.enabled else None
        if failing:
            cap = Text(f"{failing} failing", style=t.error)
        elif ms and ms.problems:
            cap = Text(f"mic: {ms.problems[0]}"[:30], style=t.warning)
        elif ms:
            cap = Text(mic_caption(ms)[:30], style=t.success if ms.signal == "ok" else t.faint)
        elif offline:
            cap = Text(f"{offline} offline", style=t.muted)
        else:
            cap = Text("all healthy", style=t.faint)
        self.query_one("#card-inputs", MetricCard).set(f"{active}/{len(st.inputs)} active", cap)

        if st.outputs:
            first = st.outputs[0]
            cap = Text(first.name[:28], style=t.faint)
            bad = [o for o in st.outputs if o.status == "error"]
            unplugged = [o for o in st.outputs if o.status == "offline"]
            if bad:
                cap = Text(f"{len(bad)} failing", style=t.error)
            elif unplugged:
                cap = Text(f"{len(unplugged)} offline", style=t.muted)
        else:
            cap = Text("press o to add one", style=t.warning)
        self.query_one("#card-outputs", MetricCard).set(str(len(st.outputs)), cap)

        playing = [a for a in self.apps if a.is_active and not a.is_input and not a.is_system]
        cs = self.cable_status if st.single_cable.enabled else None
        if cs and cs.problems:
            cap = Text(f"one cable: {cs.problems[0]}"[:30], style=t.warning)
        elif cs and cs.unassigned:
            cap = Text(f"one cable · {len(cs.unassigned)} in no group", style=t.warning)
        elif cs:
            cap = Text(f"one cable · new → {cs.cable.default_group}"[:30], style=t.success)
        elif self.pending_new:
            cap = Text(f"{len(self.pending_new)} new · press n", style=t.warning)
        else:
            cap = Text(", ".join(a.name for a in playing[:3])[:30], style=t.faint)
        self.query_one("#card-apps", MetricCard).set(str(len(playing)), cap)

    def _fill(
        self,
        table: RowCachedTable,
        rows: list[tuple[str, tuple[object, ...], int]],
        attr: str,
    ) -> None:
        """Rows are (key, cells, height). Same keys: update changed cells in place.

        Cells that did not change are left alone, and RowCachedTable repaints
        only the rows that did: a state message that changes nothing visible
        costs no redraw, and a moving meter redraws its own row only.
        """
        keys = [k for k, _, _ in rows]
        cols = [c.key for c in table.columns.values()]
        shown: dict[str, tuple[object, ...]] = self._shown_cells.setdefault(attr, {})
        if keys == getattr(self, attr):
            changes: list[tuple[str, str, object]] = []
            for key, cells, _ in rows:
                before = shown.get(key, ())
                for n, (col, val) in enumerate(zip(cols, cells, strict=False)):
                    if n >= len(before) or before[n] != val:
                        changes.append((key, str(col.value), val))
                shown[key] = cells
            table.set_cells(changes)
            return
        selected = self._selected_key(table)
        table.clear()
        shown.clear()
        for key, cells, height in rows:
            table.add_row(*cells, key=key, height=height)
            shown[key] = cells
        setattr(self, attr, keys)
        if selected in keys:
            table.move_cursor(row=keys.index(selected), animate=False)

    @staticmethod
    def _selected_key(table: DataTable[object]) -> str | None:
        if table.row_count == 0:
            return None
        try:
            return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        except Exception:
            return None

    def group_cells(self, r: Row, st: MixerState, last: bool = True) -> tuple[object, ...]:
        t = self.tones
        g = r.group
        if r.kind == "group":
            arrow = Text("▾" if g.id in self.expanded else "▸", style=t.muted)
            link: object = ""
            out = self.selected_output() if self.focused_pane() == "outputs" else None
            if out is not None:
                fed = out.name in g.output_ids
                link = Text("●" if fed else "○", style=group_tint(t, g) if fed else t.faint)
            name = Text("▍", style=group_tint(t, g))
            name.append(g.name, style=f"bold {t.faint}" if g.muted else f"bold {t.foreground}")
            sends = ", ".join(
                o if abs(g.send_gain(o) - 100) < 0.5 else f"{o}@{g.send_gain(o):.0f}%"
                for o in g.output_ids
            )
            mode = f"cable {routing.short_cable(g.cable)}" if g.cable else "loopback"
            info = Text(f"{len(g.input_ids)} in · {mode}", style=t.muted)
            inputs = [st.input(i) for i in g.input_ids]
            bad = [i for i in inputs if i and i.status == "error"]
            offline = [i for i in inputs if i and i.status == "offline"]
            if bad:
                info.append(f"  ⚠ {len(bad)} failing", style=f"bold {t.error}")
            elif offline:
                info.append(f"  {len(offline)} offline", style=t.muted)
            if sends:
                info.append(f"  → {sends}", style=t.faint)
            elif not g.output_ids:
                info.append("  → not connected (c)", style=t.warning)
            pct = Text(f"{g.volume:>3.0f}%", style=t.faint if g.muted else t.foreground)
            mute = Text(" M ", style=t.on(t.error)) if g.muted else ""
            return (
                arrow,
                link,
                name,
                fader(t, g.volume, 16, g.muted),
                pct,
                meter(t, max(g.peak, g.rms), 12),
                mute,
                info,
            )
        if r.kind == "input":
            i = r.input
            assert i is not None
            label = (
                (routing.short_cable(g.cable) + " VAC")
                if g.cable and i.source == g.cable
                else i.name
            )
            fx = []
            if i.denoise:
                fx.append("NS")
            if i.eq_preset:
                fx.append("EQ")
            if i.spatial:
                fx.append(f"3D{int(i.azimuth):+d}")
            kind = {"application": "app", "device": "device"}.get(i.type, i.type)
            info = Text(f"{kind}{' · ' + ' '.join(fx) if fx else ''}  ", style=t.secondary)
            info.append(i.status, style=status_style(t, i.status))
            if i.error and i.status == "error":  # offline needs no explanation here
                info.append(f"  {i.error}", style=t.error)
            if self.idle_reason(i):  # the details panel says why
                info.append("  not captured", style=t.warning)
            warn = self.route_warning(i)
            if warn:
                info.append(
                    f"  {warn}", style=t.faint if warn.startswith("(") else f"bold {t.warning}"
                )
            return (
                "",
                "",
                Text(f" {'└' if last else '├'} {label}", style=t.muted),
                fader(t, i.volume, 16, i.muted),
                Text(f"{i.volume:>3.0f}%", style=t.faint if i.muted else t.muted),
                meter(t, max(i.peak, i.rms), 12),
                Text(" M ", style=t.on(t.error)) if i.muted else "",
                info,
            )
        a = r.app
        assert a is not None
        marker = "♪" if a.is_active else "·"
        info = Text(
            a.window_title[:40]
            if a.window_title and a.window_title.lower() != a.name.lower()
            else "",
            style=t.faint,
        )
        if a.endpoint and g.cable and a.endpoint != g.cable:
            info.append(
                f"  ! still on {routing.short_cable(a.endpoint)}: restart the app to apply",
                style=f"bold {t.warning}",
            )
        vol, muted = self.app_level(a)
        return (
            "",
            "",
            Text(
                f" {'└' if last else '├'} {marker} {a.name}",
                style=t.foreground if a.is_active else t.faint,
            ),
            fader(t, vol, 16, muted, top=100.0),
            Text(f"{vol:>3.0f}%", style=t.faint if muted else t.muted),
            "",
            Text(" M ", style=t.on(t.error)) if muted else "",
            info,
        )

    def app_level(self, a: Application) -> tuple[float, bool]:
        """An app's Windows volume (0-100 %) and mute, with what was just set."""
        return (
            self.overlay.get("app", a.pid, "volume", a.volume * 100.0),
            self.overlay.get("app", a.pid, "muted", a.is_muted),
        )

    def route_warning(self, i: Input) -> str:
        if self.tracker is None:
            return ""
        r = self.tracker.snapshot().get(i.id)
        if not r:
            return ""
        live = next((a for a in self.apps if a.pid == r.pid), None)
        if live is None:
            self.mismatch_since.pop(i.id, None)
            return "(app not running)"
        if r.cable and live.is_active and live.endpoint != r.cable:
            first = self.mismatch_since.setdefault(i.id, time.monotonic())
            if time.monotonic() - first > MISMATCH_GRACE_SECONDS:
                return f"! playing on {live.endpoint}: restart the app"
            return ""
        self.mismatch_since.pop(i.id, None)
        return ""

    def output_cells(self, o: Output, st: MixerState) -> tuple[object, ...]:
        t = self.tones
        status = Text(o.status or "idle", style=status_style(t, o.status))
        if o.muted:
            status = Text(" MUTED ", style=t.on(t.error))
        if o.error and o.status == "error":
            status.append(f"  {o.error}", style=t.error)
        dim = o.muted or o.status == "offline"
        name = Text(o.name, style=t.faint if dim else f"bold {t.foreground}")
        pct = Text(f"{o.master:>3.0f}%", style=t.faint if dim else t.foreground)
        link: object = ""
        g = self.context_group() if self.focused_pane() == "groups" else None
        if g is not None:
            fed = o.name in g.output_ids
            link = Text("●" if fed else "○", style=group_tint(t, g) if fed else t.faint)
        return (
            link,
            name,
            fader(t, o.master, 16, dim),
            pct,
            meter(t, max(o.peak, o.rms), 12),
            status,
        )

    def update_detail(self) -> None:
        tn = self.tones
        t = Text()
        target = self.selected()
        st = self.view
        detail = self.query_one("#mx-detail", Static)
        edge = tn.primary
        if target is None or st is None:
            t.append("Nothing selected", style=f"bold {tn.foreground}")
            t.append(
                "\nTab switches between groups and outputs · ? lists every key", style=tn.muted
            )
        elif isinstance(target, Output):
            t.append("OUTPUT  ", style=f"bold {tn.muted}")
            t.append(target.name, style=f"bold {tn.foreground}")
            if target.is_auto:
                t.append(
                    f"   on {target.device}" if target.device else "   no headphones or speakers",
                    style=tn.foreground if target.device else tn.error,
                )
                t.append("   D: choose", style=tn.faint)
            t.append(f"\nmaster {target.master:.0f}%", style=tn.foreground)
            t.append("   muted" if target.muted else "", style=tn.error)
            t.append(f"\n{latency_line(target)}", style=tn.muted)
            t.append("   L: change", style=tn.faint)
            if target.windows_volume_active:
                t.append("   = Windows volume", style=tn.muted)
            elif target.windows_volume and target.status == "offline":
                t.append("   Windows volume when connected", style=tn.muted)
            else:
                t.append("   own volume (W: follow Windows)", style=tn.muted)
            t.append(f"   {target.status or 'idle'}", style=status_style(tn, target.status))
            names = [g.name for g in (st.group(gid) for gid in target.group_ids) if g]
            t.append(
                f"\nfed by {', '.join(names) or 'no group yet (press c)'}",
                style=tn.muted,
            )
            if target.error:
                t.append(f"\n{target.error}", style=tn.error)
                edge = tn.error
        elif target.kind == "group":
            g = target.group
            edge = g.color if g.color.startswith("#") else tn.primary
            t.append("GROUP  ", style=f"bold {tn.muted}")
            t.append(g.name, style=f"bold {tn.foreground}")
            t.append(f"   id {g.id}", style=tn.faint)
            t.append(f"\nvolume {g.volume:.0f}%", style=tn.foreground)
            t.append("   muted" if g.muted else "", style=tn.error)
            t.append(f"   cable {g.cable or 'none (loopback capture)'}", style=tn.muted)
            if g.knob_index is not None:
                t.append(f"   knob {g.knob_index}", style=tn.muted)
            sends = "   ".join(f"{o} {g.send_gain(o):.0f}%" for o in g.output_ids)
            t.append(f"\nsends {sends or 'none yet: press c'}", style=tn.muted)
        elif target.kind == "input":
            i = target.input
            assert i is not None
            t.append("INPUT  ", style=f"bold {tn.muted}")
            t.append(i.name, style=f"bold {tn.foreground}")
            pid = f" (pid {i.pid})" if i.follows_app and i.pid else ""
            t.append(f"   id {i.id} · {i.type}: {i.source}{pid}   ", style=tn.faint)
            t.append(i.status, style=status_style(tn, i.status))
            t.append(
                f"\ndenoise {'on' if i.denoise else 'off'} (N)   EQ {i.eq_preset or 'off'} (E)   "
                f"3D {'on' if i.spatial else 'off'} (H)",
                style=tn.muted,
            )
            if i.spatial:
                t.append(f"   az {i.azimuth:+.0f}° el {i.elevation:+.0f}° (Y)", style=tn.muted)
            if i.error:
                t.append(f"\n{i.error}", style=f"bold {tn.error}")
                edge = tn.error
            elif idle := self.idle_reason(i):
                t.append(f"\nnot captured: {idle}", style=f"bold {tn.warning}")
        else:
            a = target.app
            assert a is not None
            t.append("APP  ", style=f"bold {tn.muted}")
            t.append(a.name, style=f"bold {tn.foreground}")
            t.append(f"   pid {a.pid}", style=tn.faint)
            routed = self.configured.get(a.pid, "(default)")
            t.append(
                f"\nplaying on {a.endpoint or '?'}   routed to {routed}",
                style=tn.muted,
            )
            if a.window_title:
                t.append(f"\n{a.window_title}", style=tn.faint)
        if self._detail_edge != edge:  # setting a style repaints, even to the same value
            self._detail_edge = edge
            detail.styles.border_left = ("tall", edge)
        detail.update(t)

    @on(DataTable.RowHighlighted)
    def _highlight(self) -> None:
        # The link markers (●) follow the selection in the other table.
        self.render_tables()

    def on_descendant_focus(self) -> None:
        self.render_tables()

    def context_group(self) -> Group | None:
        """The group of the highlighted groups-table row (group, input or app)."""
        key = self._selected_key(self.query_one("#mx-groups", DataTable))
        r = next((r for r in self.rows if r.key == key), None)
        return r.group if r else None

    # -- selection helpers ---------------------------------------------------------
    def focused_pane(self) -> str:
        return "outputs" if self.query_one("#mx-outputs", DataTable).has_focus else "groups"

    def selected(self) -> Row | Output | None:
        st = self.view
        if st is None:
            return None
        if self.focused_pane() == "outputs":
            key = self._selected_key(self.query_one("#mx-outputs", DataTable))
            return st.output(key[2:]) if key else None
        key = self._selected_key(self.query_one("#mx-groups", DataTable))
        return next((r for r in self.rows if r.key == key), None)

    def selected_output(self) -> Output | None:
        st = self.view
        key = self._selected_key(self.query_one("#mx-outputs", DataTable))
        return st.output(key[2:]) if (st and key) else None

    def selected_row(
        self, kinds: tuple[str, ...] = ("group",), msg: str = "Select a group row first"
    ) -> Row | None:
        if self.focused_pane() != "groups":
            self.app.notify(msg, severity="warning")
            return None
        r = self.selected()
        if not isinstance(r, Row) or r.kind not in kinds:
            self.app.notify(msg, severity="warning")
            return None
        return r

    def action_cursor(self, delta: int) -> None:
        table = self.query_one(
            "#mx-outputs" if self.focused_pane() == "outputs" else "#mx-groups", DataTable
        )
        if table.row_count:
            table.move_cursor(row=max(0, min(table.row_count - 1, table.cursor_row + delta)))

    # -- actions: levels -------------------------------------------------------------
    def _set_group_volume(self, g: Group, vol: float) -> None:
        vol = clamp_vol(round(vol))
        self.overlay.put("group", g.id, "volume", vol)
        self.writes.submit(("gvol", g.id), lambda: self.anni.client.update_group(g.id, volume=vol))
        self.render_tables()

    def _set_master(self, o: Output, vol: float) -> None:
        vol = clamp_vol(round(vol), master_top(o))
        self.overlay.put("output", o.name, "master", vol)
        self.writes.submit(
            ("master", o.name), lambda: self.anni.client.set_master(o.name, volume=vol)
        )
        self.render_tables()

    def _set_input_volume(self, i: Input, vol: float) -> None:
        vol = clamp_vol(round(vol))
        self.overlay.put("input", i.id, "volume", vol)
        self.writes.submit(
            ("ivol", i.id), lambda: self.anni.client.set_input_level(i.id, volume=vol)
        )
        self.render_tables()

    def _set_app_volume(self, a: Application, vol: float) -> None:
        vol = clamp_vol(round(vol), 100.0)
        self.overlay.put("app", a.pid, "volume", vol, APP_HOLD_SECONDS)
        self.writes.submit(
            ("avol", a.pid), lambda: self.anni.client.set_app_level(a.pid, volume=vol)
        )
        self.render_tables()

    def level_of(self, t: object) -> tuple[float, float] | None:
        """The selected thing's volume and its top (%), if it has a fader."""
        if isinstance(t, Output):
            return t.master, master_top(t)
        if isinstance(t, Row):
            if t.kind == "group":
                return t.group.volume, 200.0
            if t.kind == "input" and t.input is not None:
                return t.input.volume, 200.0
            if t.kind == "app" and t.app is not None:
                return self.app_level(t.app)[0], 100.0
        return None

    def set_level(self, t: object, vol: float) -> None:
        if isinstance(t, Output):
            self._set_master(t, vol)
        elif isinstance(t, Row):
            if t.kind == "group":
                self._set_group_volume(t.group, vol)
            elif t.kind == "input" and t.input is not None:
                self._set_input_volume(t.input, vol)
            elif t.kind == "app" and t.app is not None:
                self._set_app_volume(t.app, vol)

    def action_nudge(self, delta: int) -> None:
        t = self.selected()
        lvl = self.level_of(t)
        if lvl is not None:
            self.set_level(t, lvl[0] + delta)

    @work(exclusive=True, group="mx-dialog")
    async def action_set_volume(self) -> None:
        t = self.selected()
        lvl = self.level_of(t)
        if lvl is None:
            return
        cur, top = lvl
        val = await self.app.push_screen_wait(PromptScreen(f"Volume 0–{top:.0f} %", f"{cur:.0f}"))
        if val is None or not val.strip():
            return
        try:
            v = float(val)
        except ValueError:
            self.app.notify(f"Not a number: {val}", severity="error")
            return
        self.set_level(t, v)

    def action_mute(self) -> None:
        t = self.selected()
        if isinstance(t, Output):
            new = not t.muted
            self.overlay.put("output", t.name, "muted", new)
            self.writes.submit(
                ("omute", t.name), lambda: self.anni.client.set_master(t.name, muted=new)
            )
        elif isinstance(t, Row) and t.kind == "group":
            g = t.group
            new = not g.muted
            self.overlay.put("group", g.id, "muted", new)
            self.writes.submit(
                ("gmute", g.id), lambda: self.anni.client.update_group(g.id, muted=new)
            )
        elif isinstance(t, Row) and t.kind == "input" and t.input is not None:
            i = t.input
            new = not i.muted
            self.overlay.put("input", i.id, "muted", new)
            self.writes.submit(
                ("imute", i.id), lambda: self.anni.client.set_input_level(i.id, muted=new)
            )
        elif isinstance(t, Row) and t.kind == "app" and t.app is not None:
            a = t.app
            new = not self.app_level(a)[1]
            self.overlay.put("app", a.pid, "muted", new, APP_HOLD_SECONDS)
            self.writes.submit(
                ("amute", a.pid), lambda: self.anni.client.set_app_level(a.pid, muted=new)
            )
        self.render_tables()

    @work(exclusive=True, group="mx-dialog")
    async def action_send_level(self) -> None:
        r = self.selected_row()
        if not r:
            return
        g = r.group
        if not g.output_ids:
            self.app.notify(
                "Group is not connected to any output (c connects).", severity="warning"
            )
            return
        out = await self.app.push_screen_wait(
            PickScreen(
                "Send level to which output?",
                [(f"{o}  (send {g.send_gain(o):.0f}%)", o) for o in g.output_ids],
            )
        )
        if out is None:
            return
        val = await self.app.push_screen_wait(
            PromptScreen(f"Send level 0–200 % → {out}", f"{g.send_gain(out):.0f}")
        )
        if not val:
            return
        try:
            gain = clamp_vol(float(val))
        except ValueError:
            self.app.notify(f"Not a number: {val}", severity="error")
            return
        await self.call_api(self.anni.client.update_group(g.id, outputGains={out: gain}))

    # -- actions: structure ------------------------------------------------------------
    def action_expand(self) -> None:
        r = self.selected()
        if isinstance(r, Row):
            gid = r.group.id
            self.expanded.symmetric_difference_update({gid})
            self.render_tables()
            if r.kind != "group":  # collapsed under the cursor: go to the group row
                keys = self._group_keys
                if f"g:{gid}" in keys:
                    self.query_one("#mx-groups", DataTable).move_cursor(row=keys.index(f"g:{gid}"))

    @on(DataTable.RowSelected, "#mx-groups")
    def _enter(self) -> None:
        self.action_expand()

    async def call_api(self, coro: Awaitable[object], ok: str | None = None) -> bool:
        try:
            await coro
        except MixerError as e:
            self.anni.report_error(e)
            return False
        if ok:
            self.app.notify(ok)
        return True

    @work(exclusive=True, group="mx-dialog")
    async def action_add_group(self) -> None:
        name = await self.app.push_screen_wait(PromptScreen("New group (virtual cable) name"))
        if name:
            await self.call_api(self.anni.client.add_group(name), f"Created group {name}")

    @work(exclusive=True, group="mx-dialog")
    async def action_rename(self) -> None:
        r = self.selected_row()
        if r:
            name = await self.app.push_screen_wait(PromptScreen("Rename group", r.group.name))
            if name:
                await self.call_api(self.anni.client.update_group(r.group.id, name=name))

    @work(exclusive=True, group="mx-dialog")
    async def action_add_output(self) -> None:
        if not self.endpoints:
            self.refresh_endpoints()
        st = self.view
        taken = {o.name for o in st.outputs} if st else set()
        renders = [e for e in self.endpoints if e.is_render and e.name not in taken]
        choices = [(e.name + ("  (default)" if e.is_default else ""), e.name) for e in renders]
        if AUTO_OUTPUT not in taken:
            choices.insert(0, (f"{AUTO_OUTPUT}  (the newest headphones or speakers)", AUTO_OUTPUT))
        name = await self.app.push_screen_wait(PickScreen("Add output", choices))
        if name:
            await self.call_api(self.anni.client.add_output(name), f"Added output {name}")

    @work(exclusive=True, group="mx-dialog")
    async def action_connect(self) -> None:
        """Connect or disconnect a group and an output, picked from a list.

        From the groups pane it lists the outputs for the selected group, from
        the outputs pane the groups for the selected output; ● marks the pairs
        that are connected, and picking one toggles it.
        """
        st = self.view
        if st is None:
            return
        if not st.outputs:
            self.app.notify("Add an output first (o).", severity="warning")
            return
        if self.focused_pane() == "outputs":
            o = self.selected_output()
            if o is None:
                return
            picked_group = await self.app.push_screen_wait(
                PickScreen[Group](
                    f"Connect a group to {o.name}",
                    [(f"{'●' if o.name in g.output_ids else '○'}  {g.name}", g) for g in st.groups],
                )
            )
            if picked_group is None:
                return
            await self.toggle_connection(picked_group, o)
            return
        g = self.context_group()
        if g is None:
            self.app.notify("Select a group first", severity="warning")
            return
        picked_output = await self.app.push_screen_wait(
            PickScreen[Output](
                f"Connect {g.name} to",
                [
                    (
                        f"{'●' if o.name in g.output_ids else '○'}  {o.name}"
                        + ("  (offline)" if o.status == "offline" else ""),
                        o,
                    )
                    for o in st.outputs
                ],
            )
        )
        if picked_output is not None:
            await self.toggle_connection(g, picked_output)

    async def toggle_connection(self, g: Group, o: Output) -> None:
        st = self.view
        if st is None:
            return
        g = st.group(g.id) or g  # the list may be a few seconds old
        outs = list(g.output_ids)
        connected = o.name in outs
        if not connected:
            sources = {inp.source for i in g.input_ids if (inp := st.input(i))}
            if o.name in sources and not await self.app.push_screen_wait(
                ConfirmScreen(
                    f"Feedback loop: {g.name} captures '{o.name}'. Connect anyway?", "Connect"
                )
            ):
                return
            outs.append(o.name)
        else:
            outs.remove(o.name)
        await self.call_api(
            self.anni.client.update_group(g.id, outputIds=outs),
            f"Disconnected {g.name} from {o.name}"
            if connected
            else f"Connected {g.name} → {o.name}",
        )

    @work(exclusive=True, group="mx-dialog")
    async def action_add_source(self) -> None:
        r = self.selected_row(("group", "input", "app"), "Select a group first")
        if not r:
            return
        if not self.endpoints:
            self.refresh_endpoints()
        g = r.group
        src = await self.app.push_screen_wait(
            PickScreen(
                f"Add device source to {g.name}",
                [(f"{n}  [{k}]", n) for n, k in routing.device_sources(self.endpoints)],
            )
        )
        if src is None:
            return
        if src in g.output_ids and not await self.app.push_screen_wait(
            ConfirmScreen(f"Feedback loop: {g.name} already outputs to '{src}'. Add anyway?", "Add")
        ):
            return
        name = await self.app.push_screen_wait(PromptScreen("Source name", src))
        if name is None:
            return
        await self.add_input_to_group(g, name or src, "device", src)

    async def add_input_to_group(self, g: Group, name: str, type_: str, source: str) -> int | None:
        try:
            inp = await self.anni.client.add_input(name, source, type_)
            iid = int(inp["id"])
            current = self.state.group(g.id) if self.state else g
            ids = list((current or g).input_ids)
            if iid not in ids:
                await self.anni.client.update_group(g.id, inputIds=[*ids, iid])
        except MixerError as e:
            self.anni.report_error(e, f"Adding {name}")
            return None
        if inp.get("status") == "error" or inp.get("error"):
            self.app.notify(
                f"{name}: {inp.get('error') or 'failed to start'}", severity="error", timeout=8
            )
        else:
            self.app.notify(f"Added {name} to {g.name}")
        return iid

    @work(exclusive=True, group="mx-dialog")
    async def action_add_app(self) -> None:
        r = self.selected_row(("group", "input", "app"), "Select a group first")
        if not r:
            return
        apps = [a for a in self.apps if not a.is_input]
        manual = "\0manual"
        opts: list[tuple[str, Application | str]] = [(self.app_label(a), a) for a in apps]
        opts.append(("<app not listed: enter its exe name or PID>", manual))
        choice = await self.app.push_screen_wait(
            PickScreen(f"Add application to {r.group.name}", opts)
        )
        if choice is None:
            return
        if isinstance(choice, str):
            val = await self.app.push_screen_wait(
                PromptScreen(
                    "Application",
                    hint="exe name (spotify.exe, need not be running) or PID",
                )
            )
            if not val:
                return
            val = val.strip()
            if val.isdigit():
                choice = Application(pid=int(val), name=f"pid {val}")
            elif routing.app_source(val, 0) == val:
                choice = Application(pid=0, name=val)
            else:
                self.app.notify(f"Not an exe name or PID: {val}", severity="error")
                return
        await self.assign_app(r.group, choice)

    @staticmethod
    def app_label(a: Application) -> str:
        title = a.window_title.strip()
        if title and title.lower() != a.name.lower():
            return f'{a.name} – "{title[:48]}" ({a.endpoint})'
        return f"{a.name} ({a.endpoint})"

    async def assign_app(self, g: Group, a: Application, quiet: bool = False) -> bool:
        """Route an app into a group: via its cable if it has one, else loopback."""
        tracker = self.tracker
        assert tracker is not None
        tracker.forget_pid(a.pid)
        self.handled.add(a.pid)
        st = self.state

        def existing(type_: str, source: str) -> int | None:
            cur = st.group(g.id) if st else g
            for iid in (cur or g).input_ids:
                i = st.input(iid) if st else None
                if i and i.type == type_ and i.source.lower() == source.lower():
                    return iid
            return None

        if g.cable and not a.pid:
            self.app.notify(
                f"{a.name} must be running to be routed to {g.cable}", severity="warning"
            )
            return False
        if g.cable and not self.routing_enabled:
            self.app.notify(
                "Per-app routing changes Windows settings, "
                "so it is only available on the live mixer.",
                severity="warning",
            )
            return False
        if g.cable:
            try:
                await asyncio.to_thread(routing.route_app, a.pid, g.cable)
            except routing.RoutingError as e:
                self.app.notify(
                    f"Could not route {a.name} → {g.cable}: {e}", severity="error", timeout=8
                )
                return False
            self.configured[a.pid] = g.cable
            iid = existing("device", g.cable) or await self.add_input_to_group(
                g, a.name, "device", g.cable
            )
            if iid is None:
                return False
            tracker.set(iid, routing.TrackedRoute(a.pid, g.cable, g.id))
            if not quiet:
                self.app.notify(
                    f"Routed {a.name} → {g.cable} (restart the app if it doesn't switch)"
                )
        else:
            # Follow the app by exe name, so the input survives app restarts.
            source = routing.app_source(a.name, a.pid)
            if existing("application", source) or existing("application", str(a.pid)):
                self.app.notify(f"{a.name} is already captured by {g.name}")
                return True
            # Already followed in another group (in one-cable mode the engine
            # put it in the default group): move it rather than capture it twice.
            if await self.move_followed_app(source, g):
                if not quiet:
                    self.app.notify(f"Moved {a.name} to {g.name}")
                return True
            iid = await self.add_input_to_group(g, a.name, "application", source)
            if iid is None:
                return False
            tracker.set(iid, routing.TrackedRoute(a.pid, "", g.id))
            if not quiet:
                self.app.notify(
                    f"Capturing {a.name} by loopback (it is also still heard on its own device)",
                    severity="warning",
                )
        if self.state and self.routing_enabled:
            tracker.save(self.state)
        return True

    async def move_followed_app(self, source: str, g: Group) -> bool:
        """Move the input that follows exe `source` into `g`, out of every other group."""
        st = self.state
        if st is None or source.isdigit():
            return False
        inp = next(
            (i for i in st.inputs if i.follows_app and i.source.lower() == source.lower()), None
        )
        if inp is None:
            return False
        try:
            for other in st.groups:
                if other.id != g.id and inp.id in other.input_ids:
                    ids = [i for i in other.input_ids if i != inp.id]
                    await self.anni.client.update_group(other.id, inputIds=ids)
            current = st.group(g.id) or g
            if inp.id not in current.input_ids:
                await self.anni.client.update_group(g.id, inputIds=[*current.input_ids, inp.id])
        except MixerError as e:
            self.anni.report_error(e, f"Moving {inp.name}")
            return False
        return True

    @property
    def system_changes_allowed(self) -> bool:
        """Windows-wide settings (the default output) only change for the live mixer."""
        return self.anni.target.label == "live"

    @work(exclusive=True, group="mx-dialog")
    async def action_single_cable(self) -> None:
        st = self.state
        if st is None:
            return
        try:
            cs = await self.anni.client.single_cable()
        except MixerError as e:
            self.anni.report_error(e)
            return
        outputs = {o.name for o in st.outputs}
        mic_cable = st.mic_path.output if st.mic_path.enabled else ""
        off = "\0off"
        opts: list[tuple[str, str]] = []
        # Cables first; a cable the mixer plays into can still become the one
        # cable (its output is removed after asking), except the mic path's.
        # 0.13.2: those were left out, so with every cable an output the list
        # offered no cable at all.
        renders = [e for e in self.endpoints if e.is_render and e.name != mic_cable]
        renders.sort(key=lambda e: not routing.is_cable(self.endpoints, e.name))
        for ep in renders:
            notes = []
            if routing.is_cable(self.endpoints, ep.name):
                notes.append("cable")
            if ep.is_default:
                notes.append("Windows default")
            if ep.name in outputs:
                if not routing.is_cable(self.endpoints, ep.name):
                    continue  # a real device the mixer plays on
                notes.append("a mixer output now: removed if you pick it")
            opts.append((ep.name + (f"   ({', '.join(notes)})" if notes else ""), ep.name))
        if not opts:
            self.app.notify(
                "No playback device left for one-cable mode: every cable is in use "
                "(the mic path uses its own).",
                severity="warning",
            )
            return
        if cs.cable.enabled:
            opts.insert(0, (f"Turn one-cable mode off (now: {cs.cable.device})", off))
        device = await self.app.push_screen_wait(
            PickScreen("One-cable mode: the output every app plays into", opts)
        )
        if device is None:
            return
        if device == off:
            await self.single_cable_off(cs)
            return
        if not st.groups:
            self.app.notify("Create a group first (g): new apps join a default group")
            return
        if device in outputs:
            feeding = [g.name for g in st.groups if device in g.output_ids]
            if not await self.app.push_screen_wait(
                ConfirmScreen(
                    f"{device} is a mixer output"
                    + (f" ({', '.join(feeding)} play into it)" if feeding else "")
                    + ". Apps play into the one cable and the mixer listens to it, so it "
                    "can't be an output too. Remove the output?",
                    yes="Remove the output",
                )
            ):
                return
            try:
                await self.anni.client.delete_output(device)
            except MixerError as e:
                self.anni.report_error(e, f"Removing {device}")
                return
        group = await self.app.push_screen_wait(
            PickScreen("Group for apps no app rule names", [(g.name, g.name) for g in st.groups])
        )
        if group is None:
            return
        try:
            cs = await self.anni.client.set_single_cable(device=device, defaultGroup=group)
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.cable_status = cs
        self.app.notify(
            f"One-cable mode on: apps on {device} join their rule's group, else {group}"
        )
        if cs.is_default:
            return
        if not self.system_changes_allowed:
            self.app.notify(
                f"{device} is not the Windows default output "
                "(not changed: this is not the live mixer)",
                severity="warning",
            )
            return
        ok = await self.app.push_screen_wait(
            ConfirmScreen(
                f"Make {device} the Windows default output?\n\n"
                "Apps then play into the cable, which nobody hears, and the mixer puts "
                "each one in a group. Apps the rules ignore stay silent. "
                f"{cs.current_default or 'The current default'} is remembered, so turning "
                "the mode off can switch back.",
                yes="Make it the default",
            )
        )
        if not ok:
            self.app.notify("Windows default output left alone: apps reach the cable once it is")
            return
        try:
            previous = await self.anni.client.set_default_output(device)
            self.cable_status = await self.anni.client.set_single_cable(restoreDefault=previous)
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.app.notify(f"{device} is now the Windows default output")

    @work(exclusive=True, group="mx-dialog")
    async def action_auto_device(self) -> None:
        o = self.selected()
        if not isinstance(o, Output) or not o.is_auto:
            self.app.notify(f"Select the {AUTO_OUTPUT} first (add it with o).", severity="warning")
            return
        eps = await self.anni.client.endpoints()
        devices = [e.name for e in eps if e.can_follow]
        if not devices:
            self.app.notify("No headphones or speakers connected.", severity="warning")
            return
        name = await self.app.push_screen_wait(
            PickScreen(
                f"{AUTO_OUTPUT}: play on",
                [(d + ("  (now)" if d == o.device else ""), d) for d in devices],
            )
        )
        if name:
            await self.call_api(
                self.anni.client.set_auto_output_device(name), f"{AUTO_OUTPUT}: {name}"
            )

    @work(exclusive=True, group="mx-dialog")
    async def action_latency(self) -> None:
        o = self.selected()
        if not isinstance(o, Output):
            self.app.notify("Select an output (Tab) first.", severity="warning")
            return
        val = await self.app.push_screen_wait(
            PromptScreen(
                "Latency in ms (0 = automatic)",
                str(o.latency_ms),
                hint=(
                    "automatic: the lowest that works, from two device periods up to "
                    f"{AUTO_MAX_LATENCY_MS} ms after glitches · 10–200 sets it · "
                    "200 is the most robust (Windows' own buffer)"
                ),
            )
        )
        if val is None or not val.strip():
            return
        try:
            ms = int(val)
        except ValueError:
            self.app.notify(f"Not a whole number: {val}", severity="error")
            return
        if ms != 0 and not 10 <= ms <= 200:
            self.app.notify("Use 0 (automatic) or 10–200 ms.", severity="error")
            return
        try:
            await self.anni.client.set_master(o.name, latency_ms=ms)
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.app.notify(f"{o.name}: latency {f'{ms} ms' if ms else 'automatic'}")

    @work(exclusive=True, group="mx-dialog")
    async def action_sound_test(self) -> None:
        o = self.selected()
        if not isinstance(o, Output):
            self.app.notify("Select an output (Tab) first.", severity="warning")
            return
        if o.muted or o.status in ("offline", "error"):
            self.app.notify(f"{o.name} is {'muted' if o.muted else o.status}.", severity="warning")
            return
        mics = [e for e in self.endpoints if not e.is_render]
        # Real mics first, the Windows default on top; cables cannot hear anything.
        mics.sort(key=lambda e: (looks_like_cable(e.name), not e.is_default, e.name.lower()))
        if not mics:
            self.app.notify("No recording device to listen with.", severity="error")
            return
        mic = await self.app.push_screen_wait(
            PickScreen(
                "Listen with which mic?",
                [(f"{e.name}{'  (default)' if e.is_default else ''}", e.name) for e in mics],
            )
        )
        if mic is None:
            return
        ok = await self.app.push_screen_wait(
            ConfirmScreen(
                f"Sound test on {o.name}\n\n"
                f"Plays three short chirps at 30 % (the Windows volume of {o.name} applies) "
                f"and times them with {mic}. Headphones: hold an ear cup to the mic. "
                "Measures what Windows cannot see: Bluetooth, the speaker, the mic.",
                yes="Play the test",
            )
        )
        if not ok:
            return
        self.app.notify(f"Sound test on {o.name}: listening…", timeout=4)
        try:
            r = await self.anni.client.sound_test(o.name, mic)
        except MixerError as e:
            self.anni.report_error(e)
            return
        if not r.ok:
            self.app.notify(f"Sound test on {o.name}: {r.error}", severity="warning", timeout=10)
            return
        self.app.notify(
            f"{o.name}: {r.after_windows_ms:.0f} ms after Windows (Bluetooth, speaker, mic), "
            f"~{r.total_ms:.0f} ms in all · {r.heard}/{r.repeats} heard, "
            f"repeats within {r.spread_ms:.1f} ms",
            timeout=15,
        )

    @work(exclusive=True, group="mx-dialog")
    async def action_mic_path(self) -> None:
        st = self.state
        if st is None:
            return
        try:
            ms = await self.anni.client.mic_path()
        except MixerError as e:
            self.anni.report_error(e)
            return
        off = "\0off"
        single = st.single_cable.device if st.single_cable.enabled else ""
        outputs = {o.name for o in st.outputs}
        renders = [e for e in self.endpoints if e.is_render and e.name != single]
        # Virtual cables first: that is what a mic path goes through.
        renders.sort(key=lambda e: not looks_like_cable(e.name))
        opts: list[tuple[str, str]] = [
            (
                e.name
                + ("   (mixer output)" if e.name in outputs else "")
                + ("   (Windows default output)" if e.is_default else ""),
                e.name,
            )
            for e in renders
        ]
        if ms.path.enabled:
            opts.insert(0, (f"Turn the mic path off (now: {ms.path.output})", off))
        cable = await self.app.push_screen_wait(
            PickScreen("Mic path: the cable your processed mic plays into", opts)
        )
        if cable is None:
            return
        if cable == off:
            await self.mic_path_off(ms)
            return

        captures = [e.name for e in self.endpoints if not e.is_render]
        capture = cable_capture_side(cable, captures)
        if capture is None:
            capture = await self.app.push_screen_wait(
                PickScreen(
                    f"Which recording device is the other end of {cable}?",
                    [(n, n) for n in captures],
                )
            )
            if capture is None:
                return

        new = "\0new"
        groups = sorted(st.groups, key=lambda g: g.name.lower() != "mic")
        gopts = [(g.name, g.name) for g in groups]
        if not any(g.name.lower() == "mic" for g in st.groups):
            gopts.insert(0, ("New group 'Mic'", new))
        group_name = await self.app.push_screen_wait(
            PickScreen("Group that carries your mic", gopts)
        )
        if group_name is None:
            return
        try:
            if group_name == new:
                group_name = "Mic"
                await self.anni.client.add_group("Mic")
                st = await self.anni.client.state()
        except MixerError as e:
            self.anni.report_error(e)
            return
        g = next((x for x in st.groups if x.name == group_name), None)
        if g is None:
            return
        if not g.input_ids:
            mics = [n for n in captures if n != capture and not looks_like_cable(n)]
            skip = "\0skip"
            mic = await self.app.push_screen_wait(
                PickScreen(
                    f"Microphone for {g.name} (noise removal and voice EQ on)",
                    [(n, n) for n in mics] + [("Skip: add it later with i", skip)],
                )
            )
            if mic is None:
                return
            if mic != skip:
                iid = await self.add_input_to_group(g, mic, "device", mic)
                if iid is None:
                    return
                try:
                    await self.anni.client.update_input(iid, denoise=True, eqPreset="voice")
                except MixerError as e:
                    self.anni.report_error(e)
        try:
            ms = await self.anni.client.set_mic_path(group=g.name, output=cable, capture=capture)
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.mic_status = ms
        self.app.notify(f"Mic path on: in Discord, Teams or OBS pick '{capture}' as the mic")
        if ms.problems:
            self.app.notify(ms.problems[0], severity="warning")
        if ms.also_to:
            self.app.notify(
                f"{g.name} also plays on {', '.join(ms.also_to)}: you may hear yourself",
                severity="warning",
            )
        if ms.is_default or not self.system_changes_allowed:
            return
        ok = await self.app.push_screen_wait(
            ConfirmScreen(
                f"Make {capture} the Windows default recording device?\n\n"
                "Apps set to the default microphone then get your processed mic. "
                f"{ms.current_default or 'The current default'} is remembered, so turning "
                "the mic path off can switch back. Apps with a mic chosen by name keep it.",
                yes="Make it the default",
                danger=False,
            )
        )
        if not ok:
            return
        try:
            previous = await self.anni.client.set_default_recording(capture)
            self.mic_status = await self.anni.client.set_mic_path(restoreDefault=previous)
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.app.notify(f"{capture} is now the Windows default recording device")

    async def mic_path_off(self, ms: MicPathStatus) -> None:
        try:
            await self.anni.client.set_mic_path(group="")
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.mic_status = None
        back = ms.restore_default
        captures = {e.name for e in self.endpoints if not e.is_render}
        if back and ms.is_default and back in captures and self.system_changes_allowed:
            ok = await self.app.push_screen_wait(
                ConfirmScreen(
                    f"Make {back} the Windows default recording device again?",
                    yes="Switch back",
                    danger=False,
                )
            )
            if ok:
                try:
                    await self.anni.client.set_default_recording(back)
                    await self.anni.client.set_mic_path(restoreDefault="")
                except MixerError as e:
                    self.anni.report_error(e)
                    return
                self.app.notify(f"{back} is the default recording device again")
        self.app.notify(f"Mic path off ({ms.path.output} stays a mixer output; d removes it)")

    async def single_cable_off(self, cs: SingleCableStatus) -> None:
        try:
            await self.anni.client.set_single_cable(device="")
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.cable_status = None
        back = cs.restore_default
        renders = {e.name for e in self.endpoints if e.is_render}
        if back and cs.is_default and back in renders and self.system_changes_allowed:
            ok = await self.app.push_screen_wait(
                ConfirmScreen(
                    f"Make {back} the Windows default output again?",
                    yes="Switch back",
                    danger=False,
                )
            )
            if ok:
                try:
                    await self.anni.client.set_default_output(back)
                    await self.anni.client.set_single_cable(restoreDefault="")
                except MixerError as e:
                    self.anni.report_error(e)
                    return
                self.app.notify(f"{back} is the Windows default output again")
        self.app.notify("One-cable mode off")

    @work(exclusive=True, group="mx-dialog")
    async def action_set_cable(self) -> None:
        r = self.selected_row()
        if not r:
            return
        renders = [e.name for e in self.endpoints if e.is_render]
        none = "\0none"
        cable = await self.app.push_screen_wait(
            PickScreen(
                f"Cable for {r.group.name}",
                [("(none: loopback capture)", none)] + [(n, n) for n in renders],
            )
        )
        if cable is None:
            return
        cable = "" if cable == none else cable
        if not await self.call_api(self.anni.client.update_group(r.group.id, cable=cable)):
            return
        if not self.routing_enabled:
            self.app.notify(
                f"Cable set to {cable or 'none'} (apps not re-routed: not the live mixer)"
            )
            return
        moved, failed = await self.reroute_group_apps(r.group, cable)
        if failed:
            self.app.notify(
                f"Cable set; re-routed {moved} app(s), {failed} failed", severity="warning"
            )
        else:
            self.app.notify(f"Cable set to {cable or 'none'}; {moved} app(s) re-routed")

    async def reroute_group_apps(self, g: Group, cable: str) -> tuple[int, int]:
        tracker = self.tracker
        st = self.state
        if tracker is None or st is None:
            return 0, 0
        tracked = tracker.snapshot()
        moved = failed = 0
        todo: dict[int, int] = {}
        for iid in g.input_ids:
            inp = st.input(iid)
            if iid in tracked:
                todo[iid] = tracked[iid].pid
            elif inp and inp.type == "application" and inp.source.isdigit():
                todo[iid] = int(inp.source)
            elif inp and inp.follows_app:
                pid = inp.pid or next(
                    (a.pid for a in self.apps if a.name.lower() == inp.source.lower()), 0
                )
                if pid:  # not running: nothing to route now
                    todo[iid] = pid
        for iid, r in tracked.items():
            if r.group_id == g.id:
                todo.setdefault(iid, r.pid)
        for iid, pid in todo.items():
            inp = st.input(iid)
            name = inp.name if inp else str(pid)
            try:
                if cable:
                    await asyncio.to_thread(routing.route_app, pid, cable)
                    await self.anni.client.update_input(iid, name=name, type="device", source=cable)
                else:
                    with contextlib.suppress(routing.RoutingError):
                        await asyncio.to_thread(routing.clear_app_route, pid)
                    await self.anni.client.update_input(
                        iid, name=name, type="application", source=routing.app_source(name, pid)
                    )
                tracker.set(iid, routing.TrackedRoute(pid, cable, g.id))
                moved += 1
            except (routing.RoutingError, MixerError):
                failed += 1
        tracker.save(self.state or st)
        return moved, failed

    @work(exclusive=True, group="mx-dialog")
    async def action_delete(self) -> None:
        st = self.state
        if st is None:
            return
        t = self.selected()
        tracker = self.tracker
        assert tracker is not None
        tracked = tracker.snapshot()

        def used_elsewhere(iid: int, gid: int) -> bool:
            return any(iid in g.input_ids for g in st.groups if g.id != gid)

        async def unroute(iid: int) -> None:
            r = tracked.get(iid)
            if r and self.routing_enabled:
                tracker.forget_pid(r.pid)
                with contextlib.suppress(routing.RoutingError):
                    await asyncio.to_thread(routing.clear_app_route, r.pid)

        if isinstance(t, Output):
            if await self.app.push_screen_wait(
                ConfirmScreen(f"Remove output '{t.name}' from the mixer?", "Remove")
            ):
                await self.call_api(self.anni.client.delete_output(t.name), f"Removed {t.name}")
            return
        if not isinstance(t, Row):
            return
        g = t.group
        if t.kind == "group":
            if not await self.app.push_screen_wait(
                ConfirmScreen(
                    f"Delete group '{g.name}' and its {len(g.input_ids)} input(s)?", "Delete"
                )
            ):
                return
            for iid in g.input_ids:
                await unroute(iid)
                if not used_elsewhere(iid, g.id):
                    await self.call_api(self.anni.client.delete_input(iid))
            await self.call_api(self.anni.client.delete_group(g.id), f"Deleted {g.name}")
            self.expanded.discard(g.id)
        elif t.kind == "app" and t.app is not None:
            a = t.app
            if not self.routing_enabled:
                self.app.notify(
                    "Unrouting apps is only available on the live mixer.", severity="warning"
                )
                return
            if await self.app.push_screen_wait(
                ConfirmScreen(
                    f"Unroute {a.name} from {g.name} (back to the Windows default device)?",
                    "Unroute",
                    danger=False,
                )
            ):
                tracker.forget_pid(a.pid)
                try:
                    await asyncio.to_thread(routing.clear_app_route, a.pid)
                    self.configured.pop(a.pid, None)
                    self.app.notify(f"{a.name} unrouted (restart it if audio doesn't move)")
                except routing.RoutingError as e:
                    self.anni.report_error(e, f"Unrouting {a.name}")
        elif t.input is not None:
            i = t.input
            if not await self.app.push_screen_wait(
                ConfirmScreen(f"Remove input '{i.name}' from {g.name}?", "Remove")
            ):
                return
            await unroute(i.id)
            await self.call_api(
                self.anni.client.update_group(g.id, inputIds=[x for x in g.input_ids if x != i.id])
            )
            if not used_elsewhere(i.id, g.id):
                await self.call_api(self.anni.client.delete_input(i.id))
        if self.state and self.routing_enabled:
            tracker.save(self.state)

    # -- actions: input DSP ------------------------------------------------------------
    def _input_row(self) -> Input | None:
        r = self.selected_row(("input",), "Expand a group (Enter) and select an input row first")
        return r.input if r else None

    def _patch_input(self, i: Input, **fields: Any) -> None:
        for k, v in fields.items():
            attr = {"eqPreset": "eq_preset"}.get(k, k)
            self.overlay.put("input", i.id, attr, v)
        self.writes.submit(
            ("input", i.id, tuple(fields)), lambda: self.anni.client.update_input(i.id, **fields)
        )
        self.render_tables()

    @work(exclusive=True, group="mx-dialog")
    async def action_windows_volume(self) -> None:
        o = self.selected()
        if not isinstance(o, Output):
            self.app.notify("Select an output (Tab) first.", severity="warning")
            return
        follow = not o.windows_volume
        try:
            r = await self.anni.client.set_master(o.name, windows_volume=follow)
        except Exception as e:
            self.app.notify(f"{o.name}: {e}", severity="error")
            return
        if not follow:
            self.app.notify(f"{o.name}: own volume; Windows keeps its level")
        elif r.get("windowsVolumeActive", False):
            self.app.notify(f"{o.name}: the slider is now its Windows volume")
        else:
            self.app.notify(
                f"{o.name} follows its Windows volume once connected "
                "(not on a mixer started with --no-windows-volume)"
            )

    def action_toggle_denoise(self) -> None:
        if i := self._input_row():
            self._patch_input(i, denoise=not i.denoise)

    def action_toggle_eq(self) -> None:
        if i := self._input_row():
            self._patch_input(i, eqPreset="" if i.eq_preset else "voice")

    def action_toggle_spatial(self) -> None:
        if i := self._input_row():
            self._patch_input(i, spatial=not i.spatial)

    @work(exclusive=True, group="mx-dialog")
    async def action_aim(self) -> None:
        i = self._input_row()
        if not i:
            return
        if not i.spatial:
            self.app.notify("Enable 3D with H first.", severity="warning")
            return
        val = await self.app.push_screen_wait(
            PromptScreen(
                "Direction: azimuth [elevation]",
                f"{i.azimuth:.0f} {i.elevation:.0f}",
                hint="azimuth −180..180 (0 front, +90 left, −90 right) · elevation −90..90",
            )
        )
        if not val:
            return
        try:
            parts = [float(p) for p in val.replace(",", " ").split()]
        except ValueError:
            self.app.notify(f"Not a number: {val}", severity="error")
            return
        az = parts[0]
        el = parts[1] if len(parts) > 1 else None
        self.overlay.put("input", i.id, "azimuth", az)
        if el is not None:
            self.overlay.put("input", i.id, "elevation", el)
        await self.call_api(self.anni.client.set_direction(i.id, az, el))

    # -- actions: scenes, presets, apps ------------------------------------------------
    @work(exclusive=True, group="mx-dialog")
    async def action_scenes(self) -> None:
        try:
            scenes = await self.anni.client.scenes()
        except MixerError as e:
            self.anni.report_error(e)
            return
        save = "\0save"
        pick = await self.app.push_screen_wait(
            PickScreen(
                "Scenes",
                [(f"Apply: {s}", s) for s in scenes]
                + [("<save current levels as a new scene>", save)],
            )
        )
        if pick is None:
            return
        if pick == save:
            name = await self.app.push_screen_wait(PromptScreen("New scene name"))
            if name:
                await self.call_api(self.anni.client.save_scene(name), f"Saved scene {name}")
        else:
            await self.call_api(self.anni.client.apply_scene(pick), f"Applied scene {pick}")

    @work(exclusive=True, group="mx-dialog")
    async def action_save_preset(self) -> None:
        path = await self.app.push_screen_wait(
            PromptScreen(
                "Save preset", hint="path to a .json file; empty saves to the autosave file"
            )
        )
        if path is not None:
            try:
                res = await self.anni.client.save_preset(path)
                self.app.notify(f"Saved to {(res or {}).get('path', path or 'autosave')}")
            except MixerError as e:
                self.anni.report_error(e)

    @work(exclusive=True, group="mx-dialog")
    async def action_new_apps(self) -> None:
        if not self.pending_new:
            self.app.notify(
                "No new apps waiting."
                if routing.router_available()
                else "App auto-assignment needs winappaudiorouter."
            )
            return
        a = await self.app.push_screen_wait(
            PickScreen("New applications", [(self.app_label(x), x) for x in self.pending_new])
        )
        if a is None:
            return
        st = self.state
        groups = list(st.groups) if st else []
        if not groups:
            self.app.notify("Create a group first (g).", severity="warning")
            return
        ignore, later = "\0ignore", "\0later"
        rule = self.rules.group_for(a.name)
        choice = await self.app.push_screen_wait(
            PickScreen[Group | str](
                f"Assign {a.name} to",
                [
                    (
                        g.name
                        + (f"  (cable {routing.short_cable(g.cable)})" if g.cable else "")
                        + ("  (its app rule)" if rule == g.name else ""),
                        g,
                    )
                    for g in groups
                ]
                + [("<ignore this app from now on>", ignore), ("<not now>", later)],
            )
        )
        if choice is None:
            return
        self.pending_new = [p for p in self.pending_new if p.pid != a.pid]
        if choice == later:
            return
        if isinstance(choice, str):
            self.rules.add_ignore(a.name)
            self.app.notify(f"{a.name} will be ignored from now on")
        else:
            if not choice.cable and not await self.confirm_heard_twice(a, choice):
                return
            self.rules.set_rule(a.name, choice.name)
            await self.assign_app(choice, a)
        self.render_tables()

    def idle_reason(self, i: Input) -> str:
        """Why an input is idle: the engine captures an input only while one of
        its groups plays into an open output (0.13.2: Spotify showed 'idle' with
        no hint that its group's only output was unplugged)."""
        st = self.state
        if st is None or i.status not in ("", "idle"):
            return ""
        groups = [g for g in st.groups if i.id in g.input_ids]
        if not groups:
            return "in no group"
        outs = [o for g in groups for name in g.output_ids if (o := st.output(name))]
        if not outs:
            return f"{groups[0].name} plays into no output (c connects one)"
        if all(o.status == "offline" for o in outs):
            names = ", ".join(sorted({o.name for o in outs}))
            return f"{groups[0].name} plays only into offline outputs: {names}"
        return ""

    async def confirm_heard_twice(self, a: Application, g: Group) -> bool:
        """An app captured by name keeps playing on its own device too: if that
        is a real device, it is heard there directly and again through the mixer."""
        if not a.endpoint or routing.is_cable(self.endpoints, a.endpoint):
            return True
        ok = await self.app.push_screen_wait(
            ConfirmScreen(
                f"{a.name} plays on {a.endpoint} itself, so you would hear it twice: "
                f"directly and through {g.name}.\n\n"
                "One-cable mode (O) avoids that: apps play into a cable nobody hears "
                "and the mixer puts each one in its group. Add it anyway?",
                yes="Add it anyway",
            )
        )
        return bool(ok)

    def action_refresh(self) -> None:
        self.refresh_endpoints()
        self.refresh_apps()
        self.app.notify("Refreshing devices and applications…")

    def action_help(self) -> None:
        self.app.push_screen(MixerHelp())


class MixerHelp(ModalScreen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape,question_mark,q", "dismiss", "Close")]
    TEXT = """[b]Tab[/b] groups ⇄ outputs    [b]↑↓[/b] move    [b]Enter[/b]/[b]e[/b] expand a group
[b]← →[/b] / [b]+ -[/b] volume ±5 %   [b]shift+← →[/b] ±1 %   [b]v[/b] exact (0–200)   [b]m[/b] mute
    on groups, outputs, sources (their own level) and apps (Windows' per-app volume, 0–100)
[b]c[/b] connect / disconnect: pick an output for the group (or a group for the output)
    [b]●[/b] marks what the selected group feeds (or what feeds the selected output)
[b]x[/b] send level of a group into one output (e.g. 100 % phones, 15 % speakers)
[b]g[/b] new group   [b]r[/b] rename   [b]C[/b] set the group's cable (VAC) for per-app routing
[b]i[/b] add a device source   [b]a[/b] add an application   [b]o[/b] add an output
[b]d[/b] delete: group / input / output, or unroute an app row
[b]N[/b] denoise   [b]E[/b] voice EQ   [b]H[/b] 3D (HRTF)   [b]Y[/b] aim 3D   (on input rows)
[b]n[/b] assign newly detected apps (rules in %APPDATA%\\AnniAudio\\app-rules.json)
[b]S[/b] scenes   [b]s[/b] save preset   [b]R[/b] refresh devices/apps
[b]O[/b] one-cable mode: every app plays into one cable; new apps join a group by themselves
[b]W[/b] output follows its Windows volume (default) or keeps its own
[b]L[/b] output latency (0 = automatic, the lowest that works; up to 200 ms, the most robust)
[b]T[/b] sound test: plays three chirps and times them with a mic (Bluetooth, speaker, mic)
[b]P[/b] mic path: your processed mic into a cable that apps use as their microphone
[b]D[/b] the Automatic output's device (it follows the newest headphones or speakers by itself)

[dim]Per-app routing only takes effect when the app restarts its audio stream.[/dim]"""

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static("Mixer keys", classes="dialog-title")
            yield Static(self.TEXT)
