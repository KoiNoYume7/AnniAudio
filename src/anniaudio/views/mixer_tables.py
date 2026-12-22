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


"""The Mixer view's core: its two tables and detail panel, the data flow from
the mixer (state stream, apps, endpoints), selection, and levels."""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Grid, Vertical
from textual.widgets import DataTable, Static

from anni.settings import read_settings, write_setting

from .. import routing
from ..client import LatestWins, MixerError
from ..models import (
    Application,
    Endpoint,
    Group,
    Input,
    MicPathStatus,
    MixerState,
    Output,
    SingleCableStatus,
)
from ..paths import state_dir
from ..widgets.cards import MetricCard
from ..widgets.confirm import PickScreen, PromptScreen
from ..widgets.steady import SteadyStatic, same_content
from ..widgets.style import Tones, fader, meter
from ..widgets.table import RowCachedTable
from .base import View
from .mixer_text import (
    APPS_REFRESH_SECONDS,
    Note,
    Overlay,
    Row,
    build_rows,
    clamp_vol,
    group_tint,
    idle_reason,
    input_note,
    inputs_note,
    is_old_app_cable,
    latency_line,
    master_top,
    mic_caption,
    offline_splash,
    output_note,
    output_problem,
    pad_cells,
    routing_note,
    status_style,
)


def note_style(t: Tones, kind: str) -> str:
    return {
        "faint": t.faint,
        "muted": t.muted,
        "warning": t.warning,
        "error": f"bold {t.error}",
        "ok": t.success,
        "badge": t.on(t.error),
    }.get(kind, t.foreground)


def notes_text(t: Tones, notes: list[Note], sep: str = "") -> Text:
    out = Text()
    for n, (text, kind) in enumerate(notes):
        if n and sep:
            out.append(sep)
        out.append(f" {text} " if kind == "badge" else text, style=note_style(t, kind))
    return out


# Columns given a width in on_mount; the last one takes the room that is left.
FIXED_COLUMNS = {"mx-groups": (1, 1, 18, 16, 5, 12, 4), "mx-outputs": (1, 32, 16, 5, 12)}


def last_column_room(table: DataTable[object]) -> int:
    """Cells the last column can show without the table scrolling sideways (0: unknown)."""
    fixed = FIXED_COLUMNS.get(table.id or "")
    width = table.scrollable_content_region.width
    if not fixed or width <= 0:
        return 0
    padding = 2 * table.cell_padding * (len(fixed) + 1)
    return max(width - sum(fixed) - padding, 8)


def fit(cell: object, room: int) -> object:
    """Cut each line of a cell to the room, ending a cut line with an ellipsis
    (the detail panel says it in full)."""
    if isinstance(cell, str):
        cell = Text(cell)
    if not isinstance(cell, Text):
        return cell
    lines = cell.split("\n", allow_blank=True)
    if all(line.cell_len <= room for line in lines):
        return cell
    for line in lines:
        line.truncate(room, overflow="ellipsis")
    return Text("\n").join(lines)


class MixerTables(View):
    FOCUS = "#mx-groups"

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.overlay = Overlay()
        self.expanded: set[int] = set()
        self.endpoints: list[Endpoint] = []
        self._shown_cells: dict[str, dict[str, tuple[object, ...]]] = {}
        self._detail_edge = ""
        self.apps: list[Application] = []
        self.rules = routing.AppRules()
        self.handled: set[int] = set()
        self.pending_new: list[Application] = []
        self.cable_status: SingleCableStatus | None = None
        self.took_back: int | None = None  # the keeper's count last seen (None: not yet)
        self.mic_status: MicPathStatus | None = None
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

    def on_resize(self) -> None:
        # The last column is cut to the room left: a new width redraws it,
        # once the tables have their new size.
        def redraw() -> None:
            self._group_keys = []
            self._output_keys = []
            self.render_tables()

        self.call_after_refresh(redraw)

    def on_shown(self) -> None:
        self.render_tables()
        self.refresh_apps()

    def on_theme_changed(self) -> None:
        self.query_one("#mx-offline", Static).update(offline_splash(self.tones))
        self._group_keys = []  # force a full redraw with the new colours
        self._output_keys = []
        self.render_tables()

    # -- remembered groups -------------------------------------------------------
    def _expanded_key(self) -> str:
        """Where the open groups are remembered; "" for a sandbox (its groups
        are gone with it)."""
        target = self.anni.target
        return f"expanded_groups_{target.port}" if target.label == "live" else ""

    def load_expanded(self) -> set[int]:
        key = self._expanded_key()
        saved = read_settings(state_dir()).get(key) if key else None
        return {i for i in saved if isinstance(i, int)} if isinstance(saved, list) else set()

    def save_expanded(self) -> None:
        if key := self._expanded_key():
            # Only groups that still exist: a new one must not open by itself
            # because it got a deleted one's id.
            known = {g.id for g in self.state.groups} if self.state else self.expanded
            write_setting(key, sorted(self.expanded & known), state_dir())

    # -- data flow ---------------------------------------------------------------
    def on_target_changed(self) -> None:
        self.took_back = None
        self.handled.clear()
        self.pending_new.clear()
        self.expanded = self.load_expanded()
        self.on_state(self.anni.mixer_state)
        self.refresh_endpoints()

    def on_state(self, st: MixerState | None) -> None:
        self.set_class(st is None, "offline")
        self.state = st
        if st is None:
            self.query_one("#mx-offline", Static).update(offline_splash(self.tones))
            return
        self.announce_take_back(st)
        self.render_tables()

    def announce_take_back(self, st: MixerState) -> None:
        """Say when the engine took the Windows default back to the cable."""
        n = st.single_cable.took_back
        if self.took_back is not None and n > self.took_back:
            self.app.notify(
                "Another device had become the Windows default output; "
                f"{st.single_cable.device} is the default again, so apps reach the mixer.",
                title="One-cable mode",
                timeout=10,
            )
        self.took_back = n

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
        if not self.showing and self.state.single_cable.enabled:
            return  # the engine assigns the apps; only this view shows them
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
        with contextlib.suppress(MixerError):  # cheap; keeps the names current
            self.endpoints = await self.anni.client.endpoints()
        await self.scan_new_apps()
        self.render_tables()

    async def scan_new_apps(self) -> None:
        # Live only: assigning adds inputs to the user's mixer.
        if self.state is None or not self.system_changes_allowed:
            return
        if self.state.single_cable.enabled:
            self.pending_new = []  # the engine assigns apps on the cable itself
            return
        res = routing.scan_new_apps(
            self.apps,
            self.endpoints,
            self.state,
            self.rules,
            self.handled,
        )
        for msg in res.problems:
            self.app.notify(msg, severity="warning")
        self.pending_new = routing.still_new(self.pending_new, self.apps, self.state, self.rules)
        known = {a.pid for a in self.pending_new}
        self.pending_new += [a for a in res.new if a.pid not in known]
        for a, g in res.auto:
            if await self.assign_app(g, a, quiet=True):
                self.app.notify(f"Auto-routed {a.name} → {g.name}")

    # -- rendering -----------------------------------------------------------------
    def render_tables(self) -> None:
        st = self.view
        if st is None or not self.showing:
            return  # hidden: on_shown draws the newest state
        self.rows = build_rows(st, self.expanded)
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
            apps = sum(1 for i in st.inputs if i.status == "offline" and i.type == "application")
            words = [f"{apps} not running"] if apps else []
            words += [f"{offline - apps} unplugged"] if offline - apps else []
            cap = Text(" · ".join(words), style=t.muted)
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
        room = last_column_room(table)
        if room > 0:
            rows = [(k, (*cells[:-1], fit(cells[-1], room)), h) for k, cells, h in rows]
        keys = [k for k, _, _ in rows]
        cols = [c.key for c in table.columns.values()]
        shown: dict[str, tuple[object, ...]] = self._shown_cells.setdefault(attr, {})
        if keys == getattr(self, attr):
            changes: list[tuple[str, str, object]] = []
            for key, cells, _ in rows:
                before = shown.get(key, ())
                for n, (col, val) in enumerate(zip(cols, cells, strict=False)):
                    if n >= len(before) or not same_content(before[n], val):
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
            info = notes_text(t, inputs_note(st, g))
            info.append("  ")
            info.append_text(notes_text(t, routing_note(st, g)))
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
            label = i.name
            fx = []
            if i.denoise:
                fx.append("NS")
            if i.eq_preset:
                fx.append("EQ")
            if i.spatial:
                fx.append(f"3D{int(i.azimuth):+d}")
            kind = {"application": "app", "device": "device"}.get(i.type, i.type)
            if is_old_app_cable(i):
                kind = "old app cable"
            info = Text(f"{kind}{' · ' + ' '.join(fx) if fx else ''}  ", style=t.secondary)
            info.append_text(notes_text(t, [input_note(st, i)]))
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
        raise AssertionError(f"unknown row kind {r.kind}")

    def output_cells(self, o: Output, st: MixerState) -> tuple[object, ...]:
        t = self.tones
        status = notes_text(t, output_note(o), sep="  ")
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
            if g.knob_index is not None:
                t.append(f"   knob {g.knob_index}", style=tn.muted)
            sends = "   ".join(f"{o} {g.send_gain(o):.0f}%" for o in g.output_ids)
            t.append(f"\nsends {sends or 'none yet: press c'}", style=tn.muted)
            problems = [(n, output_problem(st.output(n))) for n in g.output_ids]
            if problems and all(p for _, p in problems):
                why = ", ".join(f"{n} is {p}" for n, p in problems)
                t.append(f"\nnot heard anywhere: {why}", style=f"bold {tn.warning}")
            members = [m for m in (st.input(iid) for iid in g.input_ids) if m]
            if members:
                t.append("\ninputs ", style=tn.muted)
                for k, m in enumerate(members):
                    text, kind = input_note(st, m)
                    t.append(("   " if k else "") + f"{m.name} ", style=tn.foreground)
                    t.append(text, style=note_style(tn, kind))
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
            elif is_old_app_cable(i):
                t.append(
                    f"\nleft over from when each group had its own cable: it records "
                    f"'{i.source}', not the app. d removes it; the app itself comes in as "
                    "an app input.",
                    style=f"bold {tn.warning}",
                )
            elif idle := self.idle_reason(i):
                t.append(f"\nnot captured: {idle}", style=f"bold {tn.warning}")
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

    def level_of(self, t: object) -> tuple[float, float] | None:
        """The selected thing's volume and its top (%), if it has a fader."""
        if isinstance(t, Output):
            return t.master, master_top(t)
        if isinstance(t, Row):
            if t.kind == "group":
                return t.group.volume, 200.0
            if t.kind == "input" and t.input is not None:
                return t.input.volume, 200.0
        return None

    def set_level(self, t: object, vol: float) -> None:
        if isinstance(t, Output):
            self._set_master(t, vol)
        elif isinstance(t, Row):
            if t.kind == "group":
                self._set_group_volume(t.group, vol)
            elif t.kind == "input" and t.input is not None:
                self._set_input_volume(t.input, vol)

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
            self.save_expanded()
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

    @staticmethod
    def app_label(a: Application) -> str:
        title = a.window_title.strip()
        if title and title.lower() != a.name.lower():
            return f'{a.name} – "{title[:48]}" ({a.endpoint})'
        return f"{a.name} ({a.endpoint})"

    async def assign_app(self, g: Group, a: Application, quiet: bool = False) -> bool:
        """Put an app in a group: an application input that follows it by exe
        name (or moves there from another group)."""
        self.handled.add(a.pid)
        st = self.state
        source = routing.app_source(a.name, a.pid)
        cur = (st.group(g.id) if st else None) or g
        for iid in cur.input_ids:
            i = st.input(iid) if st else None
            if i and i.type == "application" and i.source.lower() in (source.lower(), str(a.pid)):
                self.app.notify(f"{a.name} is already in {g.name}")
                return True
        # Already followed in another group (in one-cable mode the engine put it
        # in the default group): move it rather than capture it twice.
        if await self.move_followed_app(source, g):
            if not quiet:
                self.app.notify(f"Moved {a.name} to {g.name}")
            return True
        if await self.add_input_to_group(g, a.name, "application", source) is None:
            return False
        if not quiet:
            heard_directly = a.endpoint and not routing.is_cable(self.endpoints, a.endpoint)
            self.app.notify(
                f"{a.name} joined {g.name}"
                + (f" (it is still heard on {a.endpoint} too)" if heard_directly else ""),
                severity="warning" if heard_directly else "information",
            )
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

    def idle_reason(self, i: Input) -> str:
        """Why an idle input is not captured (a sentence), "" if it is or no reason is known."""
        return idle_reason(self.state, i)[1] if self.state else ""
