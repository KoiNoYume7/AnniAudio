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

"""Engine view: the developer zone. Build the engine, GUI and plugin (with
progress), start/stop/restart the mixer and the GUI, sandboxes (empty or a
safe copy of the live config), open folders, restart the TUI. The commands
live in devtools.py and are the same from `python -m anniaudio` (docs/TUI.md).
"""

from __future__ import annotations

import asyncio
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

from .. import devtools
from ..checks import FAILED, PASSED, WARNING
from ..mixer_process import start_mixer
from ..paths import engine_path, live_config_path
from ..widgets.confirm import ConfirmScreen, PickScreen
from ..widgets.steady import SteadyStatic
from ..widgets.style import format_uptime
from .base import View

INTERRUPT_WARNING = (
    "This interrupts all audio routed through the mixer until it is back "
    "(state is autosaved, nothing is lost)."
)

# (section, [(button id, label, key)]); the keys are the bindings below.
BUTTONS: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    ("BUILD", (("p-build", "Engine  b", "b"), ("p-build-gui", "GUI  g", "g"),
               ("p-build-plugin", "Plugin  p", "p"))),
    ("MIXER", (("p-start", "Start  s", "s"), ("p-stop", "Stop  S", "S"),
               ("p-restart", "Restart  R", "R"))),
    ("GUI", (("p-gui-start", "Start  u", "u"), ("p-gui-quit", "Quit  U", "U"))),
    ("SANDBOX", (("p-sandbox", "Empty  x", "x"), ("p-sandbox-live", "From live  X", "X"))),
    ("MORE", (("p-folders", "Folders  f", "f"), ("p-restart-tui", "Restart TUI  ^r", "ctrl+r"))),
)  # fmt: skip


class ProcessView(View):
    FOCUS = "#p-build"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("b", "build('engine')", "Build"),
        Binding("g", "build('gui')", "Build GUI", show=False),
        Binding("p", "build('plugin')", "Build plugin", show=False),
        Binding("s", "start", "Start"),
        Binding("S", "stop", "Stop"),
        Binding("R", "restart", "Restart"),
        Binding("u", "gui_start", "GUI", show=False),
        Binding("U", "gui_quit", "Quit GUI", show=False),
        Binding("x", "sandbox", "Sandbox"),
        Binding("X", "sandbox_live", "From live", show=False),
        Binding("f", "folders", "Folders"),
        Binding("ctrl+r", "restart_tui", "Restart TUI", show=False),
    ]

    def compose(self) -> ComposeResult:
        with Horizontal(id="proc-top"):
            yield SteadyStatic(id="proc-info", classes="panel")
            with Vertical(id="proc-buttons"):
                for section, buttons in BUTTONS:
                    yield Static(section, classes="proc-section")
                    with Horizontal(classes="proc-row"):
                        for bid, label, _ in buttons:
                            yield Button(
                                label,
                                id=bid,
                                variant="primary" if bid == "p-build" else "default",
                                compact=True,
                            )
        yield Static(id="proc-progress")
        yield RichLog(id="proc-output", wrap=True, max_lines=5000, classes="panel")

    def on_mount(self) -> None:
        self.query_one("#proc-output", RichLog).border_title = "Output"
        self.query_one("#proc-info", Static).border_title = "Engine"
        for attr in ("health", "connected", "target"):
            self.watch(self.app, attr, lambda *_: self.refresh_info(), init=False)
        self.set_interval(3, self.refresh_info)
        # Once the switcher has hidden the views that are not on screen.
        self.call_after_refresh(self.refresh_info)

    @on(Button.Pressed)
    async def _button(self, event: Button.Pressed) -> None:
        keys = {bid: key for _, buttons in BUTTONS for bid, _, key in buttons}
        key = keys.get(event.button.id or "")
        action = next((b.action for b in self.BINDINGS if b.key == key), None)  # type: ignore[union-attr]
        if action:
            await self.run_action(action)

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

    def say_from_thread(self, text: str, tone: str = "") -> None:
        self.app.call_from_thread(self.say, text, tone)

    def progress(self, text: str) -> None:
        self.query_one("#proc-progress", Static).update(Text(text, style=self.tones.muted))

    def on_theme_changed(self) -> None:
        self.refresh_info()

    def refresh_info(self) -> None:
        if self.showing:  # it lists processes and asks the live mixer: not while hidden
            self._refresh_info()

    def on_shown(self) -> None:
        self.refresh_info()

    @work(exclusive=True, group="proc-info", exit_on_error=False)
    async def _refresh_info(self) -> None:
        live = await asyncio.to_thread(devtools.mixer_status, self._live_port())
        guis = await asyncio.to_thread(devtools.gui_processes)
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
            if (c := h.last_crash) is not None:
                when = datetime.fromtimestamp(c.at)
                row("LAST CRASH", f"{when:%Y-%m-%d %H:%M} · {c.what}", extra=c.report)
        else:
            row("API", "not reachable", tn.error)
        if live.pid:
            wd = f"watchdog pid {live.watchdog}" if live.watchdog else "no watchdog"
            tone = tn.success if live.watchdog else tn.warning
            row("LIVE", f"engine pid {live.pid} · {wd}", tone)
        else:
            row("LIVE", f"no mixer on :{live.port}", tn.faint)
        if live.others:
            row("OTHERS", f"engine pids {live.others} (sandboxes, tests)", tn.faint)
        row(
            "GUI",
            "running, pid " + ", ".join(str(p.pid) for p in guis) if guis else "not running",
            tn.foreground if guis else tn.faint,
        )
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

    # -- builds --------------------------------------------------------------
    def action_build(self, target: str) -> None:
        self._build(target)

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _build(self, target: str) -> bool:
        self.say(f"Building the {target}…", "head")

        def line(text: str) -> None:
            tone = (
                "error"
                if ": error" in text or "error " in text
                else "warn"
                if "warning" in text
                else "dim"
            )
            self.say_from_thread(text, tone)

        def progress(p: devtools.BuildProgress) -> None:
            self.app.call_from_thread(self.progress, f"{target}: {p.describe()}")

        res = await asyncio.to_thread(devtools.run_build, target, line, progress)
        self.progress(f"{target}: {res.status} · {res.summary}")
        self.say(res.summary, {PASSED: "ok", WARNING: "warn"}.get(res.status, "bad"))
        for f in res.failures[:20]:
            self.say(f"  {f.detail}", "error" if res.status == FAILED else "warn")
        self.refresh_info()
        return res.status != FAILED

    # -- the mixer ---------------------------------------------------------------
    def _live_port(self) -> int:
        return self.anni.live_target.port

    def action_start(self) -> None:
        self._start()

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _start(self) -> None:
        port = self._live_port()
        if await asyncio.to_thread(devtools.health, port) is not None:
            self.say(f"A mixer already answers on :{port}.", "warn")
            return
        await self._start_and_wait(port)

    async def _start_and_wait(self, port: int) -> None:
        try:
            p = await asyncio.to_thread(start_mixer, port)
        except FileNotFoundError as e:
            self.say(str(e), "error")
            return
        self.say(f"Started the watchdog (pid {p.pid}); waiting for the API…")
        if await asyncio.to_thread(devtools.wait_up, port, 15):
            st = await asyncio.to_thread(devtools.mixer_status, port)
            self.say(f"Up: {st.describe()}.", "ok")
        else:
            self.say("The mixer did not answer within 15 s; see Logs → Log file.", "bad")
        self.refresh_info()

    async def _stop_live(self) -> bool:
        return await asyncio.to_thread(
            devtools.stop_mixer, self._live_port(), 10.0, self.say_from_thread
        )

    def action_stop(self) -> None:
        self._confirm_then(f"Stop the live mixer?\n\n{INTERRUPT_WARNING}", "Stop", self._stop)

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
        if await self._stop_live():
            await self._start_and_wait(self._live_port())

    # -- the GUI -----------------------------------------------------------------
    def action_gui_start(self) -> None:
        self._gui("start")

    def action_gui_quit(self) -> None:
        self._gui("quit")

    @work(exclusive=True, group="proc-gui", exit_on_error=False)
    async def _gui(self, what: str) -> None:
        port = self._live_port()
        try:
            if what == "start":
                p = await asyncio.to_thread(devtools.start_gui, port)
                self.say(f"Started the GUI (pid {p.pid}); a running one just comes forward.", "ok")
            else:
                code = await asyncio.to_thread(devtools.quit_gui, port)
                self.say("Asked the GUI to quit." + (f" (exit {code})" if code else ""), "ok")
        except (FileNotFoundError, OSError) as e:
            self.say(str(e), "error")
        self.refresh_info()

    # -- folders and the TUI -------------------------------------------------------
    @work(exclusive=True, group="proc-dialog", exit_on_error=False)
    async def action_folders(self) -> None:
        folders = devtools.folders()
        name = await self.app.push_screen_wait(
            PickScreen("Open a folder", [(f"{n:10} {p}", n) for n, p in folders.items()])
        )
        if name:
            self.say(devtools.open_folder(folders[name]))

    def action_restart_tui(self) -> None:
        from ..__main__ import RESTART

        self.app.exit(return_code=RESTART)

    # -- sandbox -------------------------------------------------------------
    def action_sandbox(self) -> None:
        self._toggle_sandbox(False)

    def action_sandbox_live(self) -> None:
        self._toggle_sandbox(True)

    @work(exclusive=True, group="proc-action", exit_on_error=False)
    async def _toggle_sandbox(self, from_live: bool) -> None:
        from ..app import Target
        from ..sandbox import SandboxError, SandboxMixer

        app = self.anni
        if app.sandbox is not None and app.sandbox.alive():
            if app.target.label == "sandbox":
                await app.switch_target(app.live_target)
            code = await asyncio.to_thread(app.sandbox.stop)
            app.sandbox = None
            self.say(f"Sandbox stopped (exit {code}).")
            self.refresh_info()
            return
        try:
            if from_live:
                sb, notes = SandboxMixer.from_live()
            else:
                sb, notes = SandboxMixer(), ["empty config, nothing audible until you add outputs"]
            await asyncio.to_thread(sb.start)
        except (SandboxError, FileNotFoundError) as e:
            self.say(f"Sandbox failed: {e}", "error")
            return
        app.sandbox = sb
        where = " from the live config" if from_live else ""
        self.say(f"Sandbox running on :{sb.port}{where}:", "sandbox")
        for n in notes:
            self.say(f"  {n}", "sandbox")
        await app.switch_target(Target("sandbox", sb.port))
        self.refresh_info()
