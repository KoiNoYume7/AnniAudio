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


"""The guided hardware check's runner (0.13.7): judging steps from snapshots,
watching a sandbox whose output a test hook unplugs, the report, and the
screens in the TUI. The live mixer is never used."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from pathlib import Path

import httpx

from anniaudio.app import AnniAudioApp
from anniaudio.client import MixerClient
from anniaudio.hardware_check import Expect, Step, load_steps
from anniaudio.hardware_runner import (
    FAILED,
    PASSED,
    SKIPPED,
    Snapshot,
    StepReport,
    StepRun,
    Watcher,
    report_markdown,
    write_report,
)
from anniaudio.models import Group, Input, MixerState, Output
from anniaudio.sandbox import SandboxMixer

OUT = "Headphones (Buds)"


def step(*expect: Expect, pick: str = "output") -> Step:
    return Step("s", "A step", "headphones", pick, ("do it",), expect)


def state(status="active", mixing=1, auto: str | None = None, inputs=("active",), error=False):
    outputs = [
        Output(name=OUT, status="error" if error else status, group_ids=(1,), mixing_groups=mixing)
    ]
    if auto is not None:
        outputs.append(
            Output(name="Automatic output", status="active" if auto else "idle", device=auto)
        )
    ins = tuple(Input(id=n + 1, name=f"in{n}", status=s) for n, s in enumerate(inputs))
    return MixerState(groups=(Group(id=1, name="G"),), outputs=tuple(outputs), inputs=ins)


def snap(t, st, pid=7, errors=()):
    return Snapshot(t, st, pid, tuple(errors))


def results(run):
    return {r.expect.check: r for r in run.results}


def test_unplug_and_back_passes():
    run = StepRun(
        step(
            Expect("output-lost", 10),
            Expect("output-back", 20),
            Expect("nothing-in-error"),
            Expect("engine-not-restarted"),
        ),
        OUT,
        snap(0, state()),
    )
    run.observe(snap(1, state()))
    run.observe(snap(3, state("offline", mixing=0)))
    run.done(5)
    run.observe(snap(6, state()))
    assert run.finished()
    r = {k: v.status for k, v in ((k, v) for k, v in results(run).items())}
    assert r["output-lost"] == PASSED and r["output-back"] == PASSED
    run.finish()
    assert all(x.status == PASSED for x in run.results)
    assert "3.0 s" in results(run)["output-back"].detail  # recovery time, lost → back


def test_never_lost_fails_after_its_time():
    run = StepRun(step(Expect("output-lost", 10), Expect("output-back", 20)), OUT, snap(0, state()))
    run.observe(snap(5, state()))
    assert results(run)["output-lost"].status == "waiting"
    run.observe(snap(11, state()))
    assert results(run)["output-lost"].status == FAILED


def test_back_but_silent_is_not_back():
    """0.13.4: a device that came back played no group while it looked active."""
    run = StepRun(step(Expect("output-lost", 10), Expect("output-back", 5)), OUT, snap(0, state()))
    run.observe(snap(1, state("offline", mixing=0)))
    run.done(2)
    run.observe(snap(3, state("active", mixing=0)))
    assert results(run)["output-back"].status == "waiting"
    run.observe(snap(8, state("active", mixing=0)))
    assert results(run)["output-back"].status == FAILED


def test_timed_checks_wait_for_done():
    run = StepRun(step(Expect("outputs-back", 5), pick=""), "", snap(0, state()))
    run.observe(snap(1, state("offline")))
    run.observe(snap(100, state("offline")))  # the PC slept: no clock before done
    assert results(run)["outputs-back"].status == "waiting"
    run.done(100)
    run.observe(snap(102, state()))
    assert results(run)["outputs-back"].status == PASSED


def test_inputs_back_and_auto_output():
    run = StepRun(
        step(Expect("inputs-back", 5), Expect("auto-output-follows", 5), pick=""),
        "",
        snap(0, state(auto="Buds", inputs=("active", "offline"))),
    )
    run.done(0)
    run.observe(snap(1, state(auto="", inputs=("idle", "offline"))))
    r = results(run)
    assert r["inputs-back"].status == "waiting" and r["auto-output-follows"].status == "waiting"
    run.observe(snap(2, state(auto="Buds", inputs=("active", "offline"))))
    assert r["inputs-back"].status == PASSED  # the offline one was not active before
    assert r["auto-output-follows"].status == PASSED and "Buds" in r["auto-output-follows"].detail
    run = StepRun(step(Expect("auto-output-follows", 5), pick=""), "", snap(0, state()))
    run.observe(snap(1, state()))
    assert results(run)["auto-output-follows"].status == SKIPPED


def test_the_cable_must_be_the_default_again():
    """0.13.8: in one-cable mode the cable is the Windows default again after the
    step (the engine takes it back); skipped when the mode or keeping is off."""
    from dataclasses import replace

    from anniaudio.models import SingleCable

    def one_cable(st, keep=True, took_back=0):
        sc = SingleCable(device="Line 1", enabled=True, keep_default=keep, took_back=took_back)
        return replace(st, single_cable=sc)

    run = StepRun(step(Expect("cable-default", 5), pick=""), "", snap(0, one_cable(state())))
    run.done(0)
    run.observe(Snapshot(1, one_cable(state()), 7, (), cable_default=False))
    r = results(run)["cable-default"]
    assert r.status == "waiting"  # moved away; the engine has 5 s to take it back
    run.observe(Snapshot(3, one_cable(state(), took_back=1), 7, (), cable_default=True))
    assert r.status == PASSED and "taken back 1" in r.detail

    run = StepRun(step(Expect("cable-default", 5), pick=""), "", snap(0, one_cable(state())))
    run.done(0)
    run.observe(Snapshot(6, one_cable(state()), 7, (), cable_default=False))
    assert results(run)["cable-default"].status == FAILED

    for st, cd in ((state(), None), (one_cable(state(), keep=False), True)):
        run = StepRun(step(Expect("cable-default", 5), pick=""), "", snap(0, st))
        run.done(0)
        run.observe(Snapshot(1, st, 7, (), cable_default=cd))
        assert results(run)["cable-default"].status == SKIPPED


def test_restarted_engine_errors_and_logs_fail_at_the_end():
    run = StepRun(
        step(
            Expect("engine-not-restarted"),
            Expect("nothing-in-error"),
            Expect("no-error-logs"),
            Expect("engine-answers", 5),
            pick="",
        ),
        "",
        snap(0, state(), pid=7),
    )
    run.observe(snap(1, state(), pid=0))  # not answering for a moment
    run.observe(snap(2, state(error=True), pid=9, errors=["[output] boom"]))
    run.done(2)
    run.observe(snap(3, state(error=True), pid=9, errors=["[output] boom"]))
    assert run.finished()
    r = {x.expect.check: x for x in run.finish()}
    assert r["engine-answers"].status == PASSED
    assert r["engine-not-restarted"].status == FAILED and "9" in r["engine-not-restarted"].detail
    assert r["nothing-in-error"].status == FAILED and OUT in r["nothing-in-error"].detail
    assert r["no-error-logs"].status == FAILED and "boom" in r["no-error-logs"].detail


def test_report(tmp_path):
    steps = load_steps()
    run = StepRun(steps[0], OUT, snap(0, state()))
    run.done(0)
    reports = [StepReport(steps[0], OUT, run.finish()), StepReport(steps[1], "", [], skipped=True)]
    text = report_markdown(reports, "0.13.7", datetime(2026, 12, 18, 10, 30))
    assert "engine v0.13.7" in text and "not met" in text
    assert f"Output: {OUT}" in text and "Skipped." in text
    assert "✘" in text
    path = write_report(text, datetime(2026, 12, 18, 10, 30), tmp_path)
    assert path.read_text(encoding="utf-8") == text


def test_a_report_says_when_nothing_or_not_everything_was_judged():
    """0.13.9: stopped before the first step, or in the middle of one, is not
    "all expectations met"; an unknown version says so instead of "v?"."""
    steps = load_steps()
    when = datetime(2026, 12, 21, 16, 14)
    text = report_markdown([], "", when)
    assert "no step was run" in text and "all expectations met" not in text
    assert "version unknown" in text and "v?" not in text
    skipped = [StepReport(steps[0], "", [], skipped=True)]
    assert "no step was run" in report_markdown(skipped, "0.13.9", when)
    run = StepRun(steps[0], OUT, snap(0, state()))  # stopped before "done"
    open_ = [StepReport(steps[0], OUT, run.results)]
    assert "not judged" in report_markdown(open_, "0.13.9", when)
    run = StepRun(step(Expect("engine-not-restarted"), pick=""), "", snap(0, state()))
    run.done(0)
    done = [StepReport(run.step, "", run.finish())]
    assert "all expectations met in 1 step(s)" in report_markdown(done, "0.13.9", when)


# -- against a sandbox ---------------------------------------------------------------


async def test_the_watcher_sees_an_output_unplugged_and_back(render_device):
    """A muted output 'unplugged' by a test hook and reopened by the engine:
    the runner sees it go and come back with its group, from GET requests."""
    cfg = {
        "outputs": [{"name": render_device, "master": 0, "muted": True}],
        "inputs": [],
        "groups": [
            {"id": 1, "name": "Main", "volume": 50, "inputIds": [], "outputIds": [render_device]}
        ],
    }
    with SandboxMixer(config=cfg, test_hooks=True) as sb:
        async with MixerClient(port=sb.port) as client:
            for _ in range(100):
                st = await client.state()
                if st.output(render_device) and st.output(render_device).status == "active":
                    break
                await asyncio.sleep(0.1)
            watcher = Watcher(client)
            base = await watcher.start()
            run = StepRun(
                step(
                    Expect("output-lost", 10),
                    Expect("output-back", 20),
                    Expect("engine-not-restarted"),
                    Expect("no-error-logs"),
                ),
                render_device,
                base,
            )
            httpx.post(sb.base_url + "/api/test/device-lost", json={"output": render_device})
            deadline = time.monotonic() + 30
            while not run.finished() and time.monotonic() < deadline:
                run.observe(await watcher.snapshot())
                if run.lost_at is not None:
                    run.done(time.monotonic())
                await asyncio.sleep(0.1)
            r = {x.expect.check: x for x in run.finish()}
            assert r["output-lost"].status == PASSED, r["output-lost"].detail
            assert r["output-back"].status == PASSED, r["output-back"].detail
            assert r["engine-not-restarted"].status == PASSED
            assert r["no-error-logs"].status == PASSED, r["no-error-logs"].detail


# -- the TUI ---------------------------------------------------------------------------

SIZE = (160, 45)


async def until(pilot, cond, timeout=5.0):
    for _ in range(int(timeout / 0.05)):
        if cond():
            return True
        await pilot.pause(0.05)
    raise AssertionError("condition not met in time")


async def test_the_hardware_check_screen_skips_and_writes_a_report(
    sandbox, clean, tmp_path, monkeypatch
):
    from anniaudio.views.hardware import HardwareCheckScreen

    monkeypatch.setenv("ANNIAUDIO_DATA_DIR", str(tmp_path / "data"))
    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state is not None)
        await pilot.press("3")  # Checks
        await pilot.press("h")
        await until(pilot, lambda: isinstance(app.screen, HardwareCheckScreen))
        screen = app.screen
        assert "Step 1 of" in str(screen.query_one("#hw-title").render())
        await pilot.press("s")  # skip the first step
        await until(pilot, lambda: screen.index == 1)
        await pilot.press("escape")  # stop: the report is written
        await until(pilot, lambda: screen.report_path != "")
        text = Path(screen.report_path).read_text(encoding="utf-8")
        assert "Skipped." in text
        assert screen.report_path.startswith(str(tmp_path))
        await pilot.press("escape")
        await until(pilot, lambda: not isinstance(app.screen, HardwareCheckScreen))


async def test_the_engine_view_opens_folders_and_restarts_the_tui(sandbox, tmp_path, monkeypatch):
    from anniaudio import devtools
    from anniaudio.__main__ import RESTART
    from anniaudio.widgets.confirm import PickScreen

    opened: list[str] = []
    monkeypatch.setattr(
        devtools, "open_folder", lambda p, opener=None: opened.append(str(p)) or "ok"
    )
    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state is not None)
        await pilot.press("4")  # Engine
        await pilot.press("f")
        await until(pilot, lambda: isinstance(app.screen, PickScreen))
        await pilot.press("enter")  # the first folder: config
        await until(pilot, lambda: opened != [])
        assert opened == [str(devtools.folders()["config"])]
        await pilot.press("ctrl+r")
    assert app.return_code == RESTART
