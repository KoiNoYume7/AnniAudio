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


"""Mixer view: groups (with their inputs) above, outputs below.

Every action is an API call; state comes back over SSE. Volume and mute
changes are shown optimistically for a moment so the UI doesn't rubber-band
against the ~200 ms SSE echo. This module holds MixerView and its dialogs for
groups, inputs, apps and scenes; the rest of the view is in mixer_modes.py,
mixer_tables.py, mixer_text.py and mixer_keys.py (see docs/TUI.md).
"""

from __future__ import annotations

from typing import Any, ClassVar

from textual import work
from textual.binding import Binding, BindingType

from .. import routing
from ..client import MixerError
from ..models import (
    AUTO_OUTPUT,
    Application,
    Group,
    Input,
    Output,
)
from ..widgets.confirm import ConfirmScreen, PickScreen, PromptScreen
from ..widgets.style import level_to_pct
from .mixer_keys import MixerHelp
from .mixer_modes import MixerModes
from .mixer_text import (
    Overlay,
    Row,
    build_rows,
    cable_capture_side,
    latency_line,
    looks_like_cable,
    mic_caption,
)

__all__ = [
    "MixerView",
    "Overlay",
    "Row",
    "build_rows",
    "cable_capture_side",
    "latency_line",
    "level_to_pct",
    "looks_like_cable",
    "mic_caption",
]


class MixerView(MixerModes):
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
        r = self.selected_row(("group", "input"), "Select a group first")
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

    @work(exclusive=True, group="mx-dialog")
    async def action_add_app(self) -> None:
        r = self.selected_row(("group", "input"), "Select a group first")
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

    @work(exclusive=True, group="mx-dialog")
    async def action_delete(self) -> None:
        st = self.state
        if st is None:
            return
        t = self.selected()

        def used_elsewhere(iid: int, gid: int) -> bool:
            return any(iid in g.input_ids for g in st.groups if g.id != gid)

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
                if not used_elsewhere(iid, g.id):
                    await self.call_api(self.anni.client.delete_input(iid))
            await self.call_api(self.anni.client.delete_group(g.id), f"Deleted {g.name}")
            self.expanded.discard(g.id)
            self.save_expanded()
        elif t.input is not None:
            i = t.input
            if not await self.app.push_screen_wait(
                ConfirmScreen(f"Remove input '{i.name}' from {g.name}?", "Remove")
            ):
                return
            await self.call_api(
                self.anni.client.update_group(g.id, inputIds=[x for x in g.input_ids if x != i.id])
            )
            if not used_elsewhere(i.id, g.id):
                await self.call_api(self.anni.client.delete_input(i.id))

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
                "Save preset",
                hint="a name (saved in the mixers folder); empty saves the autosave file",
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
            st = self.state
            if not self.system_changes_allowed:
                msg = "New apps are only assigned on the live mixer."
            elif st and st.single_cable.enabled:
                msg = "One-cable mode is on: the mixer puts new apps in groups itself (O)."
            else:
                dflt = routing.default_render(self.endpoints) or "the default output"
                msg = (
                    f"No new apps waiting: every app playing on {dflt} is in a group, "
                    "ignored, or routed by its app rule. a adds one by hand."
                )
            self.app.notify(msg)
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
                        g.name + ("  (its app rule)" if rule == g.name else ""),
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
            if not await self.confirm_heard_twice(a, choice):
                return
            self.rules.set_rule(a.name, choice.name)
            await self.assign_app(choice, a)
        self.render_tables()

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
