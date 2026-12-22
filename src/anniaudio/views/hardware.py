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


"""The guided hardware check (Checks view, h): one step of
config/hardware-check.json at a time. The person does the step; the screen
watches the mixer the TUI is pointed at, read-only, and judges each
expectation (hardware_runner.py). It writes a report at the end. The same
check runs in a console: `python -m anniaudio hardware-check`.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option

from .. import hardware_check, hardware_runner
from ..hardware_runner import FAILED, ICON, PASSED, SKIPPED, StepReport, StepRun, Watcher
from ..widgets.style import tones

READY, RUNNING, JUDGED, END = "ready", "running", "judged", "end"


class HardwareCheckScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "primary", "Start / next"),
        Binding("d", "done", "Done"),
        Binding("s", "skip", "Skip"),
        Binding("escape", "stop", "Stop"),
    ]

    def __init__(self, steps: list[hardware_check.Step] | None = None) -> None:
        super().__init__()
        self.steps = steps if steps is not None else hardware_check.load_steps()
        self.index = 0
        self.phase = READY
        self.run: StepRun | None = None
        self.watcher: Watcher | None = None
        self.reports: list[StepReport] = []
        self.version = ""
        self.report_path = ""
        self._busy = False

    def compose(self) -> ComposeResult:
        with Vertical(id="hw-box", classes="panel"):
            yield Static(id="hw-title", classes="dialog-title")
            yield Static(id="hw-body")
            yield OptionList(id="hw-outputs")
            with VerticalScroll(id="hw-results-box"):
                yield Static(id="hw-results")
            with Horizontal(id="hw-buttons", classes="toolbar"):
                yield Button("Start  ⏎", id="hw-primary", variant="primary")
                yield Button("Done  d", id="hw-done")
                yield Button("Skip  s", id="hw-skip")
                yield Button("Stop  Esc", id="hw-stop", variant="error")
            yield Static(
                "It only watches the mixer (read-only): it never plays a sound or changes it.",
                classes="hint",
            )

    def on_mount(self) -> None:
        self.query_one("#hw-box").border_title = "Hardware check"
        self.set_interval(0.5, self.tick)
        self.show_step()

    @property
    def step(self) -> hardware_check.Step | None:
        return self.steps[self.index] if self.index < len(self.steps) else None

    # -- drawing ------------------------------------------------------------------
    def show_step(self) -> None:
        t = tones(self.app)
        step = self.step
        title = self.query_one("#hw-title", Static)
        body = self.query_one("#hw-body", Static)
        outputs = self.query_one("#hw-outputs", OptionList)
        if self.phase == END or step is None:
            self.phase = END
            title.update("Hardware check finished")
            body.update(Text(f"Report: {self.report_path}", style=t.foreground))
            outputs.display = False
            self.draw_buttons()
            return
        title.update(f"Step {self.index + 1} of {len(self.steps)}: {step.title}")
        text = Text()
        text.append("Needs: ", style=f"bold {t.muted}")
        text.append(step.needs + "\n\n", style=t.foreground)
        for n, line in enumerate(step.instructions, 1):
            text.append(f"  {n}. {line}\n", style=t.foreground)
        if self.phase == READY:
            text.append("\nStart (⏎) when you are about to begin, ", style=t.muted)
            text.append("then do the steps and press d.", style=t.muted)
        elif self.phase == RUNNING:
            text.append("\nWatching… press d when you have done all of it.", style=t.accent)
        body.update(text)
        picking = self.phase == READY and step.pick == "output"
        outputs.display = picking
        if picking:
            st = self.app.mixer_state  # type: ignore[attr-defined]
            outputs.clear_options()
            for o in st.outputs if st else ():
                outputs.add_option(Option(f"{o.name}  ({o.status})", id=o.name))
            if outputs.option_count:
                outputs.highlighted = 0
            outputs.border_title = "Which output is the device?"
        self.draw_results()
        self.draw_buttons()

    def draw_results(self) -> None:
        t = tones(self.app)
        out = Text()
        if self.run is not None:
            colour = {PASSED: t.success, FAILED: t.error, SKIPPED: t.faint}
            for r in self.run.results:
                out.append(f"{ICON[r.status]} ", style=colour.get(r.status, t.muted))
                out.append(r.expect.describe(), style=t.foreground)
                if r.detail:
                    out.append(f"  ({r.detail})", style=t.muted)
                out.append("\n")
        self.query_one("#hw-results", Static).update(out)

    def draw_buttons(self) -> None:
        primary = self.query_one("#hw-primary", Button)
        primary.label = {READY: "Start  ⏎", RUNNING: "Watching…", JUDGED: "Next  ⏎"}.get(
            self.phase, "Close  ⏎"
        )
        primary.disabled = self.phase == RUNNING
        self.query_one("#hw-done", Button).disabled = self.phase != RUNNING
        self.query_one("#hw-skip", Button).disabled = self.phase not in (READY, RUNNING)

    # -- actions ------------------------------------------------------------------
    @on(Button.Pressed, "#hw-primary")
    async def action_primary(self) -> None:
        if self.phase == READY:
            await self.start_step()
        elif self.phase == JUDGED:
            self.next_step()
        elif self.phase == END:
            self.dismiss(None)

    @on(Button.Pressed, "#hw-done")
    def action_done(self) -> None:
        if self.phase == RUNNING and self.run is not None:
            self.run.done((self.run.last or self.run.baseline).t)
            self.show_step()

    @on(Button.Pressed, "#hw-skip")
    def action_skip(self) -> None:
        step = self.step
        if step is None or self.phase not in (READY, RUNNING):
            return
        self.reports.append(StepReport(step, "", [], skipped=True))
        self.run = None
        self.next_step()

    @on(Button.Pressed, "#hw-stop")
    def action_stop(self) -> None:
        if self.phase == END:
            self.dismiss(None)
            return
        self.finish_check()

    async def start_step(self) -> None:
        step = self.step
        if step is None:
            return
        picked = ""
        if step.pick == "output":
            outputs = self.query_one("#hw-outputs", OptionList)
            if outputs.highlighted is None or not outputs.option_count:
                self.notify("Pick the output that is the device first.", severity="warning")
                return
            picked = str(outputs.get_option_at_index(outputs.highlighted).id)
        self.watcher = Watcher(self.app.client)  # type: ignore[attr-defined]
        base = await self.watcher.start()
        if base.state is None:
            self.notify("The mixer does not answer: start it first.", severity="error")
            return
        h = self.app.health  # type: ignore[attr-defined]
        self.version = self.version or (h.version if h else "")
        self.run = StepRun(step, picked, base)
        self.phase = RUNNING
        self.show_step()

    async def tick(self) -> None:
        if self.phase != RUNNING or self.run is None or self.watcher is None or self._busy:
            return
        self._busy = True
        try:
            self.run.observe(await self.watcher.snapshot())
            if self.run.finished():
                self.run.finish()
                step = self.step
                if step is not None:
                    self.reports.append(StepReport(step, self.run.picked, self.run.results))
                self.phase = JUDGED
                self.show_step()
            else:
                self.draw_results()
        finally:
            self._busy = False

    def next_step(self) -> None:
        self.index += 1
        self.run = None
        self.phase = READY
        if self.step is None:
            self.finish_check()
        else:
            self.show_step()

    def finish_check(self) -> None:
        if self.run is not None and self.phase == RUNNING:
            step = self.step
            if step is not None:
                self.reports.append(StepReport(step, self.run.picked, self.run.finish()))
        now = datetime.now()
        h = self.app.health  # type: ignore[attr-defined]
        self.version = self.version or (h.version if h else "")  # also when no step ran
        text = hardware_runner.report_markdown(self.reports, self.version, now)
        self.report_path = str(hardware_runner.write_report(text, now))
        self.phase = END
        self.run = None
        self.show_step()
