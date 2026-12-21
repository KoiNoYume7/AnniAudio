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


"""The Mixer view's dialogs for modes and devices: one-cable mode, the mic
path, output latency, the sound test, the Automatic output's device."""

from __future__ import annotations

from textual import work

from .. import routing
from ..client import MixerError
from ..models import (
    AUTO_MAX_LATENCY_MS,
    AUTO_OUTPUT,
    MicPathStatus,
    Output,
    SingleCableStatus,
)
from ..widgets.confirm import ConfirmScreen, PickScreen, PromptScreen
from .mixer_tables import MixerTables
from .mixer_text import (
    cable_capture_side,
    looks_like_cable,
)


class MixerModes(MixerTables):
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
            # Not kept as the default until the person agrees to make it one (below).
            cs = await self.anni.client.set_single_cable(
                device=device, defaultGroup=group, keepDefault=False
            )
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.cable_status = cs
        self.app.notify(
            f"One-cable mode on: apps on {device} join their rule's group, else {group}"
        )
        if cs.is_default:
            await self.keep_cable_default()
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
            self.cable_status = await self.anni.client.set_single_cable(
                restoreDefault=previous, keepDefault=True
            )
        except MixerError as e:
            self.anni.report_error(e)
            return
        self.app.notify(
            f"{device} is now the Windows default output; if something moves it away, "
            "the mixer takes it back"
        )

    async def keep_cable_default(self) -> None:
        """The cable already is the default: keep it so."""
        try:
            self.cable_status = await self.anni.client.set_single_cable(keepDefault=True)
        except MixerError as e:
            self.anni.report_error(e)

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
