"""python -m anniaudio_tui [mixer|dev|check] ...

    mixer   the mixer UI (default; opens on the Mixer tab)
    dev     the same app, opened on the Logs tab
    check   run the project checks headless and print a summary
"""

from __future__ import annotations

import argparse
import sys

from .paths import DEFAULT_PORT


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="anniaudio_tui", description="AnniAudio terminal UI")
    ap.add_argument("mode", nargs="?", default="mixer", choices=("mixer", "dev", "check"))
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="mixer control port (default 8850)")
    ap.add_argument("--api-key", default=None, help="X-API-Key if the mixer requires one")
    ap.add_argument("--tab", default=None, help="tab to open: mixer, logs, tests, process, events, api")
    ap.add_argument("suites", nargs="*", help="(check) suite ids: lint build dsp api tui")
    ap.add_argument("-v", "--verbose", action="store_true", help="(check) print full tool output")
    args = ap.parse_args(argv)

    if args.mode == "check":
        from .checks import run_cli
        return run_cli(args.suites or None, args.verbose)

    from .app import AnniAudioApp
    tab = args.tab or ("logs" if args.mode == "dev" else "mixer")
    AnniAudioApp(port=args.port, api_key=args.api_key, start_tab=tab).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
