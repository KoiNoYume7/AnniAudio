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

"""Tests tab: run project checks and inspect failures."""

from __future__ import annotations

import asyncio
import subprocess
import time
from dataclasses import dataclass, field

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, RichLog, Static, Tree

from .. import checks
from ..checks import (CANCELLED, FAILED, PASSED, PENDING, RUNNING, SKIPPED, WARNING, StepOutcome,
                      Suite, SuiteResult)

STATUS_STYLE = {
    PASSED: ("✔", "green"), FAILED: ("✘", "bold red"), WARNING: ("!", "yellow"),
    SKIPPED: ("–", "dim"), RUNNING: ("…", "bold cyan"), PENDING: ("·", "dim"), CANCELLED: ("■", "yellow"),
}


@dataclass
class SuiteRun:
    suite: Suite
    status: str = PENDING
    started: float = 0.0
    duration: float = 0.0
    result: SuiteResult | None = None
    output: list[str] = field(default_factory=list)


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)


class TestsPane(Vertical):
    BINDINGS = [
        Binding("enter", "run_selected", "Run"),
        Binding("a", "run_all", "Run all"),
        Binding("r", "run_failed", "Rerun failed"),
        Binding("x", "cancel", "Cancel"),
    ]

    DEFAULT_CSS = """
    TestsPane #tests-table { height: auto; max-height: 9; }
    TestsPane #tests-buttons { height: 3; }
    TestsPane #tests-buttons Button { margin-right: 1; }
    TestsPane #tests-bottom { height: 1fr; }
    TestsPane #tests-failures { width: 2fr; border: round $error 50%; }
    TestsPane #tests-output { width: 3fr; border: round $primary-background; }
    TestsPane #tests-hint { height: 1; color: $text-muted; padding: 0 1; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.runs = {s.id: SuiteRun(s) for s in checks.SUITES}
        self.selected = checks.SUITES[0].id
        self.proc: asyncio.subprocess.Process | None = None
        self.cancelled = False

    def compose(self) -> ComposeResult:
        yield DataTable(id="tests-table", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="tests-buttons"):
            yield Button("Run  ⏎", id="run-selected", variant="primary")
            yield Button("Run all  a", id="run-all")
            yield Button("Rerun failed  r", id="run-failed")
            yield Button("Cancel  x", id="run-cancel", variant="error", disabled=True)
        with Horizontal(id="tests-bottom"):
            yield Tree("Failures", id="tests-failures")
            yield RichLog(id="tests-output", wrap=True, max_lines=20000)
        yield Static("API tests use a sandbox mixer on a free port with muted outputs; "
                     "the live mixer is never touched.", id="tests-hint")

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_column("", key="icon", width=2)
        table.add_column("Suite", key="name", width=14)
        table.add_column("Status", key="status", width=10)
        table.add_column("Time", key="time", width=7)
        table.add_column("Summary", key="summary")
        for run in self.runs.values():
            table.add_row(*self._row(run), key=run.suite.id)
        self.query_one("#tests-failures", Tree).root.expand()
        self.show_suite(self.selected)

    def _row(self, run: SuiteRun) -> tuple:
        icon, style = STATUS_STYLE[run.status]
        if run.status == RUNNING:
            elapsed = time.monotonic() - run.started
        else:
            elapsed = run.duration
        summary = run.result.summary if run.result else run.suite.description
        return (Text(icon, style=style), run.suite.name, Text(run.status, style=style),
                f"{elapsed:.1f}s" if elapsed else "", Text(summary, style="" if run.result else "dim"))

    def refresh_row(self, suite_id: str) -> None:
        table = self.query_one(DataTable)
        run = self.runs[suite_id]
        for col, value in zip(("icon", "name", "status", "time", "summary"), self._row(run)):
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
            out.write(Text(run.suite.description, style="dim"))
        for line in run.output[-5000:]:
            out.write(self._style_line(line))
        self.show_failures(run)

    def show_failures(self, run: SuiteRun) -> None:
        tree = self.query_one("#tests-failures", Tree)
        tree.clear()
        res = run.result
        if res is None:
            tree.root.set_label("Failures")
            return
        bad = res.status in (FAILED, WARNING)
        tree.root.set_label(f"{run.suite.name}: {res.summary}")
        if not res.failures:
            tree.root.add_leaf(Text("nothing to show" if not bad else "see output", style="dim"))
        for f in res.failures:
            node = tree.root.add(Text(f.name, style="bold red" if res.status == FAILED else "yellow"))
            for line in f.detail.strip().splitlines()[:60]:
                node.add_leaf(line[:300])
        tree.root.expand()
        if len(res.failures) <= 3:
            for child in tree.root.children:
                child.expand()

    @staticmethod
    def _style_line(line: str) -> Text:
        low = line.lower()
        if "error" in low or "failed" in low or " fail" in low:
            return Text(line, style="red")
        if "warning" in low:
            return Text(line, style="yellow")
        if "passed" in low or line.startswith("PASS") or "[pass]" in low:
            return Text(line, style="green")
        return Text(line)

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
        if self.proc is None:
            return
        self.cancelled = True
        kill_tree(self.proc.pid)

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
        ticker = self.set_interval(0.5, lambda: [self.refresh_row(i) for i in ids
                                                 if self.runs[i].status == RUNNING])
        try:
            for sid in ids:
                if self.cancelled:
                    self.runs[sid].status = CANCELLED
                    self.refresh_row(sid)
                    continue
                await self.run_one(self.runs[sid])
        finally:
            ticker.stop()
            self.proc = None
            self.query_one("#run-cancel", Button).disabled = True
        summary = {s: sum(1 for i in ids if self.runs[i].status == s) for s in (PASSED, FAILED, WARNING)}
        sev = "error" if summary[FAILED] else "warning" if summary[WARNING] else "information"
        self.app.notify(f"Checks done: {summary[PASSED]} passed, {summary[FAILED]} failed, "
                        f"{summary[WARNING]} warnings", severity=sev)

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
            outcomes = []
            for step in steps:
                self.emit(run, f"$ {' '.join(step.argv)}")
                code, text = await self.exec_step(run, step)
                outcomes.append(StepOutcome(step, code, text))
                if self.cancelled:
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

    async def exec_step(self, run: SuiteRun, step) -> tuple[int, str]:
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *step.argv, cwd=step.cwd, env=checks.step_env(step),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                stdin=asyncio.subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as e:
            self.emit(run, f"could not start: {e}")
            return 127, str(e)
        chunks: list[str] = []
        assert self.proc.stdout is not None
        async for raw in self.proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            chunks.append(line)
            self.emit(run, line)
        code = await self.proc.wait()
        return code, "\n".join(chunks)
