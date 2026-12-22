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

"""A Static that skips the screen-wide repaint its updates usually cost.

Static.update always schedules a layout pass, and a layout pass repaints the
whole screen. Widgets refreshed on every state message (the top bar, the
detail panel, status lines) mostly get the same content again, or content of
the same height, and those updates repainted the screen several times a
second. SteadyStatic ignores unchanged content and, when the new content has
the same height as the old (and the width does not follow the content),
repaints only itself.
"""

from __future__ import annotations

from rich.text import Text
from textual.visual import VisualType
from textual.widgets import Static

_UNSET = object()


def same_content(a: object, b: object) -> bool:
    """Whether two contents look the same. Rich compares a Text's words and
    spans but not its base style, so a name going from grey to white counted as
    unchanged and kept its old colour (0.13.10)."""
    if isinstance(a, Text) and isinstance(b, Text):
        return a == b and a.style == b.style and a.justify == b.justify
    return bool(a == b)


class SteadyStatic(Static):
    """Static whose update() repaints only what it has to."""

    _shown: object = _UNSET
    _lines = -1

    def update(self, content: VisualType = "", *, layout: bool = True) -> None:
        if self._shown is not _UNSET and same_content(content, self._shown):
            return
        self._shown = content
        super().update(content, layout=layout and self._needs_layout(content))

    def _needs_layout(self, content: VisualType) -> bool:
        """Whether the new content can change this widget's size."""
        width = self.styles.width
        if not self.is_mounted or (width is not None and width.is_auto):
            self._lines = -1
            return True  # an auto width follows the content
        columns = self.content_region.width
        if columns <= 0:
            # Not laid out: a view that is not shown. Showing it lays it out.
            self._lines = -1
            return False
        if not isinstance(content, (str, Text)):
            self._lines = -1
            return True
        text = Text(content) if isinstance(content, str) else content
        lines = len(text.wrap(self.app.console, columns))
        changed = lines != self._lines
        self._lines = lines
        return changed
