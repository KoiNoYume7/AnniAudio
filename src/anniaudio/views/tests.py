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

"""Checks view: run the project checks and inspect failures."""

from __future__ import annotations

import asyncio
import subprocess
import time
from dataclasses import dataclass, field
from typing import ClassVar

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.notifications import SeverityLevel
from textual.widgets import Button, DataTable, RichLog, Static, Tree

from .. import checks
from ..checks import (
    BLOCKED,
    CANCELLED,
    FAILED,
    PASSED,
    PENDING,
    RUNNING,
    SKIPPED,
    WARNING,
    Step,
    StepOutcome,
    Suite,
    SuiteResult,
)
from ..widgets.style import Tones
from .base import View

ICONS = {
    PASSED: "✔",
    FAILED: "✘",
    WARNING: "!",
    BLOCKED: "⊘",
    SKIPPED: "–",
    RUNNING: "…",
    PENDING: "·",
    CANCELLED: "■",
}


def status_style(t: Tones, status: str) -> str:
    return {
        PASSED: t.success,
        FAILED: f"bold {t.error}",
        WARNING: t.warning,
        BLOCKED: f"bold {t.warning}",
        SKIPPED: t.faint,
        RUNNING: f"bold {t.secondary}",
        PENDING: t.faint,
        CANCELLED: t.warning,
    }.get(status, t.muted)


@dataclass
class SuiteRun:
    suite: Suite
    status: str = PENDING
    started: float = 0.0
    duration: float = 0.0
    result: SuiteResult | None = None
    output: list[str] = field(default_factory=list)


def kill_tree(pid: int) -> None:
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


class ChecksView(View):
    FOCUS = "#tests-table"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "run_selected", "Run"),
        Binding("a", "run_all", "Run all"),
        Binding("r", "run_failed", "Rerun failed"),
        Binding("x", "cancel", "Cancel"),
        Binding("h", "hardware_check", "Hardware check"),
    ]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.runs = {s.id: SuiteRun(s) for s in checks.SUITES}
        self.selected = checks.SUITES[0].id
        self.procs: list[asyncio.subprocess.Process] = []  # running now
        self.cancelled = False

    def compose(self) -> ComposeResult:
        yield DataTable(
            id="tests-table",
            cursor_type="row",
            zebra_stripes=False,
            cursor_foreground_priority="renderable",
            classes="panel",
        )
        with Horizontal(id="tests-buttons", classes="toolbar"):
            yield Button("Run  ⏎", id="run-selected", variant="primary")
            yield Button("Run all  a", id="run-all")
            yield Button("Rerun failed  r", id="run-failed")
            yield Button("Cancel  x", id="run-cancel", variant="error", disabled=True)
            yield Button("Hardware check  h", id="run-hardware")
        with Horizontal(id="tests-bottom"):
            yield Tree("Failures", id="tests-failures", classes="panel")
            yield RichLog(id="tests-output", wrap=True, max_lines=20000, classes="panel")
        yield Static(
            "API tests use a sandbox mixer on a free port with muted outputs; "
            "the live mixer is never touched.",
            id="tests-hint",
            classes="hint",
        )

    @on(Button.Pressed, "#run-hardware")
    def action_hardware_check(self) -> None:
        """The guided hardware check (real devices, done by a person)."""
        from ..hardware_check import HardwareCheckError
        from .hardware import HardwareCheckScreen

        try:
            self.app.push_screen(HardwareCheckScreen())
        except HardwareCheckError as e:
            self.app.notify(f"config/hardware-check.json: {e}", severity="error")

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.border_title = "Suites"
        failures = self.query_one("#tests-failures", Tree)
        failures.border_title = "Failures"
        failures.show_root = False
        table.add_column("", key="icon", width=2)
        table.add_column("SUITE", key="name", width=14)
        table.add_column("STATUS", key="status", width=10)
        table.add_column("TIME", key="time", width=7)
        table.add_column("SUMMARY", key="summary")
        for run in self.runs.values():
            table.add_row(*self._row(run), key=run.suite.id)
        self.query_one("#tests-failures", Tree).root.expand()
        self.show_suite(self.selected)

    def on_theme_changed(self) -> None:
        for sid in self.runs:
            self.refresh_row(sid)
        self.show_suite(self.selected)

    def _row(self, run: SuiteRun) -> tuple[object, ...]:
        t = self.tones
        icon, style = ICONS[run.status], status_style(t, run.status)
        elapsed = time.monotonic() - run.started if run.status == RUNNING else run.duration
        summary = run.result.summary if run.result else run.suite.description
        return (
            Text(icon, style=style),
            Text(run.suite.name, style=f"bold {t.foreground}"),
            Text(run.status, style=style),
            Text(f"{elapsed:.1f}s" if elapsed else "", style=t.muted),
            Text(summary, style=t.foreground if run.result else t.faint),
        )

    def refresh_row(self, suite_id: str) -> None:
        table = self.query_one(DataTable)
        run = self.runs[suite_id]
        for col, value in zip(
            ("icon", "name", "status", "time", "summary"), self._row(run), strict=True
        ):
            table.update_cell(suite_id, col, value)

    # -- selection / display -------------------------------------------------
    @on(DataTable.RowHighlighted, "#tests-table")
    def _highlighted(self, ev: DataTable.RowHighlighted) -> None:
        if ev.row_key and ev.row_key.value:
            self.show_suite(ev.row_key.value)

    @on(DataTable.RowSelected, "#tests-table")
    def _selected(self, ev: DataTable.RowSelected) -> None:
        self.action_run_selected()

    def show_suite(self, suite_id: str) -> None:
        self.selected = suite_id
        run = self.runs[suite_id]
        out = self.query_one("#tests-output", RichLog)
        out.clear()
        out.border_title = f"{run.suite.name} output"
        if not run.output:
            out.write(Text(run.suite.description, style=self.tones.faint))
        for line in run.output[-5000:]:
            out.write(self._style_line(line))
        self.show_failures(run)

    def show_failures(self, run: SuiteRun) -> None:
        tree = self.query_one("#tests-failures", Tree)
        tree.clear()
        res = run.result
        if res is None:
            tree.root.add_leaf(Text("run the suite to see failures here", style=self.tones.faint))
            return
        bad = res.status in (FAILED, WARNING, BLOCKED)
        tree.root.set_label(f"{run.suite.name}: {res.summary}")
        if not res.failures:
            tree.root.add_leaf(
                Text("nothing to show" if not bad else "see output", style=self.tones.faint)
            )
        for f in res.failures:
            node = tree.root.add(Text(f.name, style=status_style(self.tones, res.status)))
            for line in f.detail.strip().splitlines()[:60]:
                node.add_leaf(line[:300])
        tree.root.expand()
        if len(res.failures) <= 3:
            for child in tree.root.children:
                child.expand()

    def _style_line(self, line: str) -> Text:
        t = self.tones
        low = line.lower()
        if "error" in low or "failed" in low or " fail" in low:
            return Text(line, style=t.error)
        if "warning" in low:
            return Text(line, style=t.warning)
        if "passed" in low or line.startswith("PASS") or "[pass]" in low:
            return Text(line, style=t.success)
        if line.startswith("$ "):
            return Text(line, style=f"bold {t.secondary}")
        return Text(line, style=t.muted)

    # -- running -------------------------------------------------------------
    def action_run_selected(self) -> None:
        self.start([self.selected])

    def action_run_all(self) -> None:
        self.start([s.id for s in checks.SUITES])

    def action_run_failed(self) -> None:
        ids = [sid for sid, r in self.runs.items() if r.status in (FAILED, CANCELLED)]
        if not ids:
            self.app.notify("Nothing failed.")
            return
        self.start(ids)

    @on(Button.Pressed, "#run-selected")
    def _b1(self) -> None:
        self.action_run_selected()

    @on(Button.Pressed, "#run-all")
    def _b2(self) -> None:
        self.action_run_all()

    @on(Button.Pressed, "#run-failed")
    def _b3(self) -> None:
        self.action_run_failed()

    @on(Button.Pressed, "#run-cancel")
    def action_cancel(self) -> None:
        if not self.busy():
            return
        self.cancelled = True
        for proc in self.procs:
            kill_tree(proc.pid)

    def busy(self) -> bool:
        return any(r.status == RUNNING for r in self.runs.values())

    def start(self, ids: list[str]) -> None:
        if self.busy():
            self.app.notify("Tests are already running (x cancels).", severity="warning")
            return
        for sid in ids:
            run = self.runs[sid]
            run.status, run.result, run.output, run.duration = PENDING, None, [], 0.0
            self.refresh_row(sid)
        self.run_suites(ids)

    @work(exclusive=True, group="tests", exit_on_error=False)
    async def run_suites(self, ids: list[str]) -> None:
        self.cancelled = False
        self.query_one("#run-cancel", Button).disabled = False

        def tick() -> None:
            for i in ids:
                if self.runs[i].status == RUNNING:
                    self.refresh_row(i)

        ticker = self.set_interval(0.5, tick)
        try:
            for sid in ids:
                if self.cancelled:
                    self.runs[sid].status = CANCELLED
                    self.refresh_row(sid)
                    continue
                await self.run_one(self.runs[sid])
        finally:
            ticker.stop()
            self.query_one("#run-cancel", Button).disabled = True
        summary = {
            s: sum(1 for i in ids if self.runs[i].status == s)
            for s in (PASSED, FAILED, WARNING, BLOCKED)
        }
        sev: SeverityLevel = (
            "error"
            if summary[FAILED]
            else "warning"
            if summary[WARNING] or summary[BLOCKED]
            else "information"
        )
        blocked = f", {summary[BLOCKED]} blocked" if summary[BLOCKED] else ""
        self.app.notify(
            f"Checks done: {summary[PASSED]} passed, {summary[FAILED]} failed, "
            f"{summary[WARNING]} warnings{blocked}",
            severity=sev,
        )

    async def run_one(self, run: SuiteRun) -> None:
        run.status, run.started = RUNNING, time.monotonic()
        self.refresh_row(run.suite.id)
        if self.selected == run.suite.id:
            self.show_suite(run.suite.id)
        steps = await asyncio.to_thread(run.suite.steps)
        if isinstance(steps, str):
            run.result = SuiteResult(SKIPPED, steps)
            run.status = SKIPPED
        else:
            outcomes: list[StepOutcome] = []
            for batch in checks.batches(steps):
                done = await asyncio.gather(*(self.exec_step(run, s) for s in batch))
                outcomes += done
                if self.cancelled or any(o.step.required and o.returncode != 0 for o in done):
                    break
            if self.cancelled:
                run.status = CANCELLED
                run.result = SuiteResult(CANCELLED, "cancelled")
            else:
                run.result = await asyncio.to_thread(run.suite.evaluate, outcomes)
                run.status = run.result.status
        run.duration = time.monotonic() - run.started
        self.refresh_row(run.suite.id)
        if self.selected == run.suite.id:
            self.show_failures(run)

    def emit(self, run: SuiteRun, line: str) -> None:
        run.output.append(line)
        if self.selected == run.suite.id:
            self.query_one("#tests-output", RichLog).write(self._style_line(line))

    async def exec_step(self, run: SuiteRun, step: Step) -> StepOutcome:
        self.emit(run, f"$ {' '.join(step.argv)}")
        try:
            proc = await asyncio.create_subprocess_exec(
                *step.argv,
                cwd=step.cwd,
                env=checks.step_env(step),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                stdin=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as e:
            self.emit(run, f"could not start: {e}")
            return StepOutcome(step, 127, str(e))
        self.procs.append(proc)
        if self.cancelled:  # while it was starting
            kill_tree(proc.pid)
        chunks: list[str] = []
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            chunks.append(line)
            self.emit(run, line)
        code = await proc.wait()
        self.procs.remove(proc)
        return StepOutcome(step, code, "\n".join(chunks))
