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


"""The Mixer view's plain parts: optimistic values, rows, and the text that
explains state (latency, the mic path, cables). No widgets, so tests can check
them directly."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Any

from rich.text import Text

from ..models import (
    Group,
    Input,
    MicPathStatus,
    MixerState,
    Output,
)
from ..widgets.style import Tones, gradient, key_hint
from ..widgets.topbar import MARK

OVERLAY_SECONDS = 1.5
APPS_REFRESH_SECONDS = 2.5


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
    kind: str  # group | input
    group: Group
    input: Input | None = None


def build_rows(st: MixerState, expanded: set[int]) -> list[Row]:
    rows: list[Row] = []
    for g in st.groups:
        rows.append(Row(f"g:{g.id}", "group", g))
        if g.id not in expanded:
            continue
        for iid in g.input_ids:
            inp = st.input(iid)
            if inp:
                rows.append(Row(f"i:{g.id}:{iid}", "input", g, input=inp))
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


# -- what the state means, in words --------------------------------------------
#
# Each returns text plus a severity ("" plain, "faint", "muted", "warning",
# "error") that the view turns into a colour, so the words are tested without
# a terminal.

Note = tuple[str, str]

# Windows names endpoints "<kind> (<device>)". Where the kind is one of these
# generic words the device part names it; otherwise the kind does ("SAMSUNG
# (2- HD Audio Driver for Display Audio)" is the SAMSUNG).
GENERIC_KINDS = {
    "speakers",
    "speaker",
    "headphones",
    "headset",
    "headset earphone",
    "earphones",
    "lautsprecher",
    "kopfhörer",
    "digital audio",
}


def short_name(name: str) -> str:
    """A device name as short as it stays clear: 'Headphones (Buds3 Pro)' →
    'Buds3 Pro', 'Line 2 (Virtual Audio Cable)' → 'Line 2'."""
    if not name.endswith(")") or " (" not in name:
        return name
    kind, _, rest = name.partition(" (")
    device = rest[:-1]
    if looks_like_cable(name) or kind.lower() not in GENERIC_KINDS:
        return kind
    return device


def short_names(names: list[str]) -> dict[str, str]:
    """short_name() for each, but the full name where two would look the same."""
    short = {n: short_name(n) for n in names}
    seen: dict[str, int] = {}
    for s in short.values():
        seen[s.lower()] = seen.get(s.lower(), 0) + 1
    return {n: (s if seen[s.lower()] == 1 else n) for n, s in short.items()}


def output_problem(o: Output | None) -> str:
    """Why a group routed to this output is not heard there ("" = it is)."""
    if o is None:
        return "removed"
    if o.status == "offline":
        return "offline"
    if o.status == "error":
        return "failing"
    if o.muted:
        return "muted"
    return ""


def routing_note(st: MixerState, g: Group) -> list[Note]:
    """The routing column of a group row: what it feeds, and why it is silent
    when nothing it feeds plays."""
    if not g.output_ids:
        return [("→ not connected (c)", "warning")]
    names = short_names([o.name for o in st.outputs] + list(g.output_ids))
    parts: list[Note] = []
    problems = []
    for n in g.output_ids:
        p = output_problem(st.output(n))
        problems.append(p)
        gain = g.send_gain(n)
        label = names.get(n, n) + ("" if abs(gain - 100) < 0.5 else f" {gain:.0f}%")
        parts.append((label + (f" ({p})" if p else ""), "muted" if p else "faint"))
    out: list[Note] = []
    if all(p in ("offline", "failing", "removed") for p in problems):
        out.append(("plays nowhere → ", "warning"))
    elif all(problems):
        out.append(("silent → ", "warning"))
    else:
        out.append(("→ ", "faint"))
    for k, part in enumerate(parts):
        if k:
            out.append((", ", "faint"))
        out.append(part)
    return out


def inputs_note(st: MixerState, g: Group) -> list[Note]:
    """The input count of a group row and what is wrong with its inputs."""
    inputs = [i for i in (st.input(iid) for iid in g.input_ids) if i]
    out: list[Note] = [(f"{len(inputs)} in", "muted")]
    failing = [i for i in inputs if i.status == "error"]
    gone = [i for i in inputs if i.status == "offline"]
    apps = sum(1 for i in gone if i.type == "application")
    if failing:
        out.append((f" · ⚠ {len(failing)} failing", "error"))
    if apps:
        out.append((f" · {apps} not running", "muted"))
    if len(gone) - apps:
        out.append((f" · {len(gone) - apps} unplugged", "muted"))
    return out


def idle_reason(st: MixerState, i: Input) -> Note:
    """Why an idle input is not captured: (short, sentence); ("", "") when it
    is not idle or the reason is unknown. The engine captures an input only
    while one of its groups plays into an open output (0.13.2: Spotify showed
    'idle' with no hint that its group's only output was unplugged)."""
    if i.status not in ("", "idle"):
        return "", ""
    groups = [g for g in st.groups if i.id in g.input_ids]
    if not groups:
        return "in no group", "it is in no group"
    outs = [o for g in groups for name in g.output_ids if (o := st.output(name))]
    if not outs:
        return "no output", f"{groups[0].name} plays into no output (c connects one)"
    if all(o.status in ("offline", "error") for o in outs):
        names = ", ".join(sorted({o.name for o in outs}))
        return "outputs offline", f"{groups[0].name} plays only into offline outputs: {names}"
    return "", ""


def is_old_app_cable(i: Input) -> bool:
    """A device input named after a program: before 0.13.3 each group had a
    cable and an app moved onto it got such an input. It records the cable, not
    the app, so it reads as a device under an app's name."""
    return i.type == "device" and i.name.lower().endswith(".exe") and looks_like_cable(i.source)


def input_note(st: MixerState, i: Input) -> Note:
    """The state of an input row, in words."""
    if i.status == "error":
        return f"failing: {i.error}" if i.error else "failing", "error"
    if i.status == "offline":
        return ("not running", "muted") if i.type == "application" else ("unplugged", "muted")
    short, _ = idle_reason(st, i)
    if short:
        return f"not captured: {short}", "warning"
    if i.status == "active":
        return "active", "ok"
    return i.status or "idle", "faint"


def output_note(o: Output) -> list[Note]:
    """The STATE column of an output row."""
    if o.status == "error":
        return [(f"failing: {o.error}" if o.error else "failing", "error")]
    if o.status == "offline":
        return [("offline" if o.is_auto else "not connected", "muted")]
    out: list[Note] = []
    if o.muted:
        out.append(("MUTED", "badge"))
    if not o.group_ids:
        out.append(("no group (c)", "faint"))
    elif o.status == "active" and 0 <= o.mixing_groups < len(o.group_ids):
        # 0.13.4: an output whose device came back played silence; the engine
        # reports what it really mixes, so a repeat of that shows here.
        out.append((f"⚠ mixes {o.mixing_groups} of {len(o.group_ids)} groups", "error"))
    elif o.status == "active" and not o.muted:
        out.append(("playing", "ok"))
    elif not o.muted:
        out.append((o.status or "idle", "faint"))
    return out
