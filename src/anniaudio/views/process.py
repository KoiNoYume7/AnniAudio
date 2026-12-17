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

"""Engine view: the mixer process: build, start/stop/restart, sandbox."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Callable
from datetime import datetime
from typing import ClassVar

from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, RichLog, Static

from .. import checks
from ..client import MixerClient, MixerUnavailable
from ..mixer_process import find_mixer_processes, kill, start_mixer
from ..paths import engine_path, live_config_path
from ..widgets.confirm import ConfirmScreen
from ..widgets.steady import SteadyStatic
from ..widgets.style import format_uptime
from .base import View

INTERRUPT_WARNING = (
    "This interrupts all audio routed through the mixer until it is back "
    "(state is autosaved, nothing is lost)."
)


class ProcessView(View):
    FOCUS = "#p-build"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("b", "build", "Build"),
        Binding("s", "start", "Start"),
        Binding("S", "stop", "Stop"),
        Binding("R", "restart", "Restart"),
        Binding("x", "sandbox", "Sandbox"),
    ]

    def compose(self) -> ComposeResult:
        with Horizontal(id="proc-top"):
            yield SteadyStatic(id="proc-info", classes="panel")
            with Vertical(id="proc-buttons"):
                yield Button("Build  b", id="p-build", variant="primary")
                yield Button("Start  s", id="p-start", variant="success")
                yield Button("Stop  S", id="p-stop", variant="error")
                yield Button("Restart  R", id="p-restart", variant="warning")
                yield Button("Sandbox  x", id="p-sandbox")
        yield RichLog(id="proc-output", wrap=True, max_lines=5000, classes="panel")

    def on_mount(self) -> None:
        self.query_one("#proc-output", RichLog).border_title = "Output"
        self.query_one("#proc-info", Static).border_title = "Engine"
        for attr in ("health", "connected", "target"):
            self.watch(self.app, attr, lambda *_: self.refresh_info(), init=False)
        self.set_interval(3, self.refresh_info)
        self.refresh_info()

    def say(self, text: str, tone: str = "") -> None:
        """Write a line to the output; ``tone`` is a palette role name or empty."""
        t = self.tones
        styles = {
            "ok": f"bold {t.success}",
            "error": t.error,
            "bad": f"bold {t.error}",
            "warn": t.warning,
            "dim": t.faint,
            "head": f"bold {t.secondary}",
            "sandbox": t.accent,
        }
        self.query_one("#proc-output", RichLog).write(
            Text(text, style=styles.get(tone, t.foreground))
        )

    def on_theme_changed(self) -> None:
        self.refresh_info()

    def refresh_info(self) -> None:
        self._refresh_info()

    @work(exclusive=True, group="proc-info", exit_on_error=False)
    async def _refresh_info(self) -> None:
        procs = await asyncio.to_thread(find_mixer_processes)
        app = self.anni
        tn = self.tones
        h = app.health
        exe = engine_path()
        grid = Table.grid(padding=(0, 2), expand=True)
        grid.add_column(style=f"bold {tn.muted}", no_wrap=True)
        grid.add_column(overflow="fold")

        def row(name: str, value: str, style: str = tn.foreground, extra: str = "") -> None:
            text = Text(value, style=style)
            if extra:
                text.append(f"  {extra}", style=tn.faint)
            grid.add_row(name, text)

        row("TARGET", f"{app.target.label} on 127.0.0.1:{app.target.port}")
        if app.connected and h:
            row(
                "API",
                f"up · v{h.version} · pid {h.pid} · {format_uptime(h.uptime_sec)}",
                tn.success,
            )
            row("AUTOSAVE", h.autosave_path)
            row("LOG FILE", h.log_file)
            for n, p in enumerate(h.problems):
                row("PROBLEMS" if n == 0 else "", p, tn.warning)
        else:
            row("API", "not reachable", tn.error)
        if procs:
            row("PROCESSES", ", ".join(f"pid {p.pid} ({p.memory_kb // 1024} MB)" for p in procs))
        else:
            row("PROCESSES", "no engine running", tn.faint)
        if exe.exists():
            built = datetime.fromtimestamp(exe.stat().st_mtime)
            row("BINARY", str(exe), extra=f"built {built:%Y-%m-%d %H:%M}")
        else:
            row("BINARY", f"{exe} missing", tn.error)
        row("CONFIG", str(live_config_path()))
        sb = app.sandbox
        if sb is not None and sb.alive():
            row("SANDBOX", f"running on :{sb.port} ({sb.dir})", tn.accent)
        self.query_one("#proc-info", Static).update(grid)

    # -- build -------------------------------------------------------------
    @on(Button.Pressed, "#p-build")
    def action_build(self) -> None:
        self._build()

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _build(self) -> bool:
        suite = checks.BuildMixer()
        steps = suite.steps()
        if isinstance(steps, str):
            self.say(steps, "error")
            return False
        step = steps[0]
        self.say(f"$ {' '.join(step.argv)}", "head")
        proc = await asyncio.create_subprocess_exec(
            *step.argv,
            cwd=step.cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        lines = []
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip()
            lines.append(line)
            tone = (
                "error"
                if ": error" in line or "error " in line
                else "warn"
                if "warning" in line
                else "dim"
            )
            self.say(line, tone)
        code = await proc.wait()
        res = suite.evaluate([checks.StepOutcome(step, code, "\n".join(lines))])
        self.say(res.summary, {"passed": "ok", "warning": "warn"}.get(res.status, "bad"))
        for f in res.failures[:20]:
            self.say(f"  {f.detail}", "error" if res.status == "failed" else "warn")
        self.refresh_info()
        return res.status == "passed"

    # -- start / stop ----------------------------------------------------------
    def _live_port(self) -> int:
        return self.anni.live_target.port

    @on(Button.Pressed, "#p-start")
    def action_start(self) -> None:
        self._start()

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _start(self) -> None:
        port = self._live_port()
        async with MixerClient(port=port, timeout=1) as c:
            try:
                h = await c.health()
                self.say(f"Mixer already running (pid {h.pid}) on :{port}.", "warn")
                return
            except MixerUnavailable:
                pass
        try:
            p = await asyncio.to_thread(start_mixer, port)
        except FileNotFoundError as e:
            self.say(str(e), "error")
            return
        self.say(f"Started the engine (pid {p.pid}), waiting for the API…")
        if await self._wait_up(port, 15):
            self.say("Mixer is up.", "ok")
        else:
            self.say("Mixer did not answer within 15 s; check the Logs view ('Log file').", "bad")
        self.refresh_info()

    async def _wait_up(self, port: int, seconds: float) -> bool:
        async with MixerClient(port=port, timeout=1) as c:
            for _ in range(int(seconds * 4)):
                try:
                    await c.health()
                    return True
                except MixerUnavailable:
                    await asyncio.sleep(0.25)
        return False

    async def _stop_live(self) -> bool:
        port = self._live_port()
        async with MixerClient(port=port, timeout=2) as c:
            try:
                h = await c.health()
            except MixerUnavailable:
                self.say("No mixer answering on the live port.", "warn")
                return True
            try:
                await c.shutdown()
                self.say(f"Asked pid {h.pid} to shut down…")
            except Exception as e:
                self.say(f"Graceful shutdown failed ({e}); killing pid {h.pid}.", "warn")
                await asyncio.to_thread(kill, h.pid)
            for _ in range(40):
                await asyncio.sleep(0.25)
                if not any(p.pid == h.pid for p in await asyncio.to_thread(find_mixer_processes)):
                    self.say("Mixer stopped.", "ok")
                    return True
            self.say(f"Still running after 10 s; killing pid {h.pid}.", "warn")
            await asyncio.to_thread(kill, h.pid)
            return True

    @on(Button.Pressed, "#p-stop")
    def action_stop(self) -> None:
        self._confirm_then(f"Stop the live mixer?\n\n{INTERRUPT_WARNING}", "Stop", self._stop)

    @on(Button.Pressed, "#p-restart")
    def action_restart(self) -> None:
        self._confirm_then(
            f"Restart the live mixer?\n\n{INTERRUPT_WARNING}", "Restart", self._restart
        )

    def _confirm_then(self, text: str, yes: str, fn: Callable[[], object]) -> None:
        def done(ok: bool | None) -> None:
            if ok:
                fn()

        self.app.push_screen(ConfirmScreen(text, yes), done)

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _stop(self) -> None:
        await self._stop_live()
        self.refresh_info()

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _restart(self) -> None:
        await self._stop_live()
        try:
            p = await asyncio.to_thread(start_mixer, self._live_port())
        except FileNotFoundError as e:
            self.say(str(e), "error")
            return
        self.say(f"Started the engine (pid {p.pid})…")
        ok = await self._wait_up(self._live_port(), 15)
        self.say(
            "Mixer is up." if ok else "Mixer did not come back; see Logs → Log file.",
            "ok" if ok else "bad",
        )
        self.refresh_info()

    # -- sandbox -------------------------------------------------------------
    @on(Button.Pressed, "#p-sandbox")
    def action_sandbox(self) -> None:
        self._toggle_sandbox()

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _toggle_sandbox(self) -> None:
        from ..app import Target
        from ..sandbox import SandboxError, SandboxMixer

        app = self.anni
        if app.sandbox is not None and app.sandbox.alive():
            if app.target.label == "sandbox":
                await app.switch_target(app.live_target)
            code = await asyncio.to_thread(app.sandbox.stop)
            app.sandbox = None
            self.say(f"Sandbox stopped (exit {code}).")
        else:
            sb = SandboxMixer()
            try:
                await asyncio.to_thread(sb.start)
            except (SandboxError, FileNotFoundError) as e:
                self.say(f"Sandbox failed: {e}", "error")
                return
            app.sandbox = sb
            self.say(
                f"Sandbox running on :{sb.port} "
                "(empty config, nothing audible until you add outputs).",
                "sandbox",
            )
            await app.switch_target(Target("sandbox", sb.port))
        self.refresh_info()
