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

"""Small modal dialogs."""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static


class ConfirmScreen(ModalScreen[bool]):
    """Yes/no question. Dismisses with True only on an explicit yes."""

    BINDINGS = [Binding("escape", "no", "Cancel"), Binding("y", "yes", "Yes", show=False),
                Binding("n", "no", "No", show=False)]
    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    ConfirmScreen > Vertical { width: 64; height: auto; border: thick $warning; background: $surface; padding: 1 2; }
    ConfirmScreen #confirm-text { margin-bottom: 1; }
    ConfirmScreen Horizontal { height: auto; align-horizontal: right; }
    ConfirmScreen Button { margin-left: 1; }
    """

    def __init__(self, text: str, yes: str = "Yes", danger: bool = True):
        super().__init__()
        self.text, self.yes, self.danger = text, yes, danger

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(self.text, id="confirm-text")
            with Horizontal():
                yield Button("Cancel", id="no")
                yield Button(self.yes, id="yes", variant="error" if self.danger else "primary")

    def on_mount(self) -> None:
        self.query_one("#no", Button).focus()

    @on(Button.Pressed, "#yes")
    def action_yes(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#no")
    def action_no(self) -> None:
        self.dismiss(False)


class PromptScreen(ModalScreen[str | None]):
    """Single-line text input. Dismisses with the text, or None on Esc."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    PromptScreen { align: center middle; }
    PromptScreen > Vertical { width: 60; height: auto; border: thick $primary; background: $surface; padding: 1 2; }
    PromptScreen #prompt-hint { color: $text-muted; }
    """

    def __init__(self, title: str, value: str = "", placeholder: str = "", hint: str = ""):
        super().__init__()
        self.title_text, self.value, self.placeholder, self.hint = title, value, placeholder, hint

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(f"[b]{self.title_text}[/b]")
            yield Input(value=self.value, placeholder=self.placeholder, id="prompt-input")
            if self.hint:
                yield Static(self.hint, id="prompt-hint")

    @on(Input.Submitted)
    def _submit(self, ev: Input.Submitted) -> None:
        self.dismiss(ev.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class PickScreen(ModalScreen[object | None]):
    """Pick one of several (label, value) options. None on Esc."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    PickScreen { align: center middle; }
    PickScreen > Vertical { width: 72; height: auto; max-height: 80%; border: thick $primary; background: $surface; padding: 1 2; }
    PickScreen OptionList { height: auto; max-height: 24; }
    PickScreen #pick-filter { margin-bottom: 1; }
    """

    def __init__(self, title: str, options: list[tuple[str, object]], filterable: bool = True):
        super().__init__()
        self.title_text, self.options, self.filterable = title, options, filterable
        self.visible: list[tuple[str, object]] = list(options)

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(f"[b]{self.title_text}[/b]")
            if self.filterable and len(self.options) > 8:
                yield Input(placeholder="type to filter", id="pick-filter")
            yield OptionList(*[label for label, _ in self.options], id="pick-list")

    def on_mount(self) -> None:
        if not self.options:
            self.query_one(OptionList).add_option("(nothing to pick)")
            self.query_one(OptionList).disabled = True
        self.query_one(OptionList).focus()

    @on(Input.Changed, "#pick-filter")
    def _filter(self, ev: Input.Changed) -> None:
        q = ev.value.lower()
        self.visible = [o for o in self.options if q in o[0].lower()]
        ol = self.query_one(OptionList)
        ol.clear_options()
        ol.add_options([label for label, _ in self.visible])

    @on(Input.Submitted, "#pick-filter")
    def _filter_submit(self) -> None:
        if self.visible:
            self.dismiss(self.visible[0][1])

    @on(OptionList.OptionSelected, "#pick-list")
    def _picked(self, ev: OptionList.OptionSelected) -> None:
        if self.visible:
            self.dismiss(self.visible[ev.option_index][1])

    def action_cancel(self) -> None:
        self.dismiss(None)
