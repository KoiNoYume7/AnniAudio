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

"""Logs tab: live mixer log with filters."""

from __future__ import annotations

import re
from collections import deque
from datetime import datetime
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Checkbox, Input, RichLog, Select, Static

from ..models import LEVELS, LogEntry
from ..paths import live_log_path, repo_root

LEVEL_STYLE = {"debug": "dim", "info": "cyan", "warn": "bold yellow", "error": "bold red"}
BUFFER = 20000
RENDER_LIMIT = 5000
_FILE_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) (\w+)\s+\[([^\]]*)\] (.*)$")


def parse_log_line(line: str, seq: int) -> LogEntry | None:
    m = _FILE_LINE.match(line.rstrip("\r\n"))
    if not m:
        return None
    ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f")
    return LogEntry(seq=seq, time_ms=int(ts.timestamp() * 1000), level=m.group(2),
                    component=m.group(3), message=m.group(4))


class LogFilter:
    def __init__(self, min_level: str = "debug", components: str = "", search: str = ""):
        self.min_level = LEVELS.index(min_level) if min_level in LEVELS else 0
        comps = [c.strip().lower() for c in components.split(",") if c.strip()]
        self.include = {c for c in comps if not c.startswith("-")}
        self.exclude = {c[1:] for c in comps if c.startswith("-")}
        self.search = search.lower()

    def matches(self, e: LogEntry) -> bool:
        if e.level_no < self.min_level:
            return False
        comp = e.component.lower()
        if self.include and comp not in self.include:
            return False
        if comp in self.exclude:
            return False
        if self.search and self.search not in e.message.lower() and self.search not in comp:
            return False
        return True


def render_entry(e: LogEntry, search: str = "") -> Text:
    t = Text(no_wrap=False)
    t.append(e.time.strftime("%H:%M:%S.%f")[:-3], style="dim")
    t.append(" ")
    t.append(f"{e.level:<5}", style=LEVEL_STYLE.get(e.level, ""))
    t.append(" ")
    t.append(f"{e.component:<10}", style="magenta")
    t.append(" ")
    msg = Text(e.message, style="red" if e.level == "error" else "")
    if search:
        msg.highlight_words([search], style="black on yellow", case_sensitive=False)
    t.append_text(msg)
    return t


class LogsPane(Vertical):
    BINDINGS = [
        Binding("slash", "focus_search", "Search"),
        Binding("f", "toggle_follow", "Follow"),
        Binding("p", "toggle_pause", "Pause"),
        Binding("c", "clear", "Clear"),
        Binding("e", "export", "Export"),
        Binding("o", "open_file", "Log file"),
    ]

    DEFAULT_CSS = """
    LogsPane #log-toolbar { height: 3; }
    LogsPane #log-toolbar Select { width: 16; }
    LogsPane #log-components { width: 28; }
    LogsPane #log-search { width: 1fr; }
    LogsPane #log-toolbar Checkbox { width: auto; }
    LogsPane #log-toolbar Button { min-width: 10; }
    LogsPane RichLog { height: 1fr; border: round $primary-background; }
    LogsPane #log-status { height: 1; color: $text-muted; padding: 0 1; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.entries: deque[LogEntry] = deque(maxlen=BUFFER)
        self.filter = LogFilter("info")
        self.paused = False
        self.shown = 0
        self.stream_state = "connecting"
        self.source = "stream"

    def compose(self) -> ComposeResult:
        with Horizontal(id="log-toolbar"):
            yield Select([(lv, lv) for lv in LEVELS], value="info", allow_blank=False, id="log-level",
                         tooltip="Minimum level")
            yield Input(placeholder="components: input,output or -http", id="log-components")
            yield Input(placeholder="search  (/)", id="log-search")
            yield Checkbox("Follow", value=True, id="log-follow")
            yield Checkbox("Pause", value=False, id="log-pause")
            yield Button("Clear", id="log-clear")
            yield Button("Export", id="log-export")
            yield Button("Log file", id="log-file", tooltip="Read logs/mixer.log (works when the mixer is down)")
        yield RichLog(id="log-view", max_lines=RENDER_LIMIT * 2, wrap=True, auto_scroll=True)
        yield Static(id="log-status")

    def on_mount(self) -> None:
        self.watch(self.app, "generation", lambda *_: self.restart_stream(), init=False)
        self.restart_stream()
        self.update_status()

    # -- stream ------------------------------------------------------------
    def restart_stream(self) -> None:
        self.source = "stream"
        self.entries.clear()
        self.query_one(RichLog).clear()
        self.shown = 0
        self._stream()

    @work(exclusive=True, group="log-stream", exit_on_error=False)
    async def _stream(self) -> None:
        client = self.app.client
        last_seq = 0

        def on_status(ok: bool) -> None:
            new = "connected" if ok else "disconnected"
            if new != self.stream_state:
                self.stream_state = new
                self.marker(f"— {'connected to' if ok else 'lost connection to'} {client.base_url} —")
                self.update_status()

        async for e in client.log_events(since=0, on_status=on_status):
            if e.seq <= last_seq:
                self.marker("— mixer restarted —")
            last_seq = e.seq
            self.add_entry(e)

    def marker(self, text: str) -> None:
        self.query_one(RichLog).write(Text(text, style="bold blue"))

    def add_entry(self, e: LogEntry) -> None:
        self.entries.append(e)
        if not self.paused and self.filter.matches(e):
            self.query_one(RichLog).write(render_entry(e, self.filter.search))
            self.shown += 1
        self.update_status()

    def rerender(self) -> None:
        log = self.query_one(RichLog)
        log.clear()
        matching = [e for e in self.entries if self.filter.matches(e)][-RENDER_LIMIT:]
        for e in matching:
            log.write(render_entry(e, self.filter.search))
        self.shown = len(matching)
        self.update_status()

    def update_status(self) -> None:
        src = "log file" if self.source == "file" else f"stream {self.stream_state}"
        extra = "  ·  PAUSED" if self.paused else ""
        self.query_one("#log-status", Static).update(
            f"{len(self.entries)} entries  ·  {self.shown} shown  ·  {src}{extra}")

    # -- filters -------------------------------------------------------------
    def apply_filters(self) -> None:
        level = self.query_one("#log-level", Select).value
        comps = self.query_one("#log-components", Input).value
        search = self.query_one("#log-search", Input).value
        self.filter = LogFilter(str(level), comps, search)
        self.rerender()

    @on(Select.Changed, "#log-level")
    @on(Input.Changed, "#log-components")
    @on(Input.Changed, "#log-search")
    def _filters_changed(self) -> None:
        self.apply_filters()

    @on(Checkbox.Changed, "#log-follow")
    def _follow(self, ev: Checkbox.Changed) -> None:
        self.query_one(RichLog).auto_scroll = ev.value
        if ev.value:
            self.query_one(RichLog).scroll_end(animate=False)

    @on(Checkbox.Changed, "#log-pause")
    def _pause(self, ev: Checkbox.Changed) -> None:
        self.paused = ev.value
        if not self.paused:
            self.rerender()
        self.update_status()

    @on(Button.Pressed, "#log-clear")
    def action_clear(self) -> None:
        self.entries.clear()
        self.query_one(RichLog).clear()
        self.shown = 0
        self.update_status()

    @on(Button.Pressed, "#log-export")
    def action_export(self) -> None:
        out_dir = repo_root() / "logs"
        out_dir.mkdir(exist_ok=True)
        path = out_dir / f"export-{datetime.now():%Y%m%d-%H%M%S}.log"
        lines = [f"{e.time:%Y-%m-%d %H:%M:%S.%f}"[:-3] + f" {e.level:<5} [{e.component}] {e.message}"
                 for e in self.entries if self.filter.matches(e)]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.app.notify(f"Exported {len(lines)} lines to {path}")

    @on(Button.Pressed, "#log-file")
    def action_open_file(self) -> None:
        h = self.app.health
        path = Path(h.log_file) if h and h.log_file else live_log_path()
        if not path.exists():
            self.app.notify(f"No log file at {path}", severity="warning")
            return
        self.workers.cancel_group(self, "log-stream")
        self.source = "file"
        self.stream_state = "stopped"
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-BUFFER:]
        self.entries.clear()
        for n, line in enumerate(lines, 1):
            e = parse_log_line(line, n)
            if e is not None:
                self.entries.append(e)
        self.rerender()
        self.marker(f"— {path} (static; switch target or reconnect to resume live) —")
        self.app.notify(f"Loaded {len(self.entries)} entries from {path.name}")

    def action_focus_search(self) -> None:
        self.query_one("#log-search", Input).focus()

    def action_toggle_follow(self) -> None:
        cb = self.query_one("#log-follow", Checkbox)
        cb.value = not cb.value

    def action_toggle_pause(self) -> None:
        cb = self.query_one("#log-pause", Checkbox)
        cb.value = not cb.value
