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

"""Metric cards: a label, a big value and a caption, with a coloured edge."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Static

from .steady import same_content
from .style import tones


class MetricCard(Vertical):
    """``label`` over ``value``; the word after the last space is dimmed as a unit.

    The edge colour comes from a class: ``-primary``, ``-secondary``,
    ``-success``, ``-warning`` or ``-error`` (see app.tcss).
    """

    def __init__(self, label: str, *, id: str | None = None, classes: str = "") -> None:
        super().__init__(id=id, classes=f"metric {classes}".strip())
        self.label = label
        self._value = "—"
        self._caption: Text | str = ""

    def compose(self) -> ComposeResult:
        yield Static(self.label, classes="metric-label")
        yield Static(classes="metric-value")
        yield Static(classes="metric-caption")

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _: self._paint())
        self._paint()

    def set(self, value: str, caption: Text | str = "") -> None:
        if value == self._value and same_content(caption, self._caption):
            return
        self._value, self._caption = value, caption
        self._paint()

    def _paint(self) -> None:
        if not self.is_mounted:
            return
        t = tones(self.app)
        number, _, unit = self._value.rpartition(" ")
        text = Text(number or self._value, style=f"bold {t.foreground}")
        if number:
            text.append(f" {unit}", style=t.muted)
        self.query_one(".metric-value", Static).update(text)
        self.query_one(".metric-caption", Static).update(self._caption)
