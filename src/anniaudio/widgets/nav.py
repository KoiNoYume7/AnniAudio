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

"""Sidebar navigation: one entry per view, the active one marked."""

from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text
from textual.events import Click
from textual.message import Message
from textual.widgets import Static

from .style import tones


@dataclass(frozen=True)
class ViewInfo:
    id: str
    title: str
    key: str
    icon: str
    section: str


VIEWS: tuple[ViewInfo, ...] = (
    ViewInfo("mixer", "Mixer", "1", "◉", "MIXER"),
    ViewInfo("logs", "Logs", "2", "≡", "DEVELOP"),
    ViewInfo("tests", "Checks", "3", "✓", "DEVELOP"),
    ViewInfo("process", "Engine", "4", "⚙", "DEVELOP"),
    ViewInfo("events", "Events", "5", "↯", "DEVELOP"),
    ViewInfo("api", "API console", "6", "›_", "DEVELOP"),
)


class NavItem(Static):
    """A sidebar entry. Clicking it asks the app to show its view."""

    class Selected(Message):
        def __init__(self, view: str) -> None:
            super().__init__()
            self.view = view

    def __init__(self, info: ViewInfo) -> None:
        super().__init__(id=f"nav-{info.id}")
        self.info = info

    def render(self) -> Text:
        t = tones(self.app)
        active = self.has_class("-active")
        text = Text()
        text.append(f" {self.info.icon:<2} ", style=t.primary if active else t.faint)
        text.append(self.info.title)
        pad = max(1, self.size.width - len(text) - len(self.info.key) - 1)
        text.append(" " * pad)
        text.append(self.info.key, style=t.muted if active else t.faint)
        return text

    def on_click(self, event: Click) -> None:
        event.stop()
        self.post_message(self.Selected(self.info.id))
