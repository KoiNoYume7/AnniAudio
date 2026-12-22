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

"""Base class of every view shown in the main area."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from textual.containers import Vertical

from ..widgets.style import Tones, tones

if TYPE_CHECKING:
    from ..app import AnniAudioApp


class View(Vertical):
    """A page of the app. ``anni`` is the app, typed; ``tones`` its colours."""

    #: Widget (CSS selector) that gets focus when the view is shown.
    FOCUS: str = ""

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id, classes="view")

    @property
    def anni(self) -> AnniAudioApp:
        return cast("AnniAudioApp", self.app)

    @property
    def tones(self) -> Tones:
        return tones(self.app)

    @property
    def showing(self) -> bool:
        """Whether this is the view on screen. A hidden view keeps its data but
        draws nothing and polls nothing only it needs; on_shown catches up."""
        return bool(self.display)

    def on_shown(self) -> None:
        """Called when the view is switched to (override to catch up)."""

    def on_theme_changed(self) -> None:
        """Re-render Rich content after a palette switch (override as needed)."""
