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

"""Process tab: live mixer process, build, start/stop/restart, sandbox."""

from __future__ import annotations

import asyncio
import subprocess

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, RichLog, Static

from .. import checks
from ..client import MixerClient, MixerUnavailable
from ..mixer_process import find_mixer_processes, kill, start_mixer
from ..paths import live_config_path, route_cli_path
from ..widgets.confirm import ConfirmScreen
from ..widgets.header import format_uptime

INTERRUPT_WARNING = ("This interrupts all audio routed through the mixer until it is back "
                     "(state is autosaved, nothing is lost).")


class ProcessPane(Vertical):
    BINDINGS = [
        Binding("b", "build", "Build"),
        Binding("s", "start", "Start"),
        Binding("S", "stop", "Stop"),
        Binding("R", "restart", "Restart"),
        Binding("x", "sandbox", "Sandbox"),
    ]
    DEFAULT_CSS = """
    ProcessPane #proc-top { height: auto; }
    ProcessPane #proc-info { width: 1fr; height: auto; border: round $primary-background; padding: 0 1; }
    ProcessPane #proc-buttons { width: 30; height: auto; }
    ProcessPane #proc-buttons Button { width: 100%; margin-bottom: 0; }
    ProcessPane #proc-output { height: 1fr; border: round $primary-background; }
    """

    def compose(self) -> ComposeResult:
        with Horizontal(id="proc-top"):
            yield Static(id="proc-info")
            with VerticalScroll(id="proc-buttons"):
                yield Button("Build  b", id="p-build", variant="primary")
                yield Button("Start  s", id="p-start", variant="success")
                yield Button("Stop  S", id="p-stop", variant="error")
                yield Button("Restart  R", id="p-restart", variant="warning")
                yield Button("Sandbox on/off  x", id="p-sandbox")
        yield RichLog(id="proc-output", wrap=True, max_lines=5000)

    def on_mount(self) -> None:
        self.query_one("#proc-output", RichLog).border_title = "Output"
        self.query_one("#proc-info", Static).border_title = "Mixer"
        for attr in ("health", "connected", "target"):
            self.watch(self.app, attr, lambda *_: self.refresh_info(), init=False)
        self.set_interval(3, self.refresh_info)
        self.refresh_info()

    def log(self, text: str, style: str = "") -> None:  # type: ignore[override]
        self.query_one("#proc-output", RichLog).write(Text(text, style=style))

    def refresh_info(self) -> None:
        self._refresh_info()

    @work(exclusive=True, group="proc-info", exit_on_error=False)
    async def _refresh_info(self) -> None:
        procs = await asyncio.to_thread(find_mixer_processes)
        app = self.app
        h = app.health
        exe = route_cli_path()
        t = Text()
        t.append("Target    ", style="bold")
        t.append(f"{app.target.label} on 127.0.0.1:{app.target.port}\n")
        t.append("API       ", style="bold")
        if app.connected and h:
            t.append(f"up · v{h.version} · pid {h.pid} · {format_uptime(h.uptime_sec)}\n", style="green")
            t.append("Autosave  ", style="bold")
            t.append(f"{h.autosave_path}\n")
            t.append("Log file  ", style="bold")
            t.append(f"{h.log_file}\n")
        else:
            t.append("not reachable\n", style="red")
        t.append("Processes ", style="bold")
        if procs:
            t.append(", ".join(f"pid {p.pid} ({p.memory_kb // 1024} MB)" for p in procs) + "\n")
        else:
            t.append("no route_cli.exe running\n", style="dim")
        t.append("Binary    ", style="bold")
        if exe.exists():
            from datetime import datetime
            t.append(f"{exe}  (built {datetime.fromtimestamp(exe.stat().st_mtime):%Y-%m-%d %H:%M})\n")
        else:
            t.append(f"{exe} missing\n", style="red")
        t.append("Config    ", style="bold")
        t.append(str(live_config_path()))
        sb = app.sandbox
        if sb is not None and sb.alive():
            t.append("\nSandbox   ", style="bold")
            t.append(f"running on :{sb.port} ({sb.dir})", style="magenta")
        self.query_one("#proc-info", Static).update(t)

    # -- build -------------------------------------------------------------
    @on(Button.Pressed, "#p-build")
    def action_build(self) -> None:
        self._build()

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _build(self) -> bool:
        suite = checks.BuildMixer()
        steps = suite.steps()
        if isinstance(steps, str):
            self.log(steps, "red")
            return False
        step = steps[0]
        self.log(f"$ {' '.join(step.argv)}", "bold")
        proc = await asyncio.create_subprocess_exec(
            *step.argv, cwd=step.cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        lines = []
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip()
            lines.append(line)
            style = "red" if ": error" in line or "error " in line else "yellow" if "warning" in line else "dim"
            self.log(line, style)
        code = await proc.wait()
        res = suite.evaluate([checks.StepOutcome(step, code, "\n".join(lines))])
        self.log(res.summary, {"passed": "bold green", "warning": "bold yellow"}.get(res.status, "bold red"))
        for f in res.failures[:20]:
            self.log(f"  {f.detail}", "red" if res.status == "failed" else "yellow")
        self.refresh_info()
        return res.status == "passed"

    # -- start / stop ----------------------------------------------------------
    def _live_port(self) -> int:
        return self.app._live_target.port

    @on(Button.Pressed, "#p-start")
    def action_start(self) -> None:
        self._start()

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _start(self) -> None:
        port = self._live_port()
        async with MixerClient(port=port, timeout=1) as c:
            try:
                h = await c.health()
                self.log(f"Mixer already running (pid {h.pid}) on :{port}.", "yellow")
                return
            except MixerUnavailable:
                pass
        try:
            p = await asyncio.to_thread(start_mixer, port)
        except FileNotFoundError as e:
            self.log(str(e), "red")
            return
        self.log(f"Started route_cli (pid {p.pid}), waiting for the API…")
        if await self._wait_up(port, 15):
            self.log("Mixer is up.", "bold green")
        else:
            self.log("Mixer did not answer within 15 s; check the Logs tab ('Log file').", "bold red")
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
                self.log("No mixer answering on the live port.", "yellow")
                return True
            try:
                await c.shutdown()
                self.log(f"Asked pid {h.pid} to shut down…")
            except Exception as e:
                self.log(f"Graceful shutdown failed ({e}); killing pid {h.pid}.", "yellow")
                await asyncio.to_thread(kill, h.pid)
            for _ in range(40):
                await asyncio.sleep(0.25)
                if not any(p.pid == h.pid for p in await asyncio.to_thread(find_mixer_processes)):
                    self.log("Mixer stopped.", "bold green")
                    return True
            self.log(f"Still running after 10 s; killing pid {h.pid}.", "yellow")
            await asyncio.to_thread(kill, h.pid)
            return True

    @on(Button.Pressed, "#p-stop")
    def action_stop(self) -> None:
        self._confirm_then(f"Stop the live mixer?\n\n{INTERRUPT_WARNING}", "Stop", self._stop)

    @on(Button.Pressed, "#p-restart")
    def action_restart(self) -> None:
        self._confirm_then(f"Restart the live mixer?\n\n{INTERRUPT_WARNING}", "Restart", self._restart)

    def _confirm_then(self, text: str, yes: str, fn) -> None:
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
            self.log(str(e), "red")
            return
        self.log(f"Started route_cli (pid {p.pid})…")
        ok = await self._wait_up(self._live_port(), 15)
        self.log("Mixer is up." if ok else "Mixer did not come back; see Logs → Log file.",
                 "bold green" if ok else "bold red")
        self.refresh_info()

    # -- sandbox -------------------------------------------------------------
    @on(Button.Pressed, "#p-sandbox")
    def action_sandbox(self) -> None:
        self._toggle_sandbox()

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _toggle_sandbox(self) -> None:
        from ..app import Target
        from ..sandbox import SandboxError, SandboxMixer
        app = self.app
        if app.sandbox is not None and app.sandbox.alive():
            if app.target.label == "sandbox":
                await app.switch_target(app._live_target)
            code = await asyncio.to_thread(app.sandbox.stop)
            app.sandbox = None
            self.log(f"Sandbox stopped (exit {code}).")
        else:
            sb = SandboxMixer()
            try:
                await asyncio.to_thread(sb.start)
            except (SandboxError, FileNotFoundError) as e:
                self.log(f"Sandbox failed: {e}", "red")
                return
            app.sandbox = sb
            self.log(f"Sandbox running on :{sb.port} (empty config, nothing audible until you add outputs).",
                     "magenta")
            await app.switch_target(Target("sandbox", sb.port))
        self.refresh_info()
