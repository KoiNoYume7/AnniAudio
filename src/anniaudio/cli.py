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


"""`python -m anniaudio <command>`: the developer zone without the TUI, for
PowerShell and CI. Each command does what the Engine view's key does."""

from __future__ import annotations

import asyncio
import contextlib
import sys
from datetime import datetime

from . import devtools, hardware_check, hardware_runner
from .checks import FAILED
from .client import MixerClient, MixerError
from .hardware_runner import StepReport, StepRun, Watcher
from .mixer_process import start_mixer


def build(targets: list[str], link_plugin: bool, verbose: bool) -> int:
    """Build engine, gui and/or plugin (default: all three); 1 if one failed."""
    targets = targets or ["engine", "gui", "plugin"]
    unknown = [t for t in targets if t not in devtools.BUILDS]
    if unknown:
        print(f"unknown build target(s): {unknown} (engine, gui, plugin)", file=sys.stderr)
        return 2
    failed = False
    for t in targets:
        print(f"== build {t}")
        last = [""]

        def progress(p: devtools.BuildProgress, last: list[str] = last) -> None:
            text = p.describe()
            if text != last[0] and not verbose:
                print(f"\r  {text[:110]:<110}", end="", flush=True)
                last[0] = text

        res = devtools.run_build(
            t, (print if verbose else lambda _line: None), progress, link_plugin
        )
        if last[0]:
            print()
        print(f"  {res.status}: {res.summary}")
        for f in res.failures[:20]:
            print(f"    {f.detail}")
        failed |= res.status == FAILED
    return 1 if failed else 0


def mixer(action: str, port: int) -> int:
    if action == "status":
        print(devtools.mixer_status(port).describe())
        return 0
    if action in ("stop", "restart") and not devtools.stop_mixer(port):
        return 1
    if action in ("start", "restart"):
        if devtools.health(port) is not None:
            print(f"a mixer already answers on :{port}")
            return 0
        try:
            p = start_mixer(port)
        except FileNotFoundError as e:
            print(e, file=sys.stderr)
            return 1
        print(f"started the watchdog (pid {p.pid}); waiting for the API…")
        if devtools.wait_up(port, 15) is None:
            print("the mixer did not answer within 15 s: see the log", file=sys.stderr)
            return 1
        print(devtools.mixer_status(port).describe())
    return 0


def gui(action: str, port: int) -> int:
    try:
        if action == "status":
            procs = devtools.gui_processes()
            print(f"{len(procs)} GUI process(es): {[p.pid for p in procs]}")
        elif action == "start":
            print(f"started the GUI (pid {devtools.start_gui(port).pid})")
        elif action == "stop":
            code = devtools.quit_gui(port)
            print("asked the GUI to quit" + ("" if code == 0 else f" (exit {code})"))
        elif action == "restart":
            devtools.quit_gui(port)
            print(f"restarted the GUI (pid {devtools.start_gui(port).pid})")
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def folder(name: str) -> int:
    folders = devtools.folders()
    if not name:
        for n, p in folders.items():
            print(f"{n:10} {p}")
        return 0
    if name not in folders:
        print(f"unknown folder {name!r} (choose from: {', '.join(folders)})", file=sys.stderr)
        return 2
    print(devtools.open_folder(folders[name]))
    return 0


def hardware_check_cli(port: int, only: list[str]) -> int:
    """The guided hardware check in a console: one step at a time."""
    try:
        steps = hardware_check.load_steps()
    except hardware_check.HardwareCheckError as e:
        print(e, file=sys.stderr)
        return 2
    if only:
        steps = [s for s in steps if s.id in only]
    return asyncio.run(_hardware_check(port, steps))


async def _ask(prompt: str) -> str:
    return (await asyncio.to_thread(input, prompt)).strip().lower()


async def _hardware_check(port: int, steps: list[hardware_check.Step]) -> int:
    print(f"Hardware check: it watches the mixer on :{port} and never changes it.")
    reports: list[StepReport] = []
    version = ""
    async with MixerClient(port=port, timeout=3) as client:
        for n, step in enumerate(steps, 1):
            print(f"\n[{n}/{len(steps)}] {step.title}\n  needs: {step.needs}")
            answer = await _ask("  Enter to start, s to skip, q to stop: ")
            if answer == "q":
                break
            if answer == "s":
                reports.append(StepReport(step, "", [], skipped=True))
                continue
            watcher = Watcher(client)
            base = await watcher.start()
            if base.state is None:
                print("  the mixer does not answer; start it first", file=sys.stderr)
                return 1
            version = version or (await client.health()).version
            picked = ""
            if step.pick == "output":
                outs = base.state.outputs
                for i, o in enumerate(outs, 1):
                    print(f"    {i}. {o.name} ({o.status})")
                choice = await _ask("  Which output is the device? number: ")
                if choice.isdigit() and 0 < int(choice) <= len(outs):
                    picked = outs[int(choice) - 1].name
                if not picked:
                    print("  no output picked: skipped")
                    reports.append(StepReport(step, "", [], skipped=True))
                    continue
            run = StepRun(step, picked, base)
            for line in step.instructions:
                print(f"  - {line}")
            done = asyncio.create_task(_ask("  Press Enter when you have done all of it. "))
            while not run.finished():
                run.observe(await watcher.snapshot())
                if done.done():
                    run.done(run.last.t if run.last else base.t)
                await asyncio.sleep(0.5)
            results = run.finish()
            for r in results:
                print(
                    f"  {hardware_runner.ICON[r.status]} {r.expect.describe()}"
                    + (f" ({r.detail})" if r.detail else "")
                )
            reports.append(StepReport(step, picked, results))
        if not version:  # also when no step ran
            with contextlib.suppress(MixerError):
                version = (await client.health()).version
    now = datetime.now()
    path = hardware_runner.write_report(hardware_runner.report_markdown(reports, version, now), now)
    print(f"\nreport: {path}")
    failed = any(r.status == FAILED for rep in reports for r in rep.results)
    return 1 if failed else 0
