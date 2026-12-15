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

"""Colours and small Rich renderables in the active Anni palette.

Stylesheets use Textual's theme variables. Rich text built in code (meters,
faders, table cells, log lines) cannot, so it takes its colours from
:func:`tones`, which reads the same palette. Nothing here hard-codes a colour:
switch the palette with F2 and every renderable follows on the next render.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from rich.color import Color, blend_rgb
from rich.text import Text
from textual.app import App
from textual.theme import Theme

from anni.tui import AnniApp


@dataclass(frozen=True)
class Tones:
    """The palette roles, as colours Rich understands."""

    background: str
    surface: str
    panel: str
    foreground: str
    muted: str
    faint: str
    border: str
    border_focus: str
    primary: str
    secondary: str
    accent: str
    success: str
    warning: str
    error: str

    def on(self, color: str) -> str:
        """A pill style: ``color`` as background, app background as text."""
        return f"bold {self.background} on {color}"


def _from_theme(theme: Theme) -> Tones:
    """Tones for a Textual theme that is not an Anni palette."""

    def pick(value: str | None, fallback: str) -> str:
        return value or fallback

    fg = pick(theme.foreground, "#e0e0e0")
    bg = pick(theme.background, "#121212")
    surface = pick(theme.surface, bg)
    blend = Color.parse(fg).get_truecolor()
    base = Color.parse(bg).get_truecolor()

    def mix(amount: float) -> str:
        return Color.from_triplet(blend_rgb(base, blend, amount)).name

    return Tones(
        background=bg,
        surface=surface,
        panel=pick(theme.panel, surface),
        foreground=fg,
        muted=mix(0.6),
        faint=mix(0.3),
        border=mix(0.18),
        border_focus=mix(0.3),
        primary=theme.primary,
        secondary=pick(theme.secondary, theme.primary),
        accent=pick(theme.accent, theme.primary),
        success=pick(theme.success, "#4caf50"),
        warning=pick(theme.warning, "#ffb300"),
        error=pick(theme.error, "#ef5350"),
    )


def tones(app: App[Any]) -> Tones:
    """The colours of ``app``'s current theme."""
    if isinstance(app, AnniApp) and app.theme in app.palettes:
        c = app.palettes[app.theme].colors
        return Tones(
            background=c["background"],
            surface=c["surface"],
            panel=c["panel"],
            foreground=c["foreground"],
            muted=c["muted"],
            faint=c["faint"],
            border=c["border"],
            border_focus=c["border-focus"],
            primary=c["primary"],
            secondary=c["secondary"],
            accent=c["accent"],
            success=c["success"],
            warning=c["warning"],
            error=c["error"],
        )
    return _from_theme(app.current_theme)


# -- renderables -------------------------------------------------------------------


def gradient(text: str, start: str, end: str, style: str = "") -> Text:
    """``text`` with each character coloured along a start → end blend."""
    a = Color.parse(start).get_truecolor()
    b = Color.parse(end).get_truecolor()
    out = Text()
    span = max(1, len(text) - 1)
    for index, char in enumerate(text):
        colour = Color.from_triplet(blend_rgb(a, b, index / span)).name
        out.append(char, style=f"{style} {colour}".strip())
    return out


def level_to_pct(v: float) -> float:
    """Linear 0..1 level → 0..100 meter position over a 60 dB range."""
    if v <= 0.00001:
        return 0.0
    db = 20 * math.log10(min(v, 1.0))
    return max(0.0, min(100.0, (db + 60) / 60 * 100))


def meter(t: Tones, level: float, width: int = 12) -> Text:
    """A level meter: green up to -12 dB, amber to -3 dB, then red."""
    filled = round(level_to_pct(level) / 100 * width)
    out = Text()
    for i in range(width):
        if i < filled:
            pos = (i + 1) / width
            colour = t.error if pos > 0.95 else t.warning if pos > 0.8 else t.success
        else:
            colour = t.border
        _append_run(out, "▮", colour)
    return out


def _append_run(out: Text, char: str, style: str) -> None:
    """Append one character, extending the last span when the style repeats.

    One span per colour run instead of one per character: meters and faders
    are redrawn several times a second, and span count is what Rich pays for.
    """
    spans = out.spans
    end = len(out)
    out.append(char)
    if spans and spans[-1].end == end and spans[-1].style == style:
        spans[-1] = spans[-1]._replace(end=end + len(char))
    else:
        out.stylize(style, end, end + len(char))


def fader(
    t: Tones, volume: float, width: int = 16, muted: bool = False, top: float = 200.0
) -> Text:
    """A slider for 0..``top`` %. Unity (100 %) is marked; above it turns amber."""
    volume = max(0.0, min(volume, top))
    knob = min(width - 1, round(volume / top * (width - 1)))
    unity = round(100 / top * (width - 1)) if top > 100 else -1
    out = Text()
    for i in range(width):
        if i == knob:
            _append_run(out, "●", t.faint if muted else f"bold {t.foreground}")
        elif i < knob:
            colour = t.faint if muted else (t.warning if 0 <= unity < i else t.primary)
            _append_run(out, "━", colour)
        else:
            _append_run(out, "┊" if i == unity else "─", t.border_focus if i == unity else t.border)
    return out


def pill(t: Tones, text: str, color: str) -> Text:
    return Text(f" {text} ", style=t.on(color))


def key_hint(t: Tones, key: str, label: str) -> Text:
    """``key`` as a small primary pill followed by a muted label."""
    out = Text()
    out.append(f" {key} ", style=t.on(t.primary))
    out.append(f"  {label}", style=t.muted)
    return out


def format_uptime(sec: int) -> str:
    h, rem = divmod(max(sec, 0), 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"
