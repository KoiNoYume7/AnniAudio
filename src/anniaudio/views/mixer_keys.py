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


"""The Mixer view's keys, grouped by task, and the screen that lists them (?).

The list is data: tests check it against MixerView.BINDINGS both ways, so a
key cannot be added, changed or dropped without the screen following.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from ..widgets.style import Tones, tones


@dataclass(frozen=True)
class KeyHelp:
    keys: str  # as shown
    text: str
    actions: tuple[str, ...] = ()  # the MixerView binding actions it stands for
    on: str = ""  # the rows it works on, when not every row


SECTIONS: tuple[tuple[str, tuple[KeyHelp, ...]], ...] = (
    (
        "Move",
        (
            KeyHelp("Tab", "groups ⇄ outputs"),
            KeyHelp("↑ ↓  j k", "move", ("cursor(1)", "cursor(-1)")),
            KeyHelp("Enter  e", "show or hide a group's inputs", ("expand",)),
            KeyHelp("R", "look for devices and apps again", ("refresh",)),
            KeyHelp("?", "this list", ("help",)),
        ),
    ),
    (
        "Levels",
        (
            KeyHelp("← →  + −", "volume ±5 %", ("nudge(5)", "nudge(-5)")),
            KeyHelp("shift ← →", "volume ±1 %", ("nudge(1)", "nudge(-1)")),
            KeyHelp("v", "type a volume (0–200 %)", ("set_volume",)),
            KeyHelp("m", "mute or unmute", ("mute",)),
            KeyHelp("x", "a group's level into one output", ("send_level",), "groups"),
        ),
    ),
    (
        "Routing",
        (
            KeyHelp("c", "connect or disconnect a group and an output", ("connect",)),
            KeyHelp("D", "the device of the Automatic output", ("auto_device",), "outputs"),
            KeyHelp("W", "follow the Windows volume or not", ("windows_volume",), "outputs"),
            KeyHelp("L", "latency: automatic, or up to 200 ms", ("latency",), "outputs"),
        ),
    ),
    (
        "Add and remove",
        (
            KeyHelp("g", "new group", ("add_group",)),
            KeyHelp("r", "rename", ("rename",)),
            KeyHelp("i", "add a device: a mic or a cable", ("add_source",), "groups"),
            KeyHelp("a", "add an app", ("add_app",), "groups"),
            KeyHelp("o", "add an output", ("add_output",)),
            KeyHelp("d  Del", "delete the selected group, input or output", ("delete",)),
        ),
    ),
    (
        "Apps",
        (
            KeyHelp("n", "put newly seen apps in groups (app rules)", ("new_apps",)),
            KeyHelp("O", "one-cable mode: apps join groups by rules", ("single_cable",)),
        ),
    ),
    (
        "Input sound",
        (
            KeyHelp("N", "noise suppression", ("toggle_denoise",), "inputs"),
            KeyHelp("E", "voice EQ", ("toggle_eq",), "inputs"),
            KeyHelp("H", "3D sound (HRTF)", ("toggle_spatial",), "inputs"),
            KeyHelp("Y", "aim the 3D sound", ("aim",), "inputs"),
        ),
    ),
    (
        "Scenes",
        (
            KeyHelp("S", "apply or save a scene (levels and mutes)", ("scenes",)),
            KeyHelp("s", "save the whole mixer as a preset file", ("save_preset",)),
        ),
    ),
    (
        "Mic and checks",
        (
            KeyHelp("P", "mic path: the processed mic for apps", ("mic_path",)),
            KeyHelp("T", "sound test: chirps timed by a mic", ("sound_test",), "outputs"),
        ),
    ),
    (
        "Everywhere",
        (
            KeyHelp("1 – 6", "views: Mixer, Logs, Checks, Engine, …"),
            KeyHelp("ctrl+t", "switch between the live mixer and a sandbox"),
            KeyHelp("F2", "next colour theme"),
            KeyHelp("ctrl+p", "command palette"),
            KeyHelp("q", "quit"),
        ),
    ),
)

# What the Mixer view's words mean.
WORDS: tuple[tuple[str, str], ...] = (
    ("plays nowhere", "every output of the group is offline or failing"),
    ("silent", "every output of the group is muted"),
    ("not captured", "its groups play into no open output (why follows)"),
    ("not running", "the app is closed; captured again when it starts"),
    ("unplugged / not connected", "the device is away; used again when it is back"),
    ("mixes 1 of 2 groups", "an output not playing every group routed to it: a bug"),
)


def actions() -> set[str]:
    """Every MixerView action the list stands for."""
    return {a for _, keys in SECTIONS for k in keys for a in k.actions}


KEY_WIDTH = 10


def section_text(t: Tones, title: str, keys: tuple[KeyHelp, ...]) -> Text:
    out = Text()
    out.append(title.upper() + "\n", style=f"bold {t.primary}")
    for k in keys:
        out.append(f"{k.keys:>{KEY_WIDTH}}", style=f"bold {t.foreground}")
        out.append(f"  {k.text}", style=t.muted)
        if k.on:
            out.append(f"  {k.on}", style=t.faint)
        out.append("\n")
    return out


def words_text(t: Tones) -> Text:
    out = Text("WHAT THE WORDS MEAN\n", style=f"bold {t.primary}")
    for word, meaning in WORDS:
        out.append(f"{word}\n", style=f"bold {t.foreground}")
        out.append(f"  {meaning}\n", style=t.muted)
    return out


def columns(t: Tones) -> tuple[Text, Text]:
    """The sections in two columns, the word list closing the second."""
    blocks = [section_text(t, title, keys) for title, keys in SECTIONS]
    words = words_text(t)
    total = sum(len(b.plain.splitlines()) + 1 for b in blocks) + len(words.plain.splitlines())
    left, right = Text(), Text()
    lines = 0
    for b in blocks:
        side = left if lines < total / 2 - 2 else right
        if side is left:
            lines += len(b.plain.splitlines()) + 1
        if side.plain:
            side.append("\n")
        side.append_text(b)
    right.append("\n")
    right.append_text(words)
    return left, right


class MixerHelp(ModalScreen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape,question_mark,q", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        left, right = columns(tones(self.app))
        with VerticalScroll(classes="dialog") as box:
            box.border_subtitle = "Esc, ? or q closes"
            yield Static("Mixer keys", classes="dialog-title")
            with Horizontal(id="help-columns"):
                yield Static(left, classes="help-column")
                yield Static(right, classes="help-column")
