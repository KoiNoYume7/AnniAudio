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

"""python -m anniaudio [mixer|dev|check] ...

mixer   the mixer UI (default; opens on the Mixer view)
dev     the same app, opened on the Logs view
check   run the project checks headless and print a summary
"""

from __future__ import annotations

import argparse
import sys

from .paths import DEFAULT_PORT


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="anniaudio", description="AnniAudio terminal UI")
    ap.add_argument("mode", nargs="?", default="mixer", choices=("mixer", "dev", "check"))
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
    ap.add_argument("suites", nargs="*", help="(check) suite ids: lint build unit dsp api tui")
    ap.add_argument("-v", "--verbose", action="store_true", help="(check) print full tool output")
    args = ap.parse_args(argv)

    if args.mode == "check":
        from .checks import run_cli

        return run_cli(args.suites or None, args.verbose)

    from .app import AnniAudioApp
    from .widgets.nav import VIEWS

    # The names shown in the sidebar (checks, engine, ...) and the internal
    # view ids (tests, process, ...) both work.
    views = {v.id: v.id for v in VIEWS} | {v.title.split()[0].lower(): v.id for v in VIEWS}
    view = (args.view or ("logs" if args.mode == "dev" else "mixer")).lower()
    if view not in views:
        ap.error(f"unknown view {args.view!r} (choose from: {', '.join(sorted(views))})")
    view = views[view]
    AnniAudioApp(port=args.port, api_key=args.api_key, start_view=view).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
