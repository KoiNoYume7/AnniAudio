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

"""API tab: send raw requests to the current target and read the response."""

from __future__ import annotations

import json
import time

import httpx
from rich.syntax import Syntax
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, OptionList, RichLog, Select, TextArea

METHODS = ("GET", "POST", "PATCH", "DELETE")
MUTATING = {"POST", "PATCH", "DELETE"}

SNIPPETS: list[tuple[str, str, str]] = [
    ("GET", "/api/health", ""),
    ("GET", "/api/state", ""),
    ("GET", "/api/endpoints", ""),
    ("GET", "/api/applications", ""),
    ("GET", "/api/scenes", ""),
    ("GET", "/api/logs?limit=50&level=warn", ""),
    ("POST", "/api/groups", '{"name": "New group", "volume": 100}'),
    ("PATCH", "/api/groups/1", '{"volume": 80}'),
    ("POST", "/api/outputs/master", '{"name": "", "volume": 50}'),
    ("POST", "/api/scenes/apply", '{"name": ""}'),
]


class ApiConsole(Vertical):
    DEFAULT_CSS = """
    ApiConsole #api-req { height: 3; }
    ApiConsole #api-method { width: 14; }
    ApiConsole #api-path { width: 1fr; }
    ApiConsole #api-main { height: 1fr; }
    ApiConsole #api-left { width: 2fr; }
    ApiConsole #api-snippets { width: 1fr; border: round $primary-background; }
    ApiConsole #api-body { height: 10; border: round $primary-background; }
    ApiConsole #api-resp { height: 1fr; border: round $primary-background; }
    """

    def compose(self) -> ComposeResult:
        with Horizontal(id="api-req"):
            yield Select([(m, m) for m in METHODS], value="GET", allow_blank=False, id="api-method")
            yield Input(value="/api/health", id="api-path")
            yield Button("Send", id="api-send", variant="primary")
        with Horizontal(id="api-main"):
            with Vertical(id="api-left"):
                yield TextArea("", language="json", id="api-body")
                yield RichLog(id="api-resp", wrap=True, max_lines=4000)
            yield OptionList(*[f"{m:<6} {p}" for m, p, _ in SNIPPETS], id="api-snippets")

    def on_mount(self) -> None:
        self.query_one("#api-body", TextArea).border_title = "Body (JSON)"
        self.query_one("#api-resp", RichLog).border_title = "Responses"
        self.query_one("#api-snippets", OptionList).border_title = "Snippets"

    @on(OptionList.OptionSelected, "#api-snippets")
    def _snippet(self, ev: OptionList.OptionSelected) -> None:
        m, p, b = SNIPPETS[ev.option_index]
        self.query_one("#api-method", Select).value = m
        self.query_one("#api-path", Input).value = p
        self.query_one("#api-body", TextArea).text = b
        self.query_one("#api-path", Input).focus()

    @on(Input.Submitted, "#api-path")
    @on(Button.Pressed, "#api-send")
    def _send(self) -> None:
        method = str(self.query_one("#api-method", Select).value)
        path = self.query_one("#api-path", Input).value.strip()
        body_text = self.query_one("#api-body", TextArea).text.strip()
        if not path.startswith("/"):
            path = "/" + path
        body = None
        if method != "GET" and body_text:
            try:
                body = json.loads(body_text)
            except json.JSONDecodeError as e:
                self.app.notify(f"Body is not valid JSON: {e}", severity="error")
                return
        self.send(method, path, body)

    @work(group="api-console", exit_on_error=False)
    async def send(self, method: str, path: str, body) -> None:
        app = self.app
        log = self.query_one("#api-resp", RichLog)
        if method in MUTATING and app.target.label == "live":
            log.write(Text(f"note: {method} goes to the LIVE mixer", style="yellow"))
        t0 = time.perf_counter()
        try:
            r = await app.client._http.request(method, path, json=body)
        except httpx.TransportError as e:
            log.write(Text(f"{method} {path}  →  {type(e).__name__}: {e}", style="bold red"))
            return
        ms = (time.perf_counter() - t0) * 1000
        style = "bold green" if r.status_code < 300 else "bold yellow" if r.status_code < 500 else "bold red"
        log.write(Text(f"{method} {path}  →  {r.status_code}  ({ms:.0f} ms)", style=style))
        if r.content:
            try:
                pretty = json.dumps(r.json(), indent=2, ensure_ascii=False)
                if len(pretty) > 20000:
                    pretty = pretty[:20000] + "\n… (truncated)"
                log.write(Syntax(pretty, "json", word_wrap=True, theme="ansi_dark"))
            except ValueError:
                log.write(r.text[:5000])
        log.write("")
