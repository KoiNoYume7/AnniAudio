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

"""python -m anniaudio [command] ...

mixer                    the mixer UI (default; opens on the Mixer view)
dev                      the same app, opened on the Logs view
check [quick|suite ...]  run the project checks headless and print a summary
                         (quick: about a minute, while working; without: all)
build [engine|gui|plugin ...]          build (default: all; --no-link: plugin not reloaded)
engine status|start|stop|restart       the live mixer and its watchdog
gui status|start|stop|restart          the GUI
folder [name]            list the folders, or open one in Explorer
sandbox [--from-live]    the UI on a sandbox mixer (--from-live: a safe copy of yours)
hardware-check [step ...]              the guided hardware check, in the console
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

from .paths import DEFAULT_PORT

if TYPE_CHECKING:
    pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="anniaudio", description="AnniAudio terminal UI")
    ap.add_argument(
        "mode",
        nargs="?",
        default="mixer",
        choices=(
            "mixer",
            "dev",
            "check",
            "build",
            "engine",
            "gui",
            "folder",
            "sandbox",
            "hardware-check",
        ),
    )
    ap.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help="mixer control port (default 8850)"
    )
    ap.add_argument("--api-key", default=None, help="X-API-Key if the mixer requires one")
    ap.add_argument(
        "--view",
        "--tab",
        dest="view",
        default=None,
        help="view to open: mixer, logs, checks, engine, events, api",
    )
    ap.add_argument(
        "suites",
        nargs="*",
        help="what the command works on: quick or suite ids (check), targets (build), an action "
        "(engine, gui), a folder name, step ids (hardware-check)",
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="print full tool output")
    ap.add_argument(
        "--no-link", action="store_true", help="(build) do not link and reload the plugin"
    )
    ap.add_argument(
        "--from-live", action="store_true", help="(sandbox) start from a safe copy of main.json"
    )
    args = ap.parse_args(argv)

    if args.mode == "check":
        from .checks import run_cli

        return run_cli(args.suites or None, args.verbose)
    if args.mode in ("build", "engine", "gui", "folder", "hardware-check"):
        from . import cli

        rest = args.suites
        if args.mode == "build":
            return cli.build(rest, not args.no_link, args.verbose)
        if args.mode == "folder":
            return cli.folder(rest[0] if rest else "")
        if args.mode == "hardware-check":
            return cli.hardware_check_cli(args.port, rest)
        actions = ("status", "start", "stop", "restart")
        action = rest[0] if rest else "status"
        if action not in actions:
            ap.error(f"{args.mode}: choose one of {', '.join(actions)}")
        return cli.mixer(action, args.port) if args.mode == "engine" else cli.gui(action, args.port)
    if args.mode == "sandbox":
        return run_sandbox(args.from_live, args.api_key)

    from .app import AnniAudioApp
    from .widgets.nav import VIEWS

    # The names shown in the sidebar (checks, engine, ...) and the internal
    # view ids (tests, process, ...) both work.
    views = {v.id: v.id for v in VIEWS} | {v.title.split()[0].lower(): v.id for v in VIEWS}
    view = (args.view or ("logs" if args.mode == "dev" else "mixer")).lower()
    if view not in views:
        ap.error(f"unknown view {args.view!r} (choose from: {', '.join(sorted(views))})")
    view = views[view]
    return run_app(AnniAudioApp(port=args.port, api_key=args.api_key, start_view=view))


# The TUI's "restart" ends the app with this code; main() then starts a fresh
# interpreter, so changed Python code is picked up.
RESTART = 75


def run_app(app: object) -> int:
    code = app.run()  # type: ignore[attr-defined]
    if code == RESTART:
        import subprocess

        return subprocess.call([sys.executable, "-m", "anniaudio", *sys.argv[1:]])
    return int(code or 0)


def run_sandbox(from_live: bool, api_key: str | None) -> int:
    """The UI on a sandbox mixer that stops with it."""
    from .app import AnniAudioApp
    from .sandbox import SandboxError, SandboxMixer

    try:
        if from_live:
            sb, notes = SandboxMixer.from_live()
        else:
            sb, notes = SandboxMixer(), ["empty config"]
        sb.start()
    except (SandboxError, FileNotFoundError) as e:
        print(e, file=sys.stderr)
        return 1
    print(f"sandbox on :{sb.port}: " + "; ".join(notes))
    try:
        from .app import Target

        app = AnniAudioApp(port=sb.port, api_key=api_key, label="sandbox")
        app.sandbox = sb
        # Ctrl+T and the Engine view's mixer keys mean the real live mixer here.
        # (An app started on a sandbox otherwise treats it as its live target,
        # which keeps tests away from port 8850.)
        app.live_target = Target("live", DEFAULT_PORT, api_key)
        return run_app(app)
    finally:
        sb.stop()


if __name__ == "__main__":
    sys.exit(main())
