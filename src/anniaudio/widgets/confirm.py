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

from collections.abc import Sequence
from typing import ClassVar, Generic, TypeVar

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static


class ConfirmScreen(ModalScreen[bool]):
    """Yes/no question. Dismisses with True only on an explicit yes."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "no", "Cancel"),
        Binding("y", "yes", "Yes", show=False),
        Binding("n", "no", "No", show=False),
    ]

    def __init__(self, text: str, yes: str = "Yes", danger: bool = True):
        super().__init__()
        self.text, self.yes, self.danger = text, yes, danger

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog -danger" if self.danger else "dialog"):
            title, _, body = self.text.partition("\n")
            yield Static(title, classes="dialog-title", markup=False)
            if body.strip():
                yield Static(body.strip(), id="confirm-text", markup=False)
            with Horizontal(classes="dialog-buttons"):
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

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, value: str = "", placeholder: str = "", hint: str = ""):
        super().__init__()
        self.title_text, self.value, self.placeholder, self.hint = title, value, placeholder, hint

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.title_text, classes="dialog-title", markup=False)
            yield Input(value=self.value, placeholder=self.placeholder, id="prompt-input")
            if self.hint:
                yield Static(self.hint, id="prompt-hint", classes="dialog-hint")

    @on(Input.Submitted)
    def _submit(self, ev: Input.Submitted) -> None:
        self.dismiss(ev.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


T = TypeVar("T")


class PickScreen(ModalScreen[T | None], Generic[T]):
    """Pick one of several (label, value) options. None on Esc."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, options: Sequence[tuple[str, T]], filterable: bool = True):
        super().__init__()
        self.title_text, self.filterable = title, filterable
        self.options: list[tuple[str, T]] = list(options)
        self.shown: list[tuple[str, T]] = list(options)

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.title_text, classes="dialog-title", markup=False)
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
        self.shown = [o for o in self.options if q in o[0].lower()]
        ol = self.query_one(OptionList)
        ol.clear_options()
        ol.add_options([label for label, _ in self.shown])

    @on(Input.Submitted, "#pick-filter")
    def _filter_submit(self) -> None:
        if self.shown:
            self.dismiss(self.shown[0][1])

    @on(OptionList.OptionSelected, "#pick-list")
    def _picked(self, ev: OptionList.OptionSelected) -> None:
        if self.shown:
            self.dismiss(self.shown[ev.option_index][1])

    def action_cancel(self) -> None:
        self.dismiss(None)
